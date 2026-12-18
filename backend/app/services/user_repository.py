"""Usuarios y roles de Pricing (dbo.App_Finanzas_Pricing_Usuario + _Usuario_Log, script 005_usuarios_roles.sql).

Sin borrado fisico: se desactiva. Cada cambio deja una fila por campo en el log, en la misma transaccion.
Reglas que protegen el acceso:
- no se puede quitar ni degradar al ultimo ADMIN activo de la tabla;
- un admin no puede quitarse su propio rol de ADMIN (ni desactivarse).
Rol COMERCIAL (script 007): tiene "nombres en cotizaciones" (dbo.App_Finanzas_Pricing_UsuarioNombre) y nunca
"Puede aprobar". Ver app/services/responsables.py.
"""
from __future__ import annotations

import re
from typing import Any

from app.core.db import get_connection
from app.services.pricing_repository import Conflict, NotFound
from app.services.responsables import COMERCIAL, clave_nombre, limpiar_nombre

ROLES = ("ADMIN", "ANALYST", "VIEWER", COMERCIAL)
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
        data = [_row(r) for r in cur.fetchall()]
        por_email = _nombres_por_email(cur)
        for u in data:
            u["nombres"] = por_email.get(u["email"], [])
        return data


# ── Nombres en cotizaciones (rol COMERCIAL) ──────────────────

def _nombres_por_email(cur) -> dict[str, list[str]]:
    cur.execute("SELECT Email, Nombre FROM dbo.App_Finanzas_Pricing_UsuarioNombre ORDER BY Email, Nombre")
    out: dict[str, list[str]] = {}
    for r in cur.fetchall():
        out.setdefault(r.Email, []).append(r.Nombre)
    return out


def claves_de(email: str) -> set[str]:
    """Claves de los nombres de un usuario: con ellas se filtran sus cotizaciones."""
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT NombreClave FROM dbo.App_Finanzas_Pricing_UsuarioNombre WHERE Email = ?",
                    normalize_email(email))
        return {r.NombreClave for r in cur.fetchall()}


def todas_las_claves() -> set[str]:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT NombreClave FROM dbo.App_Finanzas_Pricing_UsuarioNombre")
        return {r.NombreClave for r in cur.fetchall()}


def _validar_nombres(nombres: list[str] | None) -> list[tuple[str, str]]:
    """[(nombre, clave)] sin repetidos. Conflict si alguno queda vacio."""
    out, vistos = [], set()
    for n in nombres or []:
        nombre, clave = limpiar_nombre(n), clave_nombre(n)
        if not clave:
            raise Conflict("Nombre vacio.")
        if clave not in vistos:
            vistos.add(clave)
            out.append((nombre, clave))
    return out


def _insertar_nombre(cur, email: str, nombre: str, clave: str, actor: str) -> None:
    cur.execute("SELECT Email FROM dbo.App_Finanzas_Pricing_UsuarioNombre WITH (UPDLOCK, HOLDLOCK) "
                "WHERE NombreClave = ?", clave)
    r = cur.fetchone()
    if r:
        if r.Email == email:
            return
        raise Conflict(f'"{nombre}" ya esta vinculado a {r.Email}. Un nombre pertenece a un solo correo.')
    cur.execute(
        "INSERT INTO dbo.App_Finanzas_Pricing_UsuarioNombre (Email, Nombre, NombreClave, CreadoPor) VALUES (?, ?, ?, ?)",
        email, nombre, clave, actor,
    )
    _log(cur, email, "NOMBRE", None, nombre, actor)


def add_nombre(email: str, nombre: str, *, actor: str) -> dict:
    e = normalize_email(email)
    par = _validar_nombres([nombre])[0]
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT Rol FROM dbo.App_Finanzas_Pricing_Usuario WITH (UPDLOCK, HOLDLOCK) WHERE Email = ?", e)
        r = cur.fetchone()
        if not r:
            raise NotFound("Usuario no encontrado.")
        if r.Rol != COMERCIAL:
            raise Conflict("Solo un usuario con rol COMERCIAL tiene nombres en cotizaciones.")
        _insertar_nombre(cur, e, par[0], par[1], actor)
        conn.commit()
    return get_user_con_nombres(e)


