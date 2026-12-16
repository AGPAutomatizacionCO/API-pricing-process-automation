import json
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class PiezaIn(BaseModel):
    part_no: str | None = Field(None, max_length=100)
    descripcion: str | None = Field(None, max_length=300)
    superficie: str | None = Field(None, max_length=50)
    ancho_mm: float | None = Field(None, ge=0)
    alto_mm: float | None = Field(None, ge=0)
    piezas: int = Field(1, ge=1)
    sets: int = Field(1, ge=1)
    formula_code: str | None = Field(None, max_length=50)
    color: str | None = Field(None, max_length=100)
    bb: str | None = Field(None, max_length=100)
    feat: str | None = Field(None, max_length=300)


class CotizacionIn(BaseModel):
    fecha: date
    unidad_comercial: str | None = Field(None, max_length=200)
    cliente: str | None = Field(None, max_length=200)
    pm: str | None = Field(None, max_length=200)
    programa: str | None = Field(None, max_length=200)
    precio_min_aprobado: float | None = Field(None, ge=0)
    precio_target: float | None = Field(None, ge=0)
    piezas: list[PiezaIn] = Field(default_factory=list, max_length=50)
    snapshot: dict[str, Any]


class CotizacionCreate(CotizacionIn):
    codigo: str = Field(..., pattern=r"^COT-[0-9A-Za-z_-]{1,35}$")


class EstadoIn(BaseModel):
    estado: Literal["abierta", "archivada"]


FORMULA_DETALLE_MAX = 256 * 1024   # una formula real ocupa ~2-3 KB


class FormulaIn(BaseModel):
    """Contenido editable de una formula. La variante (code, tono, tipo_prod, pvb_t) no cambia al editar."""
    nombre: str | None = Field(None, max_length=300)
    nivel: str | None = Field(None, max_length=10)
    geo: str | None = Field(None, max_length=50)
    area: float | None = Field(None, ge=0)
    espesor_mm: float | None = Field(None, ge=0)
    rech_pct: float | None = Field(None, ge=0, le=1)
    empq_m2: float | None = None
    pint_m2: float | None = None
    teco_m2: float | None = None
    costo_total: float | None = None
    # La entrada completa del cotizador tal como la guarda el Paso 2 (fuente fiel de los valores;
    # las columnas de arriba son copias para buscar y reportar).
    detalle: dict[str, Any]

    @field_validator("detalle")
    @classmethod
    def _detalle_tamano(cls, v: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(v, ensure_ascii=False)) > FORMULA_DETALLE_MAX:
            raise ValueError("El detalle de la formula es demasiado grande.")
        return v


class FormulaCreate(FormulaIn):
    code: str = Field(..., min_length=1, max_length=50)
    tono: str = Field("", max_length=50)
    tipo_prod: str = Field("", max_length=100)
    pvb_t: bool = False

    @field_validator("code", "tono", "tipo_prod")
    @classmethod
    def _strip(cls, v: str) -> str:
        return (v or "").strip()

    @field_validator("code")
    @classmethod
    def _code_no_vacio(cls, v: str) -> str:
        if not v:
            raise ValueError("El codigo es obligatorio.")
        return v


class SolicitudAprobacionIn(BaseModel):
    costo_total: float | None = Field(None, ge=0)
    precio_min: float | None = Field(None, ge=0)
    precio_target: float | None = Field(None, ge=0)
    margen_pct: float | None = None
    escenario: Literal["minimo", "target"] | None = None
    huella: str | None = Field(None, max_length=128)
    snapshot: dict[str, Any]
    # Correo editado en la ventana "Enviar a aprobación". Omitidos = comportamiento anterior (todos los
    # aprobadores, copia al solicitante, asunto por defecto). "para" solo admite usuarios con "Puede aprobar".
    para: list[str] | None = Field(None, max_length=10)
    cc: list[str] | None = Field(None, max_length=20)
    asunto: str | None = Field(None, max_length=400)
    nota: str | None = Field(None, max_length=2000)


class AutoaprobacionIn(BaseModel):
    """Autoaprobacion de un ADMIN desde la pestana Analisis: misma foto de precios que una solicitud, sin correo,
    con comentario obligatorio (queda en la auditoria)."""
    costo_total: float | None = Field(None, ge=0)
    precio_min: float = Field(..., gt=0)
    precio_target: float = Field(..., gt=0)
    margen_pct: float | None = None
    escenario: Literal["minimo", "target"] | None = None
    huella: str | None = Field(None, max_length=128)
    snapshot: dict[str, Any]
    comentario: str = Field(..., max_length=2000)

    @model_validator(mode="after")
    def _comentario_obligatorio(self):
        if not self.comentario.strip():
            raise ValueError("La autoaprobacion requiere un comentario con el motivo.")
        return self


class DecisionIn(BaseModel):
    decision: Literal["aprobar", "rechazar"]
    comentario: str | None = Field(None, max_length=2000)
    # Token de un solo uso del enlace del correo (fragmento #t=). Sin el, no hay decision.
    token: str = Field(..., min_length=20, max_length=200, pattern=r"^[A-Za-z0-9_-]+$")

    @model_validator(mode="after")
    def _rechazo_con_comentario(self):
        if self.decision == "rechazar" and not (self.comentario or "").strip():
            raise ValueError("El rechazo requiere un comentario.")
        return self


class DecisionAppIn(BaseModel):
    """Decision desde Pricing Studio con la sesion corporativa (sin token del correo)."""
    decision: Literal["aprobar", "rechazar"]
    comentario: str | None = Field(None, max_length=2000)

    @model_validator(mode="after")
    def _rechazo_con_comentario(self):
        if self.decision == "rechazar" and not (self.comentario or "").strip():
            raise ValueError("El rechazo requiere un comentario.")
        return self


class TestMailIn(BaseModel):
    to: str = Field(..., min_length=3, max_length=256)
