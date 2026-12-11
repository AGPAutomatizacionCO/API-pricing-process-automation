"""Usuarios y roles de Pricing (dbo.App_Finanzas_Pricing_Usuario + _Usuario_Log, script 005_usuarios_roles.sql).

Sin borrado fisico: se desactiva. Cada cambio deja una fila por campo en el log, en la misma transaccion.
Reglas que protegen el acceso:
- no se puede quitar ni degradar al ultimo ADMIN activo de la tabla;
- un admin no puede quitarse su propio rol de ADMIN (ni desactivarse).
"""
from __future__ import annotations

import re
from typing import Any

from app.core.db import get_connection
from app.services.pricing_repository import Conflict, NotFound

ROLES = ("ADMIN", "ANALYST", "VIEWER")
EMAIL_RE = re.compile(r"^[a-z0-9._%+'-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$")


class Forbidden(Exception):
    pass


def normalize_email(email: str | None) -> str:
    return (email or "").strip().lower()


def valid_email(email: str | None) -> bool:
    e = normalize_email(email)
    return 0 < len(e) <= 256 and bool(EMAIL_RE.match(e))


def _iso(v):
    return v.isoformat() if v is not None else None


_COLS = "Email, Rol, Activo, PuedeAprobar, CreadoPor, CreadoEnUtc, ModificadoPor, ModificadoEnUtc"


def _row(r) -> dict[str, Any]:
    return {
        "email": r.Email, "rol": r.Rol, "activo": bool(r.Activo), "puede_aprobar": bool(r.PuedeAprobar),
        "creado_por": r.CreadoPor, "creado_en": _iso(r.CreadoEnUtc),
        "modificado_por": r.ModificadoPor, "modificado_en": _iso(r.ModificadoEnUtc),
    }


# ── Lectura ──────────────────────────────────────────────────

def get_user(email: str) -> dict | None:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT {_COLS} FROM dbo.App_Finanzas_Pricing_Usuario WHERE Email = ?", normalize_email(email))
        r = cur.fetchone()
        return _row(r) if r else None


def list_users(q: str | None = None) -> list[dict]:
    like = f"%{q.strip().lower()}%" if q and q.strip() else None
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT {_COLS} FROM dbo.App_Finanzas_Pricing_Usuario "
            "WHERE (? IS NULL OR Email LIKE ?) ORDER BY Activo DESC, Email",
            like, like,
        )
        return [_row(r) for r in cur.fetchall()]


