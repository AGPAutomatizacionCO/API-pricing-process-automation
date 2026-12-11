"""Envio de correo por Microsoft Graph (sendMail) con la App Registration pricing-process-automation-mail.

- Credencial: ClientSecretCredential EXPLICITO con GRAPH_TENANT_ID / GRAPH_CLIENT_ID / GRAPH_CLIENT_SECRET.
  Nunca DefaultAzureCredential ni variables AZURE_*: romperian la Managed Identity que usa SQL.
- Remitente: MAIL_SENDER (buzon atcol@agpglass.com).
- Nunca se registra el secreto, el token, la respuesta de autenticacion, el cuerpo HTML ni los adjuntos.
"""
from __future__ import annotations

import base64
import logging
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

import requests

from app.core.config import get_settings

log = logging.getLogger("pricing.mail")

GRAPH_SCOPE = "https://graph.microsoft.com/.default"
GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
HTTP_TIMEOUT_SECONDS = 30
MAX_ATTACHMENTS_BYTES = 3 * 1024 * 1024
RETRY_STATUSES = {429, 503, 504}
MAX_RETRIES = 3
BACKOFF_SECONDS = (2, 4, 8)
MAX_RETRY_AFTER_SECONDS = 60

REQUIRED_SETTINGS = {
    "GRAPH_TENANT_ID": "graph_tenant_id",
    "GRAPH_CLIENT_ID": "graph_client_id",
    "GRAPH_CLIENT_SECRET": "graph_client_secret",
    "MAIL_SENDER": "mail_sender",
}

# Reemplazables en pruebas.
_sleep = time.sleep
_post = requests.post


class MailError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None, request_id: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.request_id = request_id


class MailNotConfigured(MailError):
    pass


class MailAuthError(MailError):
    pass


class MailForbidden(MailError):
    pass


class MailSenderNotFound(MailError):
    pass


class MailAttachmentsTooLarge(MailError):
    pass


@dataclass(frozen=True)
class MailResult:
    status_code: int
    request_id: str | None
    client_request_id: str


# ── Configuracion ─────────────────────────────────────────────

def _setting_value(attr: str) -> str:
    value = getattr(get_settings(), attr)
    if hasattr(value, "get_secret_value"):
        value = value.get_secret_value()
    return (value or "").strip()


def missing_settings() -> list[str]:
    """Nombres de las variables GRAPH_*/MAIL_SENDER que faltan (nunca sus valores)."""
    return [env for env, attr in REQUIRED_SETTINGS.items() if not _setting_value(attr)]


def is_configured() -> bool:
    return not missing_settings()


def check_configuration_at_startup() -> bool:
    missing = missing_settings()
    if missing:
        log.warning("Correo deshabilitado: faltan variables de entorno %s.", ", ".join(missing))
        return False
    log.info("Correo por Graph habilitado. Remitente: %s.", _setting_value("mail_sender"))
    return True


# ── Credencial (una sola instancia; azure-identity cachea y renueva el token) ──

_credential = None
_credential_lock = threading.Lock()


def _get_credential():
    global _credential
    if _credential is None:
        with _credential_lock:
            if _credential is None:
                from azure.identity import ClientSecretCredential

                _credential = ClientSecretCredential(
                    tenant_id=_setting_value("graph_tenant_id"),
                    client_id=_setting_value("graph_client_id"),
                    client_secret=_setting_value("graph_client_secret"),
                )
    return _credential


def _reset_credential() -> None:
    """Solo para pruebas o si cambian las variables en caliente."""
    global _credential
    with _credential_lock:
        _credential = None


def _access_token() -> str:
    try:
        return _get_credential().get_token(GRAPH_SCOPE).token
    except Exception as exc:  # ClientAuthenticationError u otros: no se propaga el detalle de auth
        log.error("No se pudo obtener token de Graph (%s). Revisar GRAPH_TENANT_ID, GRAPH_CLIENT_ID y "
                  "GRAPH_CLIENT_SECRET (vigencia del secreto).", type(exc).__name__)
        raise MailAuthError(
            "No se pudo autenticar contra Microsoft Graph. Revisar GRAPH_TENANT_ID, GRAPH_CLIENT_ID y "
            "GRAPH_CLIENT_SECRET (vigencia del secreto)."
        ) from None


# ── Mensaje ──────────────────────────────────────────────────

def _recipients(addresses: list[str] | None) -> list[dict[str, Any]]:
    return [{"emailAddress": {"address": a.strip()}} for a in (addresses or []) if a and a.strip()]


def _graph_attachments(attachments: list[dict] | None) -> list[dict[str, Any]]:
    """attachments: [{"name": str, "content_type": str, "content": bytes}]"""
    if not attachments:
        return []
    total = sum(len(a["content"]) for a in attachments)
    if total > MAX_ATTACHMENTS_BYTES:
        raise MailAttachmentsTooLarge(
            f"Los adjuntos suman {total / 1024 / 1024:.2f} MB; el maximo por sendMail es "
            f"{MAX_ATTACHMENTS_BYTES / 1024 / 1024:.0f} MB."
        )
    return [
        {
            "@odata.type": "#microsoft.graph.fileAttachment",
            "name": a["name"],
            "contentType": a.get("content_type") or "application/octet-stream",
            "contentBytes": base64.b64encode(a["content"]).decode("ascii"),
        }
        for a in attachments
    ]


