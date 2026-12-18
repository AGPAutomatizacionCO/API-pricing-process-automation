from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Path, Request

from app.api.dependencies import get_current_user, require_admin, require_analyst, require_lector, require_viewer
from app.core.config import get_settings
from app.api.schemas import AutoaprobacionIn, DecisionAppIn, DecisionIn, SolicitudAprobacionIn, TestMailIn
from app.services import approval_repository as repo
from app.services import email_templates, mail_service, responsables, user_repository
from app.services import pricing_repository
from app.services.pricing_repository import Conflict, NotFound

router = APIRouter(prefix="/api", tags=["aprobacion"])

ID_PUBLICO = Path(..., pattern=r"^[0-9a-fA-F-]{36}$")


def _viewer(request: Request) -> dict:
    user = get_current_user(request)
    require_viewer(user)
    return user


def _lector(request: Request) -> dict:
    user = get_current_user(request)
    require_lector(user)
    return user


def _analyst(request: Request) -> dict:
    user = get_current_user(request)
    require_analyst(user)
    return user


def _admin(request: Request) -> dict:
    user = get_current_user(request)
    require_admin(user)
    return user


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _run(fn: Callable, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except NotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except repo.Forbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except repo.Gone as exc:
        raise HTTPException(status_code=410, detail=str(exc))


# ── Aprobacion ───────────────────────────────────────────────

@router.get("/pricing/aprobadores")
def aprobadores(user: dict = Depends(_analyst)):
    """Usuarios que pueden ir en 'Para' del correo de aprobacion (Activo y 'Puede aprobar')."""
    data = user_repository.list_approvers()
    return {"status": "ok", "count": len(data), "data": [{"email": e} for e in data],
            "remitente": get_settings().mail_sender or None}


@router.post("/pricing/cotizaciones/{codigo}/aprobacion", status_code=201)
def solicitar(codigo: str, body: SolicitudAprobacionIn, request: Request, user: dict = Depends(_analyst)):
    data = _run(repo.solicitar_aprobacion, codigo, body.model_dump(mode="json"), user=user, ip=_ip(request))
    return {"status": "ok", "data": data}


@router.post("/pricing/cotizaciones/{codigo}/autoaprobacion", status_code=201)
def autoaprobar(codigo: str, body: AutoaprobacionIn, request: Request, user: dict = Depends(_admin)):
    """Solo ADMIN: aprueba su propia cotizacion abierta sin otro aprobador ni correo (comentario obligatorio)."""
    data = _run(repo.autoaprobar_admin, codigo, body.model_dump(mode="json"), user=user, ip=_ip(request))
    return {"status": "ok", "data": data}


@router.get("/pricing/cotizaciones/{codigo}/aprobaciones")
def historial(codigo: str, user: dict = Depends(_lector)):
    if responsables.es_comercial(user):
        # Solo de sus cotizaciones (ajena: 404) y sin costo, margen ni snapshot.
        pm = _run(pricing_repository.pm_de, codigo)
        if not responsables.es_suya(pm, user_repository.claves_de(user["email"])):
            raise HTTPException(status_code=404, detail="Cotizacion no encontrada.")
        data = [responsables.aprobacion_para_comercial(a) for a in _run(repo.list_aprobaciones_cotizacion, codigo)]
        return {"status": "ok", "count": len(data), "data": data}
    data = _run(repo.list_aprobaciones_cotizacion, codigo)
    return {"status": "ok", "count": len(data), "data": data}


@router.get("/pricing/aprobaciones/pendientes")
def pendientes(user: dict = Depends(_viewer)):
    """Solicitudes que el usuario puede decidir: las asignadas a el (aprobador activo) y, si es ADMIN, todas
    las ajenas. Nunca las propias."""
    data = _run(repo.list_pendientes_para, user)
    return {"status": "ok", "count": len(data), "data": data}


def _con_permiso(data: dict, user: dict) -> dict:
    como = None
    if data.get("estado") == "pendiente":
        como = repo.permiso_decidir(user, data,
                                    aprobador_activo=user_repository.is_active_approver(user.get("email")))
    data["puede_decidir"] = como is not None
    data["decide_como"] = como
    data["comentario_obligatorio"] = como == "admin"
    data["es_solicitante"] = repo.es_solicitante(user.get("email"), data.get("solicitante"))
    return data


@router.get("/pricing/aprobaciones/{id_publico}")
def ver(id_publico: str = ID_PUBLICO, user: dict = Depends(_viewer)):
    data = _run(repo.get_aprobacion, id_publico)
    return {"status": "ok", "data": _con_permiso(data, user)}


@router.post("/pricing/aprobaciones/{id_publico}/decision-app")
def decidir_en_app(body: DecisionAppIn, request: Request, id_publico: str = ID_PUBLICO,
                   user: dict = Depends(_viewer)):
    # Solo POST cambia estado. Decide el aprobador asignado (activo en Usuarios y roles) o un ADMIN, este con
    # comentario obligatorio. Nadie decide su propia solicitud. Todo queda en la auditoria con "via".
    data = _run(repo.decidir_en_app, id_publico, body.decision, body.comentario, user=user, ip=_ip(request))
    return {"status": "ok", "data": _con_permiso(data, user)}


@router.post("/pricing/aprobaciones/{id_publico}/decision")
def decidir(body: DecisionIn, request: Request, id_publico: str = ID_PUBLICO, user: dict = Depends(_viewer)):
    # Enlace con token de correos anteriores (compatibilidad). Exige: usuario autenticado = aprobador asignado
    # + token del correo vigente y sin usar. Los correos nuevos llevan a la app y usan /decision-app.
    data = _run(repo.decidir_aprobacion, id_publico, body.decision, body.comentario, body.token,
                user=user, ip=_ip(request))
    return {"status": "ok", "data": data}


@router.post("/pricing/aprobaciones/{id_publico}/reenviar")
def reenviar(request: Request, id_publico: str = ID_PUBLICO, user: dict = Depends(_viewer)):
    data = _run(repo.reenviar_solicitud, id_publico, user=user, ip=_ip(request))
    return {"status": "ok", "data": data}


@router.post("/pricing/aprobaciones/{id_publico}/cancelar")
def cancelar(request: Request, id_publico: str = ID_PUBLICO, user: dict = Depends(_analyst)):
    data = _run(repo.cancelar_aprobacion, id_publico, user=user, ip=_ip(request))
    return {"status": "ok", "data": data}


# ── Correo: diagnostico y prueba (solo ADMIN) ────────────────
# Bajo /api para que pase por el proxy de nginx. Mantener protegido o quitar antes de produccion.

@router.get("/internal/mail-status")
def mail_status(user: dict = Depends(_admin)):
    settings = get_settings()
    return {
        "status": "ok",
        "configurado": mail_service.is_configured(),
        "faltan": mail_service.missing_settings(),
        "remitente": settings.mail_sender or None,
        "proceso_activo": settings.mail_worker_enabled,
    }


@router.post("/internal/test-mail")
def test_mail(body: TestMailIn, user: dict = Depends(_admin)):
    to = mail_service.normalize_addresses(body.to)
    try:
        domains = repo.allowed_domains(repo.get_config())
    except Exception:
        domains = repo.DEFAULT_ALLOWED_DOMAINS
    bad = mail_service.disallowed_recipients(to, domains)
    if not to or bad:
        raise HTTPException(status_code=422, detail=f"Destinatario no permitido. Dominios: {', '.join(domains)}.")
    try:
        result = mail_service.send_mail(
            to, "Prueba de correo - Pricing Studio",
            email_templates.render_prueba(get_settings().mail_sender),
        )
    except mail_service.MailNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except mail_service.MailError as exc:
        raise HTTPException(status_code=502, detail={
            "mensaje": str(exc), "graph_status": exc.status_code, "request_id": exc.request_id,
        })
    return {"status": "ok", "graph_status": result.status_code, "request_id": result.request_id,
            "client_request_id": result.client_request_id}
