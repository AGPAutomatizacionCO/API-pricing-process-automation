"""Aprobacion de cotizaciones y bandeja de salida de correos (Azure SQL, script 003_aprobacion_correos.sql).

Flujo: abierta --solicitar--> en_aprobacion --aprobar--> aprobada
                       en_aprobacion --rechazar/cancelar--> abierta
Los correos no se envian aqui: se insertan en dbo.App_Finanzas_Pricing_Correo en la MISMA transaccion
que el cambio de estado, y el proceso de app.services.mail_worker los envia por Graph.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import date
from typing import Any

import pyodbc

from app.core.config import get_settings
from app.core.db import get_connection
from app.services import email_templates, user_repository
from app.services.mail_service import disallowed_recipients, normalize_addresses
from app.services.pricing_repository import Conflict, NotFound, _write_audit


class Forbidden(Exception):
    pass


class Gone(Exception):
    """El enlace del correo expiro o ya se uso."""


DEFAULT_ALLOWED_DOMAINS = ["agpglass.com"]
DEFAULT_TOKEN_HORAS = 72


# ── Token del enlace (opaco, 256 bits, un solo uso, con expiracion) ──
# Solo se guarda su SHA-256. El token en claro va unicamente en el correo (fragmento #t=, que el navegador
# no envia al servidor). Abrir el enlace (GET) nunca cambia estado: la decision exige POST autenticado
# del aprobador configurado + este token.

def new_token() -> tuple[str, bytes]:
    token = secrets.token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def token_horas(cfg: dict[str, str]) -> int:
    try:
        return min(max(int(cfg.get("Aprobacion.TokenHoras") or DEFAULT_TOKEN_HORAS), 1), 24 * 30)
    except ValueError:
        return DEFAULT_TOKEN_HORAS


def validar_token(token: str | None, stored_hash: bytes | None, vigente: bool, usado: bool) -> None:
    """Lanza Forbidden si el token no corresponde y Gone si ya se uso o expiro."""
    # Primero que el token corresponda: sin el token no se revela si el enlace esta usado o vencido.
    if not token or not stored_hash or not hmac.compare_digest(token_hash(token), bytes(stored_hash)):
        raise Forbidden("Enlace de aprobacion invalido. Usa el enlace del correo mas reciente.")
    if usado:
        raise Gone("Este enlace ya se uso. Abre la cotizacion desde el correo mas reciente.")
    if not vigente:
        raise Gone("El enlace de aprobacion expiro. Pide que se reenvie la solicitud.")


def emitir_token(id_aprobacion: int, horas: int) -> str | None:
    """Genera un token nuevo (invalida el anterior). None si la solicitud ya no esta pendiente."""
    token, digest = new_token()
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Aprobacion
               SET TokenHash = ?, TokenExpiraUtc = DATEADD(HOUR, ?, SYSUTCDATETIME()), TokenUsadoEnUtc = NULL
             WHERE IdAprobacion = ? AND Estado = 'pendiente'
            """,
            digest, horas, id_aprobacion,
        )
        if cur.rowcount == 0:
            return None
        conn.commit()
    return token


# ── Configuracion (dbo.App_Finanzas_Pricing_Config) ───────────

def _read_config(cur) -> dict[str, str]:
    cur.execute("SELECT Clave, Valor FROM dbo.App_Finanzas_Pricing_Config")
    return {r.Clave: (r.Valor or "") for r in cur.fetchall()}


def get_config() -> dict[str, str]:
    with get_connection() as conn:
        return _read_config(conn.cursor())


def allowed_domains(cfg: dict[str, str]) -> list[str]:
    return normalize_addresses(cfg.get("Correo.DominiosPermitidos")) or DEFAULT_ALLOWED_DOMAINS


def get_festivos(desde: date, hasta: date) -> set[date]:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT Fecha FROM dbo.App_Finanzas_Pricing_Festivo WHERE Fecha BETWEEN ? AND ?", desde, hasta)
        return {r.Fecha for r in cur.fetchall()}


def _sender() -> str:
    return get_settings().mail_sender.strip() or "(MAIL_SENDER sin configurar)"


def _one_line(text: str, limit: int) -> str:
    return " ".join((text or "").split())[:limit]


MAX_APROBADOR_ASIGNADO = 256   # ancho de App_Finanzas_Pricing_Aprobacion.AprobadorAsignado
NOTA_KEY = "nota_solicitante"  # la nota viaja dentro del SnapshotJson de la solicitud (sin cambio de esquema)


def default_asunto(codigo: str, cliente: str | None) -> str:
    return f"Aprobacion requerida: {codigo} - {cliente or 'sin cliente'}"