def build_payload(to: list[str], subject: str, html_body: str, cc: list[str] | None = None,
                  attachments: list[dict] | None = None) -> dict[str, Any]:
    to_recipients = _recipients(to)
    if not to_recipients:
        raise MailError("El correo no tiene destinatarios.")
    message: dict[str, Any] = {
        "subject": subject,
        "body": {"contentType": "HTML", "content": html_body},
        "toRecipients": to_recipients,
        "ccRecipients": _recipients(cc),
    }
    graph_attachments = _graph_attachments(attachments)
    if graph_attachments:
        message["attachments"] = graph_attachments
    return {"message": message, "saveToSentItems": True}


def _retry_delay(response: requests.Response, attempt: int) -> float:
    raw = response.headers.get("Retry-After")
    if raw:
        try:
            return min(max(float(raw), 0.0), MAX_RETRY_AFTER_SECONDS)
        except ValueError:
            pass
    return BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)]


def _graph_error_code(response: requests.Response) -> str | None:
    # Solo el codigo de error de Graph (p.ej. ErrorAccessDenied), nunca el cuerpo completo.
    try:
        return (response.json().get("error") or {}).get("code")
    except Exception:
        return None


# ── Envio ────────────────────────────────────────────────────

def send_mail(to: list[str], subject: str, html_body: str, cc: list[str] | None = None,
              attachments: list[dict] | None = None) -> MailResult:
    """Envia un correo desde MAIL_SENDER. Exito = 202. Lanza MailError (o subclase) si falla."""
    missing = missing_settings()
    if missing:
        raise MailNotConfigured(f"Correo deshabilitado: faltan {', '.join(missing)}.")

    payload = build_payload(to, subject, html_body, cc, attachments)
    sender = _setting_value("mail_sender")
    url = f"{GRAPH_BASE_URL}/users/{sender}/sendMail"
    client_request_id = str(uuid.uuid4())
    recipients_log = {"to": to, "cc": cc or []}

    attempt = 0
    while True:
        headers = {
            "Authorization": f"Bearer {_access_token()}",
            "Content-Type": "application/json",
            "client-request-id": client_request_id,
            "return-client-request-id": "true",
        }
        try:
            response = _post(url, json=payload, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            # Sin reintento: un timeout puede significar que Graph si lo envio (evita duplicados).
            log.error("sendMail sin respuesta (%s) client-request-id=%s %s asunto=%r",
                      type(exc).__name__, client_request_id, recipients_log, subject)
            raise MailError(f"No hubo respuesta de Microsoft Graph ({type(exc).__name__}).") from None

        request_id = response.headers.get("request-id")
        log.info("sendMail status=%s request-id=%s client-request-id=%s %s asunto=%r intento=%s",
                 response.status_code, request_id, response.headers.get("client-request-id", client_request_id),
                 recipients_log, subject, attempt + 1)

        if response.status_code == 202:
            return MailResult(202, request_id, client_request_id)

        if response.status_code in RETRY_STATUSES and attempt < MAX_RETRIES:
            delay = _retry_delay(response, attempt)
            attempt += 1
            log.warning("sendMail status=%s: reintento %s/%s en %.0f s.", response.status_code,
                        attempt, MAX_RETRIES, delay)
            _sleep(delay)
            continue

        code = _graph_error_code(response)
        status = response.status_code
        if status == 401:
            raise MailAuthError(
                f"Graph rechazo el token (401, {code}). Revisar GRAPH_TENANT_ID, GRAPH_CLIENT_ID y GRAPH_CLIENT_SECRET.",
                status_code=status, request_id=request_id)
        if status == 403:
            raise MailForbidden(
                f"Graph nego el envio (403, {code}). Falta consentimiento de administrador para Mail.Send "
                f"o el buzon {sender} no esta permitido para la aplicacion.",
                status_code=status, request_id=request_id)
        if status == 404:
            raise MailSenderNotFound(
                f"MAIL_SENDER={sender} no es un buzon valido (404, {code}).",
                status_code=status, request_id=request_id)
        raise MailError(f"Graph respondio {status} ({code}).", status_code=status, request_id=request_id)


def normalize_addresses(value: str | list[str] | None) -> list[str]:
    if not value:
        return []
    items = value.split(";") if isinstance(value, str) else value
    out: list[str] = []
    for item in items:
        for part in str(item).replace(",", ";").split(";"):
            addr = part.strip().lower()
            if addr and addr not in out:
                out.append(addr)
    return out


def disallowed_recipients(addresses: list[str], allowed_domains: list[str]) -> list[str]:
    """Direcciones que no pertenecen a los dominios permitidos (o mal formadas)."""
    domains = {d.strip().lower().lstrip("@") for d in allowed_domains if d.strip()}
    bad = []
    for addr in addresses:
        local, sep, domain = addr.strip().lower().rpartition("@")
        if not sep or not local or domain not in domains:
            bad.append(addr)
    return bad
