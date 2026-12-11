"""Proceso en segundo plano de correos: encola el resumen diario y envia la bandeja de salida por Graph.

Seguro con varias instancias: el resumen tiene indice unico por dia y los correos se reclaman con READPAST.
Un fallo de correo nunca bloquea la aprobacion: queda registrado en dbo.App_Finanzas_Pricing_Correo.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.services import approval_repository as repo
from app.services import email_templates as tpl
from app.services import mail_service

log = logging.getLogger("pricing.mail.worker")

DEFAULT_TZ = "America/Bogota"


class SolicitudNoPendiente(Exception):
    pass

RESUMEN_VENTANA_HORAS = 4  # si la API estuvo caida a la hora exacta, se envia dentro de esta ventana


def _tz(cfg: dict[str, str]):
    """Zona IANA explicita (por defecto America/Bogota). El contenedor corre en UTC; requiere tzdata."""
    name = (cfg.get("Correo.Resumen.ZonaHoraria") or "").strip()
    if name and name != DEFAULT_TZ:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            log.warning("Zona horaria invalida en Correo.Resumen.ZonaHoraria (%r); se usa %s.", name, DEFAULT_TZ)
    return ZoneInfo(DEFAULT_TZ)


def _hora(cfg: dict[str, str]) -> time:
    try:
        hh, mm = (cfg.get("Correo.Resumen.Hora") or "07:00").split(":")
        return time(int(hh), int(mm))
    except ValueError:
        return time(7, 0)


def _dias_habiles(cfg: dict[str, str]) -> set[int]:
    raw = cfg.get("Correo.Resumen.DiasHabiles") or "1,2,3,4,5"
    return {int(x) for x in raw.replace(";", ",").split(",") if x.strip().isdigit()}


def envio_habilitado(cfg: dict[str, str]) -> bool:
    return (cfg.get("Correo.EnvioHabilitado") or "0").strip() == "1"


def resumen_debe_encolarse(local_now: datetime, cfg: dict[str, str], festivos: set[date]) -> bool:
    if local_now.isoweekday() not in _dias_habiles(cfg):
        return False
    if (cfg.get("Correo.Resumen.ExcluirFestivos") or "0").strip() == "1" and local_now.date() in festivos:
        return False
    inicio = datetime.combine(local_now.date(), _hora(cfg), tzinfo=local_now.tzinfo)
    return inicio <= local_now < inicio + timedelta(hours=RESUMEN_VENTANA_HORAS)


def _dias_sin_movimiento(cfg: dict[str, str]) -> int:
    try:
        return max(int(cfg.get("Correo.Resumen.DiasSinMovimiento") or "7"), 1)
    except ValueError:
        return 7


def _render(mail: dict, cfg: dict[str, str]) -> str:
    base_url = cfg.get("App.UrlBase") or ""
    if mail["tipo"] == "solicitud_aprobacion":
        aprobacion = repo.get_aprobacion_by_id(mail["id_aprobacion"])
        horas = repo.token_horas(cfg)
        # Token nuevo en cada envio: invalida cualquier enlace anterior de esta solicitud.
        token = repo.emitir_token(mail["id_aprobacion"], horas)
        if token is None:
            raise SolicitudNoPendiente()
        return tpl.render_solicitud(aprobacion, base_url, token, horas)
    if mail["tipo"] == "resultado_aprobacion":
        return tpl.render_resultado(repo.get_aprobacion_by_id(mail["id_aprobacion"]), base_url)
    if mail["tipo"] == "resumen_diario":
        fecha = mail["fecha_clave"]
        return tpl.render_resumen(repo.get_resumen_data(_dias_sin_movimiento(cfg)),
                                  fecha.isoformat() if hasattr(fecha, "isoformat") else str(fecha))
    raise ValueError(f"Tipo de correo desconocido: {mail['tipo']}")


def process_outbox(cfg: dict[str, str], limit: int = 10) -> int:
    """Envia los correos pendientes. Devuelve cuantos se procesaron."""
    mails = repo.claim_pending_mails(limit)
    for mail in mails:
        if not envio_habilitado(cfg):
            # Se descarta (no queda pendiente) para no enviar correos viejos en bloque al activar el envio.
            repo.mark_mail(mail["id"], "descartado", error="Envio deshabilitado (Correo.EnvioHabilitado=0).")
            continue
        if not mail_service.is_configured():
            repo.mark_mail(mail["id"], "error",
                           error=f"Correo no configurado: faltan {', '.join(mail_service.missing_settings())}.")
            continue
        bad = mail_service.disallowed_recipients(mail["para"] + mail["cc"], repo.allowed_domains(cfg))
        if bad:
            repo.mark_mail(mail["id"], "error", error=f"Destinatarios fuera de los dominios permitidos: {', '.join(bad)}.")
            continue
        try:
            html_body = _render(mail, cfg)
            result = mail_service.send_mail(mail["para"], mail["asunto"], html_body, cc=mail["cc"] or None)
            repo.mark_mail(mail["id"], "enviado", request_id=result.request_id)
        except SolicitudNoPendiente:
            repo.mark_mail(mail["id"], "descartado", error="La solicitud ya no esta pendiente.")
        except mail_service.MailError as exc:
            repo.mark_mail(mail["id"], "error", error=str(exc), request_id=exc.request_id)
        except Exception as exc:  # nunca deja un correo en 'enviando' por un error inesperado
            log.exception("Error inesperado procesando correo %s", mail["id"])
            repo.mark_mail(mail["id"], "error", error=f"Error inesperado: {type(exc).__name__}.")
    return len(mails)


def tick(now_utc: datetime | None = None) -> None:
    now_utc = now_utc or datetime.now(timezone.utc)
    cfg = repo.get_config()
    local_now = now_utc.astimezone(_tz(cfg))
    festivos = set()
    if (cfg.get("Correo.Resumen.ExcluirFestivos") or "0").strip() == "1":
        festivos = repo.get_festivos(local_now.date(), local_now.date())
    if resumen_debe_encolarse(local_now, cfg, festivos) and repo.enqueue_resumen(local_now.date(), cfg):
        log.info("Resumen diario encolado para %s.", local_now.date().isoformat())
    process_outbox(cfg)


async def run_forever(interval_seconds: int) -> None:
    log.info("Proceso de correos iniciado (cada %s s).", interval_seconds)
    while True:
        try:
            await asyncio.to_thread(tick)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Fallo el ciclo del proceso de correos; se reintenta en el siguiente ciclo.")
        await asyncio.sleep(interval_seconds)