def resolver_destinatarios(payload: dict, approvers: list[str], solicitante: str,
                           domains: list[str]) -> tuple[list[str], list[str]]:
    """Para y CC del correo de solicitud. Lanza Conflict con un mensaje para el usuario si no son validos.

    - para: omitido = todos los aprobadores vigentes. Si viene, cada correo debe ser aprobador vigente
      ("Puede aprobar" en Usuarios y roles): solo ellos pueden decidir con el enlace.
    - cc: omitido = el solicitante. Si viene, cualquier correo de los dominios permitidos; se quitan los que ya
      estan en para.
    """
    vigentes = normalize_addresses(approvers)
    if payload.get("para") is None:
        para = vigentes
    else:
        para = normalize_addresses(payload.get("para"))
        if not para:
            raise Conflict("Agrega al menos un aprobador en 'Para'.")
        no_aprob = [e for e in para if e not in vigentes]
        if no_aprob:
            raise Conflict(f"No tienen 'Puede aprobar' en Usuarios y roles: {', '.join(no_aprob)}.")
    if not para:
        raise Conflict("No hay aprobador activo. Marca 'Puede aprobar' a un usuario en Usuarios y roles.")
    if len(";".join(para)) > MAX_APROBADOR_ASIGNADO:
        raise Conflict("Demasiados aprobadores en 'Para'.")
    bad = disallowed_recipients(para, domains)
    if bad:
        raise Conflict(f"Aprobadores fuera de los dominios permitidos: {', '.join(bad)}.")

    if payload.get("cc") is None:
        cc = [solicitante] if solicitante and not disallowed_recipients([solicitante], domains) else []
    else:
        cc = normalize_addresses(payload.get("cc"))
        bad = disallowed_recipients(cc, domains)
        if bad:
            raise Conflict(f"Correos en copia fuera de los dominios permitidos ({', '.join(domains)}): {', '.join(bad)}.")
    cc = [e for e in cc if e not in para]
    return para, cc


