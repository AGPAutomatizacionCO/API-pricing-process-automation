from typing import Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field, field_validator

from app.api.dependencies import get_current_user, require_admin, require_lector
from app.core.access_control import break_glass_admins, invalidate_role_cache
from app.core.audit_logger import build_request_audit_data, write_audit_event
from app.services import profile_photo
from app.services import user_repository as users
from app.services.pricing_repository import Conflict, NotFound

router = APIRouter(prefix="/api", tags=["usuarios"])

EMAIL_PATH = Path(..., min_length=3, max_length=256)
Rol = Literal["ADMIN", "ANALYST", "VIEWER", "COMERCIAL"]


def _admin(request: Request) -> dict:
    user = get_current_user(request)
    require_admin(user)
    return user


def _lector(request: Request) -> dict:
    """Cualquier usuario con rol (tambien COMERCIAL): /api/me y la foto."""
    user = get_current_user(request)
    require_lector(user)
    return user


def _run(fn: Callable, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except NotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except users.Forbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc))


def _email_or_422(email: str) -> str:
    e = users.normalize_email(email)
    if not users.valid_email(e):
        raise HTTPException(status_code=422, detail="Correo con formato invalido.")
    return e


class UsuarioCreate(BaseModel):
    email: str = Field(..., min_length=3, max_length=256)
    rol: Rol
    puede_aprobar: bool = False
    # Solo COMERCIAL: como aparece en "Jefe de Proyecto" de sus cotizaciones (al menos uno).
    nombres: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = users.normalize_email(v)
        if not users.valid_email(v):
            raise ValueError("Correo con formato invalido.")
        return v


class NombreIn(BaseModel):
    nombre: str = Field(..., min_length=1, max_length=200)


class UsuarioUpdate(BaseModel):
    rol: Rol | None = None
    activo: bool | None = None
    puede_aprobar: bool | None = None


def _audit(request: Request, actor: dict, action: str, detail: dict) -> None:
    try:
        write_audit_event(category="audit", event_type=action, result="SUCCESS", user=actor,
                          request_data={**build_request_audit_data(request), "detail": detail})
    except Exception:
        pass  # el registro de verdad es App_Finanzas_Pricing_Usuario_Log


# ── Quien soy (para que el frontend decida que mostrar) ──────

@router.get("/me")
def me(user: dict = Depends(_lector)):
    return {"status": "ok", "data": {
        "email": user.get("email"), "name": user.get("name"), "rol": user.get("role"),
        "fuente_rol": user.get("role_source"),
        "puede_aprobar": _safe_is_approver(user.get("email")),
    }}


@router.get("/me/foto")
def mi_foto(user: dict = Depends(_lector)):
    """Foto de perfil de Microsoft 365 del propio usuario. 204 si no hay (la app muestra iniciales)."""
    foto = profile_photo.foto_de(user.get("email"))
    if foto is None:
        return Response(status_code=204)
    # La cache esta en el servidor (profile_photo); el middleware de seguridad pone no-store a todo /api.
    return Response(content=foto.contenido, media_type=foto.tipo, headers={"X-Content-Type-Options": "nosniff"})


def _safe_is_approver(email: str | None) -> bool:
    try:
        return users.is_active_approver(email)
    except Exception:
        return False


# ── Usuarios y roles (solo ADMIN) ────────────────────────────

@router.get("/admin/usuarios")
def listar(q: str | None = Query(None, max_length=100), user: dict = Depends(_admin)):
    data = _run(users.list_users, q)
    bg = sorted(break_glass_admins())
    for u in data:
        u["break_glass"] = u["email"] in bg
    return {"status": "ok", "count": len(data), "data": data, "break_glass": bg}


@router.post("/admin/usuarios", status_code=201)
def agregar(body: UsuarioCreate, request: Request, user: dict = Depends(_admin)):
    data = _run(users.create_user, body.email, body.rol, body.puede_aprobar, actor=user["email"],
                nombres=body.nombres)
    invalidate_role_cache(body.email)
    _audit(request, user, "USUARIO_ALTA", {"email": body.email, "rol": body.rol, "nombres": len(body.nombres)})
    return {"status": "ok", "data": data}


@router.patch("/admin/usuarios/{email}")
def modificar(body: UsuarioUpdate, request: Request, email: str = EMAIL_PATH, user: dict = Depends(_admin)):
    e = _email_or_422(email)
    if body.rol is None and body.activo is None and body.puede_aprobar is None:
        raise HTTPException(status_code=422, detail="Nada que cambiar.")
    data = _run(users.update_user, e, actor=user["email"], rol=body.rol, activo=body.activo,
                puede_aprobar=body.puede_aprobar)
    invalidate_role_cache(e)
    _audit(request, user, "USUARIO_CAMBIO", {"email": e, **body.model_dump(exclude_none=True)})
    return {"status": "ok", "data": data}


@router.get("/admin/usuarios/{email}/historial")
def historial(email: str = EMAIL_PATH, user: dict = Depends(_admin)):
    data = _run(users.get_log, _email_or_422(email))
    return {"status": "ok", "count": len(data), "data": data}


# ── Nombres en cotizaciones (rol COMERCIAL, solo ADMIN) ──────

@router.post("/admin/usuarios/{email}/nombres", status_code=201)
def agregar_nombre(body: NombreIn, request: Request, email: str = EMAIL_PATH, user: dict = Depends(_admin)):
    e = _email_or_422(email)
    data = _run(users.add_nombre, e, body.nombre, actor=user["email"])
    _audit(request, user, "USUARIO_NOMBRE_ALTA", {"email": e, "nombre": body.nombre})
    return {"status": "ok", "data": data}


@router.delete("/admin/usuarios/{email}/nombres")
def quitar_nombre(request: Request, email: str = EMAIL_PATH, nombre: str = Query(..., min_length=1, max_length=200),
                  user: dict = Depends(_admin)):
    e = _email_or_422(email)
    data = _run(users.remove_nombre, e, nombre, actor=user["email"])
    _audit(request, user, "USUARIO_NOMBRE_BAJA", {"email": e, "nombre": nombre})
    return {"status": "ok", "data": data}


@router.get("/admin/nombres-sin-correo")
def nombres_sin_correo(user: dict = Depends(_admin)):
    """Jefes de Proyecto de cotizaciones que no estan vinculados a ningun comercial."""
    data = _run(users.nombres_sin_correo)
    return {"status": "ok", "count": len(data), "data": data}