def remove_nombre(email: str, nombre: str, *, actor: str) -> dict:
    e, clave = normalize_email(email), clave_nombre(nombre)
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT Nombre FROM dbo.App_Finanzas_Pricing_UsuarioNombre WITH (UPDLOCK, HOLDLOCK) "
                    "WHERE Email = ? AND NombreClave = ?", e, clave)
        r = cur.fetchone()
        if not r:
            raise NotFound("Ese nombre no esta vinculado a este usuario.")
        cur.execute("DELETE FROM dbo.App_Finanzas_Pricing_UsuarioNombre WHERE Email = ? AND NombreClave = ?", e, clave)
        _log(cur, e, "NOMBRE", r.Nombre, None, actor)
        conn.commit()
    return get_user_con_nombres(e)


def get_user_con_nombres(email: str) -> dict | None:
    u = get_user(email)
    if u is not None:
        with get_connection() as conn:
            u["nombres"] = _nombres_por_email(conn.cursor()).get(u["email"], [])
    return u


def agrupar_sin_correo(filas: list[dict], claves: set[str]) -> list[dict]:
    """Jefes de Proyecto de cotizaciones que no estan vinculados a ningun comercial (para que un ADMIN los vincule).
    filas: [{"pm", "codigo", "cliente"}]. Agrupa por clave; muestra la primera forma escrita encontrada."""
    grupos: dict[str, dict] = {}
    for f in filas:
        k = clave_nombre(f.get("pm"))
        if not k or k in claves:
            continue
        g = grupos.setdefault(k, {"nombre": limpiar_nombre(f.get("pm")), "clave": k, "cotizaciones": 0,
                                  "ejemplos": []})
        g["cotizaciones"] += 1
        if len(g["ejemplos"]) < 3:
            g["ejemplos"].append({"codigo": f.get("codigo"), "cliente": f.get("cliente")})
    return sorted(grupos.values(), key=lambda g: (-g["cotizaciones"], g["clave"]))


def nombres_sin_correo() -> list[dict]:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT Pm, Codigo, Cliente FROM dbo.App_Finanzas_Pricing_Cotizacion "
                    "WHERE Eliminada = 0 AND Pm IS NOT NULL ORDER BY Fecha DESC, IdCotizacion DESC")
        filas = [{"pm": r.Pm, "codigo": r.Codigo, "cliente": r.Cliente} for r in cur.fetchall()]
        cur.execute("SELECT NombreClave FROM dbo.App_Finanzas_Pricing_UsuarioNombre")
        claves = {r.NombreClave for r in cur.fetchall()}
    return agrupar_sin_correo(filas, claves)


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


def check_comercial(rol: str, puede_aprobar: bool, n_nombres: int | None = None) -> None:
    """Reglas puras del rol COMERCIAL. Lanza Conflict."""
    if rol != COMERCIAL:
        return
    if puede_aprobar:
        raise Conflict("Un usuario COMERCIAL no puede aprobar cotizaciones.")
    if n_nombres is not None and n_nombres < 1:
        raise Conflict("Un usuario COMERCIAL necesita al menos un nombre en cotizaciones.")


def create_user(email: str, rol: str, puede_aprobar: bool, *, actor: str, nombres: list[str] | None = None) -> dict:
    e = normalize_email(email)
    if not valid_email(e):
        raise Conflict("Correo con formato invalido.")
    if rol not in ROLES:
        raise Conflict("Rol invalido.")
    pares = _validar_nombres(nombres) if rol == COMERCIAL else []
    check_comercial(rol, puede_aprobar, len(pares))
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
        for nombre, clave in pares:
            _insertar_nombre(cur, e, nombre, clave, actor)
        conn.commit()
    return get_user_con_nombres(e)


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
        check_comercial(nuevo_rol, nuevo_aprob)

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
        if current["rol"] == COMERCIAL and nuevo_rol != COMERCIAL:
            # Deja de ser comercial: sus nombres quedan libres (vuelven a "Nombres sin correo").
            cur.execute("SELECT Nombre FROM dbo.App_Finanzas_Pricing_UsuarioNombre WHERE Email = ?", e)
            for r in cur.fetchall():
                _log(cur, e, "NOMBRE", r.Nombre, None, actor)
            cur.execute("DELETE FROM dbo.App_Finanzas_Pricing_UsuarioNombre WHERE Email = ?", e)
        conn.commit()
    return get_user_con_nombres(e)