def _enqueue_mail(cur, *, tipo: str, para: list[str], asunto: str, cc: list[str] | None = None,
                  id_aprobacion: int | None = None, fecha_clave: date | None = None) -> None:
    cur.execute(
        """
        INSERT INTO dbo.App_Finanzas_Pricing_Correo (Tipo, IdAprobacion, FechaClave, Remitente, Para, Cc, Asunto)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        tipo, id_aprobacion, fecha_clave, _sender(), ";".join(para)[:1000],
        ";".join(cc)[:1000] if cc else None, _one_line(asunto, 400),
    )


# ── Lectura ──────────────────────────────────────────────────

_APROB_SELECT = """
    SELECT a.IdAprobacion, a.IdPublico, a.Estado, a.Solicitante, a.SolicitadoEnUtc, a.AprobadorAsignado,
           a.DecididoPor, a.DecididoEnUtc, a.Comentario, a.CostoTotal, a.PrecioMin, a.PrecioTarget,
           a.MargenPct, a.Escenario, a.HuellaPrecios, a.SnapshotJson, a.TokenExpiraUtc, a.TokenUsadoEnUtc,
           c.Codigo, c.Fecha, c.UnidadComercial, c.Cliente, c.Pm, c.Programa, c.Estado AS EstadoCotizacion,
           (SELECT COUNT(*) FROM dbo.App_Finanzas_Pricing_CotizacionPieza p WHERE p.IdCotizacion = c.IdCotizacion) AS NumPiezas,
           (SELECT SUM(p.Piezas * p.Sets) FROM dbo.App_Finanzas_Pricing_CotizacionPieza p WHERE p.IdCotizacion = c.IdCotizacion) AS TotalUnidades
    FROM dbo.App_Finanzas_Pricing_Aprobacion a
    JOIN dbo.App_Finanzas_Pricing_Cotizacion c ON c.IdCotizacion = a.IdCotizacion
"""


def _num(v):
    return float(v) if v is not None else None


def _iso(v):
    return v.isoformat() if v is not None else None


def _snap(snapshot_json: str | None) -> dict:
    try:
        snap = json.loads(snapshot_json) if snapshot_json else None
    except ValueError:
        return {}
    return snap if isinstance(snap, dict) else {}


def _nota(snapshot_json: str | None) -> str | None:
    nota = _snap(snapshot_json).get(NOTA_KEY)
    return nota if isinstance(nota, str) and nota.strip() else None


def _analisis(snapshot_json: str | None) -> dict | None:
    """Analisis narrativo + tabla de mercado capturados por el cotizador (normalizado, ver email_templates)."""
    return email_templates.analisis_seguro(_snap(snapshot_json).get(email_templates.ANALISIS_KEY))


def _aprob_row(row, with_snapshot: bool = True) -> dict[str, Any]:
    data = {
        "id": row.IdAprobacion,
        "id_publico": str(row.IdPublico).lower(),
        "estado": row.Estado,
        "solicitante": row.Solicitante,
        "solicitado_en": _iso(row.SolicitadoEnUtc),
        "aprobador_asignado": row.AprobadorAsignado,
        "decidido_por": row.DecididoPor,
        "decidido_en": _iso(row.DecididoEnUtc),
        "comentario": row.Comentario,
        "costo_total": _num(row.CostoTotal),
        "precio_min": _num(row.PrecioMin),
        "precio_target": _num(row.PrecioTarget),
        "margen_pct": _num(row.MargenPct),
        "escenario": row.Escenario,
        "huella_precios": row.HuellaPrecios,
        "enlace_expira_en": _iso(row.TokenExpiraUtc),
        "enlace_usado_en": _iso(row.TokenUsadoEnUtc),
        "cotizacion": {
            "codigo": row.Codigo,
            "fecha": _iso(row.Fecha),
            "unidad_comercial": row.UnidadComercial,
            "cliente": row.Cliente,
            "pm": row.Pm,
            "programa": row.Programa,
            "estado": row.EstadoCotizacion,
            "num_piezas": row.NumPiezas,
            "total_unidades": row.TotalUnidades,
        },
    }
    data["nota"] = _nota(row.SnapshotJson)
    data["analisis"] = _analisis(row.SnapshotJson)
    if with_snapshot:
        data["snapshot"] = json.loads(row.SnapshotJson)
    return data


def get_aprobacion(id_publico: str) -> dict:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(_APROB_SELECT + " WHERE a.IdPublico = ?", id_publico)
        row = cur.fetchone()
        if not row:
            raise NotFound("Solicitud de aprobacion no encontrada.")
        return _aprob_row(row)


def get_aprobacion_by_id(id_aprobacion: int) -> dict:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(_APROB_SELECT + " WHERE a.IdAprobacion = ?", id_aprobacion)
        row = cur.fetchone()
        if not row:
            raise NotFound("Solicitud de aprobacion no encontrada.")
        return _aprob_row(row, with_snapshot=False)


def list_aprobaciones_cotizacion(codigo: str) -> list[dict]:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(_APROB_SELECT + " WHERE c.Codigo = ? AND c.Eliminada = 0 ORDER BY a.SolicitadoEnUtc DESC", codigo)
        return [_aprob_row(r, with_snapshot=False) for r in cur.fetchall()]


# ── Solicitar ────────────────────────────────────────────────

def solicitar_aprobacion(codigo: str, payload: dict, *, user: dict, ip: str | None) -> dict:
    with get_connection() as conn:
        cur = conn.cursor()
        cfg = _read_config(cur)
        # Aprobadores = usuarios activos con PuedeAprobar (vista "Usuarios y roles"). Config Aprobacion.Aprobadores
        # queda obsoleta (005_usuarios_roles.sql la uso solo para el seed).
        domains = allowed_domains(cfg)
        solicitante = (user.get("email") or "").lower()
        para, cc = resolver_destinatarios(payload, user_repository.list_approvers(cur), solicitante, domains)
        snapshot = dict(payload["snapshot"])
        snapshot.pop(NOTA_KEY, None)
        analisis = email_templates.analisis_seguro(snapshot.pop(email_templates.ANALISIS_KEY, None))
        if analisis:
            snapshot[email_templates.ANALISIS_KEY] = analisis
        nota = (payload.get("nota") or "").strip()
        if nota:
            snapshot[NOTA_KEY] = nota[:2000]

        cur.execute(
            """
            SELECT IdCotizacion, Estado, Cliente FROM dbo.App_Finanzas_Pricing_Cotizacion WITH (UPDLOCK, ROWLOCK)
            WHERE Codigo = ? AND Eliminada = 0
            """,
            codigo,
        )
        cot = cur.fetchone()
        if not cot:
            raise NotFound("Cotizacion no encontrada.")
        if cot.Estado != "abierta":
            raise Conflict(f"La cotizacion esta '{cot.Estado}'; solo se envian a aprobacion las abiertas.")

        cur.execute(
            """
            INSERT INTO dbo.App_Finanzas_Pricing_Aprobacion
                (IdCotizacion, Solicitante, AprobadorAsignado, CostoTotal, PrecioMin, PrecioTarget,
                 MargenPct, Escenario, HuellaPrecios, SnapshotJson)
            OUTPUT INSERTED.IdAprobacion, INSERTED.IdPublico
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            cot.IdCotizacion, user["email"], ";".join(para), payload.get("costo_total"),
            payload.get("precio_min"), payload.get("precio_target"), payload.get("margen_pct"),
            payload.get("escenario"), payload.get("huella"), json.dumps(snapshot, ensure_ascii=False),
        )
        id_aprobacion, id_publico = cur.fetchone()
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Cotizacion
               SET Estado = 'en_aprobacion', ModificadoPor = ?, ModificadoEnUtc = SYSUTCDATETIME()
             WHERE IdCotizacion = ?
            """,
            user["email"], cot.IdCotizacion,
        )
        asunto = _one_line(payload.get("asunto") or "", 400) or default_asunto(codigo, cot.Cliente)
        _enqueue_mail(
            cur, tipo="solicitud_aprobacion", id_aprobacion=id_aprobacion, para=para, cc=cc, asunto=asunto,
        )
        _write_audit(cur, user=user, evento="APROBACION_SOLICITADA", entidad="Cotizacion", entidad_id=codigo,
                     ip=ip, detalle={"id_aprobacion": id_aprobacion, "para": para, "cc": cc, "asunto": asunto})
        conn.commit()
    return get_aprobacion(str(id_publico))


def autoaprobar_admin(codigo: str, payload: dict, *, user: dict, ip: str | None) -> dict:
    """Un ADMIN aprueba su propia cotizacion sin pasar por otro aprobador (decision de IT, 2026-12-16).

    Crea la solicitud ya aprobada (Solicitante = AprobadorAsignado = DecididoPor = el ADMIN), deja la cotizacion
    'aprobada' con su precio minimo / target y no envia correos. Comentario obligatorio. Queda en la auditoria como
    APROBACION_AUTOAPROBADA (via "autoaprobacion-admin"). La regla "nadie decide su propia solicitud" sigue igual
    para las solicitudes enviadas a aprobacion.
    """
    if user.get("role") != "ADMIN":
        raise Forbidden("Solo un administrador puede aprobar su propia cotizacion.")
    comentario = (payload.get("comentario") or "").strip()[:2000]
    if not comentario:
        raise Conflict("La autoaprobacion requiere un comentario con el motivo.")
    email = (user.get("email") or "").lower()
    snapshot = dict(payload["snapshot"])
    snapshot.pop(NOTA_KEY, None)
    analisis = email_templates.analisis_seguro(snapshot.pop(email_templates.ANALISIS_KEY, None))
    if analisis:
        snapshot[email_templates.ANALISIS_KEY] = analisis

    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT IdCotizacion, Estado FROM dbo.App_Finanzas_Pricing_Cotizacion WITH (UPDLOCK, ROWLOCK)
            WHERE Codigo = ? AND Eliminada = 0
            """,
            codigo,
        )
        cot = cur.fetchone()
        if not cot:
            raise NotFound("Cotizacion no encontrada.")
        if cot.Estado != "abierta":
            raise Conflict(f"La cotizacion esta '{cot.Estado}'; solo se aprueban las abiertas.")

        cur.execute(
            """
            INSERT INTO dbo.App_Finanzas_Pricing_Aprobacion
                (IdCotizacion, Estado, Solicitante, AprobadorAsignado, DecididoPor, DecididoEnUtc, Comentario,
                 CostoTotal, PrecioMin, PrecioTarget, MargenPct, Escenario, HuellaPrecios, SnapshotJson)
            OUTPUT INSERTED.IdAprobacion, INSERTED.IdPublico
            VALUES (?, 'aprobada', ?, ?, ?, SYSUTCDATETIME(), ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            cot.IdCotizacion, email, email, email, comentario, payload.get("costo_total"),
            payload.get("precio_min"), payload.get("precio_target"), payload.get("margen_pct"),
            payload.get("escenario"), payload.get("huella"), json.dumps(snapshot, ensure_ascii=False),
        )
        id_aprobacion, id_publico = cur.fetchone()
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Cotizacion
               SET Estado = 'aprobada', PrecioMinAprobado = ?, PrecioTarget = ?,
                   ModificadoPor = ?, ModificadoEnUtc = SYSUTCDATETIME()
             WHERE IdCotizacion = ?
            """,
            payload.get("precio_min"), payload.get("precio_target"), email, cot.IdCotizacion,
        )
        _write_audit(cur, user=user, evento="APROBACION_AUTOAPROBADA", entidad="Cotizacion", entidad_id=codigo,
                     ip=ip, detalle={"id_aprobacion": id_aprobacion, "via": "autoaprobacion-admin"})
        conn.commit()
    return get_aprobacion(str(id_publico))


