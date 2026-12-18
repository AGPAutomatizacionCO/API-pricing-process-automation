"""Resolucion del rol de un usuario de Pricing.

Orden (Easy Auth):
  1. ADMIN_USERS del entorno = admins de arranque (break-glass): siempre ADMIN, aunque la tabla falle o no los tenga.
  2. Tabla dbo.App_Finanzas_Pricing_Usuario, si Activo = 1. Si esta en la tabla pero inactivo: 403.
  3. Si no esta en la tabla: 403. Si la tabla no responde (y no es break-glass): 503.
Desde el rol COMERCIAL (IT, 2026-12-18) el dominio ya no da acceso: antes, quien no estaba registrado entraba como
VIEWER por DEFAULT_VIEWER_DOMAINS y veia todas las cotizaciones (tambien un comercial sin registrar).
ANALYST_USERS, VIEWER_USERS y DEFAULT_VIEWER_DOMAINS quedan obsoletos: se ignoran (warning al arrancar si estan
definidos).
Con token MSAL los roles siguen viniendo de los app roles de Entra.
"""
from __future__ import annotations

import logging
import threading
import time

from fastapi import HTTPException, status

from app.core.config import get_settings

log = logging.getLogger("pricing.access")

VALID_ROLES = {"ADMIN", "ANALYST", "VIEWER", "COMERCIAL"}
# COMERCIAL ve menos que VIEWER (solo sus cotizaciones): queda por debajo.
ROLE_PRIORITY = {"COMERCIAL": 0, "VIEWER": 1, "ANALYST": 2, "ADMIN": 3}
MAX_CACHE_SECONDS = 60

_MISSING = object()
_cache: dict[str, tuple[float, dict | None]] = {}
_cache_lock = threading.Lock()


def _parse_csv(raw_value: str) -> list[str]:
    if not raw_value:
        return []
    return [item.strip().lower() for item in raw_value.replace(";", ",").split(",") if item.strip()]


def break_glass_admins() -> set[str]:
    return set(_parse_csv(get_settings().admin_users))


def warn_obsolete_settings() -> None:
    s = get_settings()
    for name, value in (("ANALYST_USERS", s.analyst_users), ("VIEWER_USERS", s.viewer_users),
                        ("DEFAULT_VIEWER_DOMAINS", s.default_viewer_domains)):
        if value.strip():
            log.warning("%s esta obsoleta y se ignora: los roles se administran en 'Usuarios y roles' "
                        "(dbo.App_Finanzas_Pricing_Usuario).", name)


# ── Cache del rol (maximo 60 s; se invalida al modificar) ──

def _cache_ttl() -> float:
    return float(min(max(get_settings().role_cache_seconds, 0), MAX_CACHE_SECONDS))


def invalidate_role_cache(email: str | None = None) -> None:
    with _cache_lock:
        if email is None:
            _cache.clear()
        else:
            _cache.pop(email.strip().lower(), None)


def _lookup_user(email: str) -> dict | None:
    """Fila de la tabla (o None si no existe), con cache. Los errores de base no se cachean."""
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(email, _MISSING)
        if hit is not _MISSING and hit[0] > now:
            return hit[1]
    from app.services import user_repository  # import diferido: evita ciclo y permite simularlo en pruebas

    row = user_repository.get_user(email)
    ttl = _cache_ttl()
    if ttl > 0:
        with _cache_lock:
            _cache[email] = (now + ttl, row)
    return row


def resolve_role(email: str, *, email_from_easy_auth_claims: bool = False) -> tuple[str, str]:
    """Devuelve (rol, fuente). fuente: break_glass | tabla. Lanza 403/503.
    email_from_easy_auth_claims se conserva por compatibilidad: ya no cambia el resultado (el dominio no da acceso)."""
    e = (email or "").strip().lower()
    if not e:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")

    if e in break_glass_admins():
        return "ADMIN", "break_glass"

    try:
        row = _lookup_user(e)
    except Exception as exc:
        log.error("No se pudo leer el rol de %s en la tabla de usuarios (%s).", e, type(exc).__name__)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="No se pudo verificar el rol del usuario. Intenta de nuevo.")

    if row is not None:
        if row.get("activo") and row.get("rol") in VALID_ROLES:
            return row["rol"], "tabla"
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User not authorized (inactive).")

    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User not authorized.")


def role_from_app_roles(app_roles: list[str] | None) -> str | None:
    """Rol interno de mayor prioridad a partir de los app roles del token de Entra."""
    settings = get_settings()
    mapping = {
        settings.msal_role_admin: "ADMIN",
        settings.msal_role_analyst: "ANALYST",
        settings.msal_role_viewer: "VIEWER",
    }
    roles = [mapping[r] for r in (app_roles or []) if r in mapping]
    return max(roles, key=ROLE_PRIORITY.get) if roles else None


def require_user_in_access_list(email: str, app_roles: list[str] | None = None,
                                email_from_easy_auth_claims: bool = False) -> dict:
    settings = get_settings()
    normalized_email = email.lower().strip()

    # Token MSAL: los roles vienen de Entra (grupos -> app roles), no de la tabla.
    if app_roles is not None:
        role = role_from_app_roles(app_roles)
        if not role:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User not authorized.")
        return {"email": normalized_email, "username": normalized_email, "role": role, "role_source": "entra"}

    if not settings.access_policy_enabled:
        return {"email": normalized_email, "username": normalized_email, "role": "ADMIN",
                "role_source": "policy_disabled"}

    role, source = resolve_role(normalized_email, email_from_easy_auth_claims=email_from_easy_auth_claims)
    return {"email": normalized_email, "username": normalized_email, "role": role, "role_source": source}


def require_roles(user: dict, allowed_roles: list[str]) -> None:
    if user.get("role") not in allowed_roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions.")


def is_admin(user: dict) -> bool:
    return user.get("role") == "ADMIN"


def is_analyst(user: dict) -> bool:
    return user.get("role") in {"ADMIN", "ANALYST"}


def is_viewer(user: dict) -> bool:
    return user.get("role") in {"ADMIN", "ANALYST", "VIEWER"}


def is_lector(user: dict) -> bool:
    """Puede leer cotizaciones: los de is_viewer y COMERCIAL (este, solo las suyas: ver responsables.py)."""
    return user.get("role") in VALID_ROLES
