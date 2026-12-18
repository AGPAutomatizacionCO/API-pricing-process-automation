from fastapi import Request

from app.core.access_control import (
    require_roles,
    require_user_in_access_list,
)
from app.core.easy_auth import get_authenticated_user


def get_current_user(request: Request) -> dict:
    user = get_authenticated_user(request)
    access_user = require_user_in_access_list(
        user["email"], user.get("app_roles"), email_from_easy_auth_claims=bool(user.get("email_from_claims")))

    return {
        **user,
        "role": access_user["role"],
        "role_source": access_user.get("role_source"),
    }


def require_admin(user: dict) -> None:
    require_roles(user, ["ADMIN"])


def require_analyst(user: dict) -> None:
    require_roles(user, ["ADMIN", "ANALYST"])


def require_viewer(user: dict) -> None:
    require_roles(user, ["ADMIN", "ANALYST", "VIEWER"])


def require_lector(user: dict) -> None:
    """Lectura de cotizaciones: tambien COMERCIAL, que solo recibe las suyas (app/services/responsables.py)."""
    require_roles(user, ["ADMIN", "ANALYST", "VIEWER", "COMERCIAL"])