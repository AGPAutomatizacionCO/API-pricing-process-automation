"""Foto de perfil de Microsoft 365 del usuario con sesion, para el avatar del menu de usuario.

- Usa la misma App Registration y credencial que el correo (GRAPH_*, ClientSecretCredential explicito).
- Requiere el permiso de aplicacion ProfilePhoto.Read.All (o User.Read.All) con consentimiento de administrador.
  Mientras no exista, Graph responde 403: aqui eso es "sin foto" (la app muestra iniciales), se registra
  una sola advertencia por hora y no se vuelve a consultar Graph hasta que vence esa hora. Cuando IT otorga el
  permiso, la foto aparece sola en la siguiente consulta, sin desplegar nada.
- Solo se entrega la foto del propio usuario (la ruta no recibe correo). Nunca se registra el token.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from urllib.parse import quote

import requests

from app.services import mail_service

log = logging.getLogger("pricing.photo")

TIMEOUT_SECONDS = 10
MAX_BYTES = 1024 * 1024
TIPOS = {"image/jpeg", "image/png", "image/gif", "image/webp"}
TTL_FOTO = 24 * 3600          # foto encontrada
TTL_SIN_FOTO = 6 * 3600       # el usuario no tiene foto en Microsoft 365
TTL_SIN_PERMISO = 3600        # falta el permiso en Entra ID: se reintenta cada hora
TTL_ERROR = 300               # Graph no respondio: reintento corto
MAX_ENTRADAS = 1000

GRAPH_VARS = ("graph_tenant_id", "graph_client_id", "graph_client_secret")

# Reemplazables en pruebas.
_get = requests.get
_now = time.monotonic


@dataclass(frozen=True)
class Foto:
    contenido: bytes
    tipo: str


_cache: dict[str, tuple[float, Foto | None]] = {}
_sin_permiso_hasta = 0.0
_lock = threading.Lock()


def _reset() -> None:
    """Solo para pruebas."""
    global _sin_permiso_hasta
    with _lock:
        _cache.clear()
        _sin_permiso_hasta = 0.0


def _graph_configurado() -> bool:
    return all(mail_service._setting_value(attr) for attr in GRAPH_VARS)


def _guardar(email: str, foto: Foto | None, ttl: float) -> Foto | None:
    with _lock:
        if len(_cache) >= MAX_ENTRADAS:
            _cache.clear()
        _cache[email] = (_now() + ttl, foto)
    return foto


def _pedir(url: str, token: str) -> requests.Response:
    return _get(url, headers={"Authorization": "Bearer " + token}, timeout=TIMEOUT_SECONDS)


def foto_de(email: str | None) -> Foto | None:
    """La foto del usuario, o None si no hay (sin foto, sin permiso, sin configuracion o Graph caido)."""
    global _sin_permiso_hasta
    email = (email or "").strip().lower()
    if not email or "@" not in email or not _graph_configurado():
        return None
    ahora = _now()
    with _lock:
        if ahora < _sin_permiso_hasta:
            return None
        hit = _cache.get(email)
        if hit and ahora < hit[0]:
            return hit[1]

    try:
        token = mail_service._access_token()
    except mail_service.MailError:
        return _guardar(email, None, TTL_ERROR)

    base = f"{mail_service.GRAPH_BASE_URL}/users/{quote(email, safe='@')}"
    try:
        # 96x96 alcanza para el avatar; si no existe ese tamano, la foto original.
        r = _pedir(base + "/photos/96x96/$value", token)
        if r.status_code == 404:
            r = _pedir(base + "/photo/$value", token)
    except requests.RequestException as exc:
        log.warning("Foto de perfil: Graph no respondio (%s).", type(exc).__name__)
        return _guardar(email, None, TTL_ERROR)

    if r.status_code == 200:
        tipo = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        contenido = r.content or b""
        if tipo in TIPOS and 0 < len(contenido) <= MAX_BYTES:
            return _guardar(email, Foto(contenido, tipo), TTL_FOTO)
        return _guardar(email, None, TTL_SIN_FOTO)
    if r.status_code == 404:
        return _guardar(email, None, TTL_SIN_FOTO)
    if r.status_code in (401, 403):
        with _lock:
            _sin_permiso_hasta = ahora + TTL_SIN_PERMISO
        log.warning("Foto de perfil deshabilitada por una hora: Graph respondio %s. Falta el permiso de "
                    "aplicacion ProfilePhoto.Read.All (o User.Read.All) con consentimiento de administrador.",
                    r.status_code)
        return None
    log.warning("Foto de perfil: Graph respondio %s request-id=%s.", r.status_code, r.headers.get("request-id"))
    return _guardar(email, None, TTL_ERROR)
