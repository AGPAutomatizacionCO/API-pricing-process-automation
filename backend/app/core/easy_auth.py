import base64
import json
import os
from typing import Any

from fastapi import HTTPException, Request, status

from app.core.config import get_settings
from app.core.msal_auth import validate_bearer_token


def _decode_easy_auth_principal(raw_value: str) -> dict[str, Any]:
    try:
        decoded_bytes = base64.b64decode(raw_value)
        decoded_text = decoded_bytes.decode("utf-8")
        return json.loads(decoded_text)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Easy Auth principal header.",
        )


def _get_claim(principal: dict[str, Any], claim_type: str) -> str | None:
    claims = principal.get("claims") or []

    for claim in claims:
        if claim.get("typ") == claim_type:
            value = claim.get("val")
            return str(value) if value else None

    return None


def running_in_app_service() -> bool:
    # App Service define WEBSITE_SITE_NAME en todos los contenedores del sitio.
    return bool(os.environ.get("WEBSITE_SITE_NAME"))


def get_authenticated_user(request: Request) -> dict[str, Any]:
    settings = get_settings()

    authorization = request.headers.get("authorization", "")
    if settings.msal_auth_enabled and authorization.lower().startswith("bearer "):
        # Con un Bearer presente, un token invalido es 401: no se cae a otros metodos.
        return validate_bearer_token(authorization[7:].strip())

    # Los headers x-ms-* solo son confiables si Easy Auth esta activo en el App Service Y la ruta no esta
    # en excludedPaths (Easy Auth los inyecta y descarta los que manda el cliente). nginx los reenvia tal cual:
    # no puede distinguir el header legitimo de uno falsificado. Por eso /api/* NO debe excluirse de Easy Auth.
    principal_raw = (
        request.headers.get("x-ms-client-principal") if settings.easy_auth_enabled else None
    )

    if settings.easy_auth_enabled and not principal_raw:
        # Defensa: con Easy Auth activo, una peticion sin identidad nunca se atiende (ni cae al usuario local).
        # Si pasa con sesion valida, la ruta esta excluida de Easy Auth (revisar excludedPaths).
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required (Easy Auth identity header missing).",
        )

    if principal_raw:
        principal = _decode_easy_auth_principal(principal_raw)

        claim_email = _get_claim(principal, "preferred_username") or _get_claim(principal, "email")
        email = claim_email or request.headers.get("x-ms-client-principal-name")

        name = (
            _get_claim(principal, "name")
            or request.headers.get("x-ms-client-principal-name")
            or email
        )

        user_id = request.headers.get("x-ms-client-principal-id")

        if not email:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authenticated user email not found.",
            )

        return {
            "user_id": user_id,
            "email": email.lower(),
            "username": email.lower(),
            "name": name,
            "auth_provider": "azure_easy_auth",
            # El acceso por dominio (VIEWER) solo se concede si el correo salio de los claims de Easy Auth.
            "email_from_claims": bool(claim_email),
            "claims": principal.get("claims") or [],
        }

    # Usuario local de desarrollo: solo con Easy Auth apagado, APP_ENV=local y fuera de App Service.
    # (APP_ENV vale 'local' por defecto: si faltara la variable en Azure, esto evita entrar sin login.)
    if settings.app_env == "local" and settings.local_auth_enabled and not running_in_app_service():
        return {
            "user_id": "local-dev-user",
            "email": settings.local_auth_email.lower(),
            "username": settings.local_auth_email.lower(),
            "name": settings.local_auth_name,
            "auth_provider": "local_dev",
            "claims": [],
        }

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required.",
    )