# ── Decidir / cancelar ───────────────────────────────────────

def _lock_aprobacion(cur, id_publico: str, *, from_link: bool = False):
    cur.execute(
        """
        SELECT a.IdAprobacion, a.IdCotizacion, a.Estado, a.Solicitante, a.AprobadorAsignado,
               a.PrecioMin, a.PrecioTarget, a.TokenHash,
               CAST(CASE WHEN a.TokenExpiraUtc > SYSUTCDATETIME() THEN 1 ELSE 0 END AS BIT) AS TokenVigente,
               CAST(CASE WHEN a.TokenUsadoEnUtc IS NOT NULL THEN 1 ELSE 0 END AS BIT) AS TokenUsado,
               c.Codigo, c.Cliente
        FROM dbo.App_Finanzas_Pricing_Aprobacion a WITH (UPDLOCK, ROWLOCK)
        JOIN dbo.App_Finanzas_Pricing_Cotizacion c WITH (UPDLOCK, ROWLOCK) ON c.IdCotizacion = a.IdCotizacion
        WHERE a.IdPublico = ?
        """,
        id_publico,
    )
    row = cur.fetchone()
    if not row:
        raise NotFound("Solicitud de aprobacion no encontrada.")
    if row.Estado != "pendiente":
        if from_link:
            raise Gone(f"La solicitud ya esta '{row.Estado}'; este enlace ya no aplica.")
        raise Conflict(f"La solicitud ya esta '{row.Estado}'.")
    return row