def get_log(email: str, limit: int = 200) -> list[dict]:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT TOP (?) IdLog, Email, Campo, ValorAnterior, ValorNuevo, CambiadoPor, CambiadoEnUtc
            FROM dbo.App_Finanzas_Pricing_Usuario_Log WHERE Email = ? ORDER BY CambiadoEnUtc DESC, IdLog DESC
            """,
            limit, normalize_email(email),
        )
        return [
            {"id": r.IdLog, "email": r.Email, "campo": r.Campo, "valor_anterior": r.ValorAnterior,
             "valor_nuevo": r.ValorNuevo, "cambiado_por": r.CambiadoPor, "cambiado_en": _iso(r.CambiadoEnUtc)}
            for r in cur.fetchall()
        ]


def list_approvers(cur=None) -> list[str]:
    """Aprobadores vigentes: Activo = 1 y PuedeAprobar = 1."""
    sql = ("SELECT Email FROM dbo.App_Finanzas_Pricing_Usuario "
           "WHERE Activo = 1 AND PuedeAprobar = 1 ORDER BY Email")
    if cur is not None:
        cur.execute(sql)
        return [r.Email for r in cur.fetchall()]
    with get_connection() as conn:
        c = conn.cursor()
        c.execute(sql)
        return [r.Email for r in c.fetchall()]


def is_active_approver(email: str | None, cur=None) -> bool:
    sql = ("SELECT 1 FROM dbo.App_Finanzas_Pricing_Usuario "
           "WHERE Email = ? AND Activo = 1 AND PuedeAprobar = 1")
    e = normalize_email(email)
    if not e:
        return False
    if cur is not None:
        cur.execute(sql, e)
        return cur.fetchone() is not None
    with get_connection() as conn:
        c = conn.cursor()
        c.execute(sql, e)
        return c.fetchone() is not None


# ── Escritura ────────────────────────────────────────────────

def _log(cur, email: str, campo: str, anterior, nuevo, actor: str) -> None:
    cur.execute(
        """
        INSERT INTO dbo.App_Finanzas_Pricing_Usuario_Log (Email, Campo, ValorAnterior, ValorNuevo, CambiadoPor)
        VALUES (?, ?, ?, ?, ?)
        """,
        email, campo, None if anterior is None else str(anterior), None if nuevo is None else str(nuevo), actor,
    )


def create_user(email: str, rol: str, puede_aprobar: bool, *, actor: str) -> dict:
    e = normalize_email(email)
    if not valid_email(e):
        raise Conflict("Correo con formato invalido.")
    if rol not in ROLES:
        raise Conflict("Rol invalido.")
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM dbo.App_Finanzas_Pricing_Usuario WITH (UPDLOCK, HOLDLOCK) WHERE Email = ?", e)
        if cur.fetchone():
            raise Conflict("El usuario ya existe. Cambia su rol o activalo.")
        cur.execute(
            """
            INSERT INTO dbo.App_Finanzas_Pricing_Usuario (Email, Rol, Activo, PuedeAprobar, CreadoPor)
            VALUES (?, ?, 1, ?, ?)
            """,
            e, rol, 1 if puede_aprobar else 0, actor,
        )
        _log(cur, e, "ALTA", None, rol + (" + aprobador" if puede_aprobar else ""), actor)
        conn.commit()
    return get_user(e)


def check_change_allowed(*, actor: str, target: str, current: dict, nuevo_rol: str, nuevo_activo: bool,
                         admins_activos: int) -> None:
    """Reglas puras (probadas sin base). Lanza Forbidden / Conflict."""
    era_admin_activo = current["rol"] == "ADMIN" and current["activo"]
    sigue_admin_activo = nuevo_rol == "ADMIN" and nuevo_activo
    if not era_admin_activo or sigue_admin_activo:
        return
    if normalize_email(actor) == normalize_email(target):
        raise Forbidden("No puedes quitarte tu propio rol de ADMIN ni desactivarte. Pide el cambio a otro administrador.")
    if admins_activos <= 1:
        raise Conflict("No se puede quitar ni degradar al ultimo ADMIN activo.")


def update_user(email: str, *, actor: str, rol: str | None = None, activo: bool | None = None,
                puede_aprobar: bool | None = None) -> dict:
    e = normalize_email(email)
    if rol is not None and rol not in ROLES:
        raise Conflict("Rol invalido.")
    with get_connection() as conn:
        cur = conn.cursor()
        # HOLDLOCK sobre la fila y sobre el conteo de admins: dos cambios simultaneos no pueden dejar 0 admins.
        cur.execute(f"SELECT {_COLS} FROM dbo.App_Finanzas_Pricing_Usuario WITH (UPDLOCK, HOLDLOCK) WHERE Email = ?", e)
        r = cur.fetchone()
        if not r:
            raise NotFound("Usuario no encontrado.")
        current = _row(r)
        nuevo_rol = current["rol"] if rol is None else rol
        nuevo_activo = current["activo"] if activo is None else bool(activo)
        nuevo_aprob = current["puede_aprobar"] if puede_aprobar is None else bool(puede_aprobar)

        cur.execute(
            "SELECT COUNT(*) FROM dbo.App_Finanzas_Pricing_Usuario WITH (UPDLOCK, HOLDLOCK) "
            "WHERE Rol = 'ADMIN' AND Activo = 1"
        )
        admins_activos = cur.fetchone()[0]
        check_change_allowed(actor=actor, target=e, current=current, nuevo_rol=nuevo_rol,
                             nuevo_activo=nuevo_activo, admins_activos=admins_activos)

        cambios = [
            ("ROL", current["rol"], nuevo_rol),
            ("ACTIVO", int(current["activo"]), int(nuevo_activo)),
            ("PUEDE_APROBAR", int(current["puede_aprobar"]), int(nuevo_aprob)),
        ]
        cambios = [c for c in cambios if c[1] != c[2]]
        if not cambios:
            return current
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Usuario
               SET Rol = ?, Activo = ?, PuedeAprobar = ?, ModificadoPor = ?, ModificadoEnUtc = SYSUTCDATETIME()
             WHERE Email = ?
            """,
            nuevo_rol, 1 if nuevo_activo else 0, 1 if nuevo_aprob else 0, actor, e,
        )
        for campo, antes, despues in cambios:
            _log(cur, e, campo, antes, despues, actor)
        conn.commit()
    return get_user(e)