def es_aprobador_asignado(email: str | None, aprobador_asignado: str | None) -> bool:
    return bool(email) and email.strip().lower() in normalize_addresses(aprobador_asignado)


def es_solicitante(email: str | None, solicitante: str | None) -> bool:
    return bool(email) and email.strip().lower() == (solicitante or "").strip().lower()


def permiso_decidir(user: dict, aprobacion: dict, *, aprobador_activo: bool) -> str | None:
    """Como decide el usuario en la app: 'aprobador', 'admin' o None si no puede.

    - Nadie decide su propia solicitud (ni siendo ADMIN ni aprobador).
    - El aprobador asignado decide si sigue activo con "Puede aprobar" en Usuarios y roles.
    - Un ADMIN puede decidir cualquier solicitud ajena; su comentario es obligatorio (queda en la auditoria).
    """
    if aprobacion.get("estado") != "pendiente":
        return None
    email = user.get("email")
    if es_solicitante(email, aprobacion.get("solicitante")):
        return None
    if es_aprobador_asignado(email, aprobacion.get("aprobador_asignado")) and aprobador_activo:
        return "aprobador"
    if user.get("role") == "ADMIN":
        return "admin"
    return None


def _validar_decision(decision: str, comentario: str | None) -> str | None:
    if decision not in ("aprobar", "rechazar"):
        raise Conflict("Decision invalida.")
    comentario = (comentario or "").strip() or None
    if decision == "rechazar" and not comentario:
        raise Conflict("El rechazo requiere un comentario.")
    return comentario


def _denegar(cur, conn, row, *, user: dict, ip: str | None, evento: str, mensaje: str) -> None:
    _write_audit(cur, user=user, evento=evento, entidad="Cotizacion", entidad_id=row.Codigo,
                 resultado="DENIED", ip=ip, detalle={"id_aprobacion": row.IdAprobacion})
    conn.commit()
    raise Forbidden(mensaje)


def _registrar_decision(cur, row, *, nuevo: str, comentario: str | None, user: dict, ip: str | None,
                        cfg: dict[str, str], token_hash: bytes | None, via: str) -> None:
    """Registra la decision, mueve la cotizacion y encola el correo de resultado (misma transaccion)."""
    if token_hash is not None:
        # Un solo uso: el hash se borra en la misma sentencia que registra la decision.
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Aprobacion
               SET Estado = ?, DecididoPor = ?, DecididoEnUtc = SYSUTCDATETIME(), Comentario = ?,
                   TokenHash = NULL, TokenUsadoEnUtc = SYSUTCDATETIME()
             WHERE IdAprobacion = ? AND Estado = 'pendiente' AND TokenHash = ?
            """,
            nuevo, user["email"], comentario, row.IdAprobacion, token_hash,
        )
    else:
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Aprobacion
               SET Estado = ?, DecididoPor = ?, DecididoEnUtc = SYSUTCDATETIME(), Comentario = ?, TokenHash = NULL
             WHERE IdAprobacion = ? AND Estado = 'pendiente'
            """,
            nuevo, user["email"], comentario, row.IdAprobacion,
        )
    if cur.rowcount == 0:
        raise Conflict("La solicitud cambio mientras se decidia. Recarga y reintenta.")
    if nuevo == "aprobada":
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Cotizacion
               SET Estado = 'aprobada', PrecioMinAprobado = ?, PrecioTarget = ?,
                   ModificadoPor = ?, ModificadoEnUtc = SYSUTCDATETIME()
             WHERE IdCotizacion = ?
            """,
            row.PrecioMin, row.PrecioTarget, user["email"], row.IdCotizacion,
        )
    else:
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Cotizacion
               SET Estado = 'abierta', ModificadoPor = ?, ModificadoEnUtc = SYSUTCDATETIME()
             WHERE IdCotizacion = ?
            """,
            user["email"], row.IdCotizacion,
        )
    solicitante = (row.Solicitante or "").lower()
    if solicitante and not disallowed_recipients([solicitante], allowed_domains(cfg)):
        verbo = "aprobada" if nuevo == "aprobada" else "rechazada"
        _enqueue_mail(cur, tipo="resultado_aprobacion", id_aprobacion=row.IdAprobacion, para=[solicitante],
                      asunto=f"Cotizacion {verbo}: {row.Codigo} - {row.Cliente or 'sin cliente'}")
    _write_audit(cur, user=user, evento="APROBACION_" + nuevo.upper(), entidad="Cotizacion",
                 entidad_id=row.Codigo, ip=ip, detalle={"id_aprobacion": row.IdAprobacion, "via": via})


def decidir_aprobacion(id_publico: str, decision: str, comentario: str | None, token: str | None, *,
                       user: dict, ip: str | None) -> dict:
    """Decision con el enlace de un correo anterior (token de un solo uso). Se mantiene por compatibilidad:
    los correos nuevos llevan a Pricing Studio, donde se decide con decidir_en_app."""
    comentario = _validar_decision(decision, comentario)
    with get_connection() as conn:
        cur = conn.cursor()
        cfg = _read_config(cur)
        row = _lock_aprobacion(cur, id_publico, from_link=True)
        if es_solicitante(user.get("email"), row.Solicitante):
            _denegar(cur, conn, row, user=user, ip=ip, evento="APROBACION_PROPIA_DENEGADA",
                     mensaje="No puedes aprobar ni rechazar tu propia solicitud.")
        # El permiso es el aprobador ASIGNADO a esta solicitud (fijado al solicitar), no el rol de la app.
        if not es_aprobador_asignado(user.get("email"), row.AprobadorAsignado):
            _denegar(cur, conn, row, user=user, ip=ip, evento="APROBACION_NO_AUTORIZADA",
                     mensaje="Solo el aprobador asignado a esta solicitud puede aprobar o rechazar.")
        if not user_repository.is_active_approver(user.get("email"), cur):
            _denegar(cur, conn, row, user=user, ip=ip, evento="APROBACION_APROBADOR_INACTIVO",
                     mensaje="Tu usuario ya no esta activo como aprobador (Usuarios y roles). "
                             "Cancela la solicitud y enviala de nuevo para asignar otro aprobador.")
        try:
            validar_token(token, row.TokenHash, bool(row.TokenVigente), bool(row.TokenUsado))
        except (Forbidden, Gone) as exc:
            _write_audit(cur, user=user, evento="APROBACION_TOKEN_RECHAZADO", entidad="Cotizacion",
                         entidad_id=row.Codigo, resultado="DENIED", ip=ip,
                         detalle={"id_aprobacion": row.IdAprobacion, "motivo": type(exc).__name__})
            conn.commit()
            raise
        nuevo = "aprobada" if decision == "aprobar" else "rechazada"
        _registrar_decision(cur, row, nuevo=nuevo, comentario=comentario, user=user, ip=ip, cfg=cfg,
                            token_hash=bytes(row.TokenHash), via="enlace")
        conn.commit()
    return get_aprobacion(id_publico)


def decidir_en_app(id_publico: str, decision: str, comentario: str | None, *,
                   user: dict, ip: str | None) -> dict:
    """Decision desde Pricing Studio con la sesion corporativa (sin token): aprobador asignado o ADMIN."""
    comentario = _validar_decision(decision, comentario)
    with get_connection() as conn:
        cur = conn.cursor()
        cfg = _read_config(cur)
        row = _lock_aprobacion(cur, id_publico)
        como = permiso_decidir(
            user,
            {"estado": row.Estado, "solicitante": row.Solicitante, "aprobador_asignado": row.AprobadorAsignado},
            aprobador_activo=user_repository.is_active_approver(user.get("email"), cur),
        )
        if como is None:
            if es_solicitante(user.get("email"), row.Solicitante):
                _denegar(cur, conn, row, user=user, ip=ip, evento="APROBACION_PROPIA_DENEGADA",
                         mensaje="No puedes aprobar ni rechazar tu propia solicitud.")
            _denegar(cur, conn, row, user=user, ip=ip, evento="APROBACION_NO_AUTORIZADA",
                     mensaje="Solo el aprobador asignado (activo en Usuarios y roles) o un administrador "
                             "puede aprobar o rechazar esta solicitud.")
        if como == "admin" and not comentario:
            raise Conflict("Como administrador, escribe un comentario con el motivo de la decision.")
        nuevo = "aprobada" if decision == "aprobar" else "rechazada"
        _registrar_decision(cur, row, nuevo=nuevo, comentario=comentario, user=user, ip=ip, cfg=cfg,
                            token_hash=None, via="app-admin" if como == "admin" else "app")
        conn.commit()
    return get_aprobacion(id_publico)


def list_pendientes_para(user: dict) -> list[dict]:
    """Solicitudes pendientes que este usuario puede decidir (aviso "Por decidir" de Estado de Cotizaciones)."""
    with get_connection() as conn:
        cur = conn.cursor()
        activo = user_repository.is_active_approver(user.get("email"), cur)
        cur.execute(_APROB_SELECT + """
            WHERE a.Estado = 'pendiente' AND c.Eliminada = 0 ORDER BY a.SolicitadoEnUtc
        """)
        rows = [_aprob_row(r, with_snapshot=False) for r in cur.fetchall()]
    out = []
    for a in rows:
        como = permiso_decidir(user, a, aprobador_activo=activo)
        if como:
            a["como"] = como
            out.append(a)
    return out


def cancelar_aprobacion(id_publico: str, *, user: dict, ip: str | None) -> dict:
    with get_connection() as conn:
        cur = conn.cursor()
        row = _lock_aprobacion(cur, id_publico)
        es_solicitante = (row.Solicitante or "").lower() == (user.get("email") or "").lower()
        if not es_solicitante and user.get("role") != "ADMIN":
            raise Forbidden("Solo quien la solicito o un administrador puede cancelar la solicitud.")
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Aprobacion
               SET Estado = 'cancelada', DecididoPor = ?, DecididoEnUtc = SYSUTCDATETIME(), TokenHash = NULL
             WHERE IdAprobacion = ? AND Estado = 'pendiente'
            """,
            user["email"], row.IdAprobacion,
        )
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Cotizacion
               SET Estado = 'abierta', ModificadoPor = ?, ModificadoEnUtc = SYSUTCDATETIME()
             WHERE IdCotizacion = ?
            """,
            user["email"], row.IdCotizacion,
        )
        _write_audit(cur, user=user, evento="APROBACION_CANCELADA", entidad="Cotizacion",
                     entidad_id=row.Codigo, ip=ip, detalle={"id_aprobacion": row.IdAprobacion})
        conn.commit()
    return get_aprobacion(id_publico)


def reenviar_solicitud(id_publico: str, *, user: dict, ip: str | None) -> dict:
    """Vuelve a enviar el correo de solicitud con un token nuevo (el enlace anterior deja de servir)."""
    with get_connection() as conn:
        cur = conn.cursor()
        row = _lock_aprobacion(cur, id_publico)
        es_solicitante = (row.Solicitante or "").lower() == (user.get("email") or "").lower()
        es_aprobador = es_aprobador_asignado(user.get("email"), row.AprobadorAsignado)
        if not (es_solicitante or es_aprobador or user.get("role") == "ADMIN"):
            raise Forbidden("Solo el solicitante, el aprobador o un administrador puede reenviar la solicitud.")
        cur.execute(
            "UPDATE dbo.App_Finanzas_Pricing_Aprobacion SET TokenHash = NULL WHERE IdAprobacion = ?",
            row.IdAprobacion,
        )
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Correo
               SET Estado = 'pendiente', UltimoError = NULL
             WHERE IdAprobacion = ? AND Tipo = 'solicitud_aprobacion' AND Estado <> 'enviando'
            """,
            row.IdAprobacion,
        )
        if cur.rowcount == 0:
            raise Conflict("El correo de solicitud se esta enviando en este momento. Intenta en un minuto.")
        _write_audit(cur, user=user, evento="APROBACION_REENVIADA", entidad="Cotizacion",
                     entidad_id=row.Codigo, ip=ip, detalle={"id_aprobacion": row.IdAprobacion})
        conn.commit()
    return get_aprobacion(id_publico)


# ── Resumen diario ───────────────────────────────────────────

def enqueue_resumen(fecha: date, cfg: dict[str, str]) -> bool:
    """Encola el resumen del dia. False si ya existia (indice unico por FechaClave)."""
    para = normalize_addresses(cfg.get("Correo.Resumen.Destinatarios"))
    if not para:
        return False
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            _enqueue_mail(cur, tipo="resumen_diario", fecha_clave=fecha, para=para,
                          asunto=f"Pricing - resumen de cotizaciones {fecha.isoformat()}")
            conn.commit()
        return True
    except pyodbc.IntegrityError:
        return False


def get_resumen_data(dias_sin_movimiento: int) -> dict[str, Any]:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT Estado, COUNT(*) AS Total FROM dbo.App_Finanzas_Pricing_Cotizacion
            WHERE Eliminada = 0 GROUP BY Estado
            """
        )
        conteo = {r.Estado: r.Total for r in cur.fetchall()}

        cur.execute(_APROB_SELECT + """
            WHERE a.Estado = 'pendiente' AND c.Eliminada = 0 ORDER BY a.SolicitadoEnUtc
        """)
        pendientes = [_aprob_row(r, with_snapshot=False) for r in cur.fetchall()]

        cur.execute(_APROB_SELECT + """
            WHERE a.Estado IN ('aprobada', 'rechazada') AND c.Eliminada = 0
              AND a.DecididoEnUtc >= DATEADD(HOUR, -24, SYSUTCDATETIME())
            ORDER BY a.DecididoEnUtc DESC
        """)
        decididas = [_aprob_row(r, with_snapshot=False) for r in cur.fetchall()]

        cur.execute(
            """
            SELECT Codigo, Cliente, Programa, CreadoPor, COALESCE(ModificadoEnUtc, CreadoEnUtc) AS UltimoCambio
            FROM dbo.App_Finanzas_Pricing_Cotizacion
            WHERE Eliminada = 0 AND Estado = 'abierta'
              AND COALESCE(ModificadoEnUtc, CreadoEnUtc) < DATEADD(DAY, -?, SYSUTCDATETIME())
            ORDER BY UltimoCambio
            """,
            dias_sin_movimiento,
        )
        sin_movimiento = [
            {"codigo": r.Codigo, "cliente": r.Cliente, "programa": r.Programa,
             "creado_por": r.CreadoPor, "ultimo_cambio": _iso(r.UltimoCambio)}
            for r in cur.fetchall()
        ]
    return {"conteo": conteo, "pendientes": pendientes, "decididas": decididas,
            "sin_movimiento": sin_movimiento, "dias_sin_movimiento": dias_sin_movimiento}


# ── Bandeja de salida ────────────────────────────────────────

def claim_pending_mails(limit: int = 10) -> list[dict]:
    """Marca como 'enviando' hasta `limit` correos pendientes y los devuelve.
    READPAST evita que dos instancias tomen el mismo correo."""
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE TOP (?) dbo.App_Finanzas_Pricing_Correo WITH (ROWLOCK, READPAST, UPDLOCK)
               SET Estado = 'enviando', Intentos = Intentos + 1
            OUTPUT INSERTED.IdCorreo, INSERTED.Tipo, INSERTED.IdAprobacion, INSERTED.FechaClave,
                   INSERTED.Para, INSERTED.Cc, INSERTED.Asunto
             WHERE Estado = 'pendiente'
            """,
            limit,
        )
        rows = [
            {"id": r.IdCorreo, "tipo": r.Tipo, "id_aprobacion": r.IdAprobacion, "fecha_clave": r.FechaClave,
             "para": normalize_addresses(r.Para), "cc": normalize_addresses(r.Cc), "asunto": r.Asunto}
            for r in cur.fetchall()
        ]
        conn.commit()
    return rows


def mark_mail(id_correo: int, estado: str, *, error: str | None = None, request_id: str | None = None) -> None:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Correo
               SET Estado = ?, UltimoError = ?, GraphRequestId = COALESCE(?, GraphRequestId),
                   EnviadoEnUtc = CASE WHEN ? = 'enviado' THEN SYSUTCDATETIME() ELSE EnviadoEnUtc END,
                   Remitente = CASE WHEN ? = 'enviado' THEN ? ELSE Remitente END
             WHERE IdCorreo = ?
            """,
            estado, (error or None) and error[:2000], request_id, estado, estado, _sender(), id_correo,
        )
        conn.commit()
