"""Rol COMERCIAL: cada comercial ve solo las cotizaciones de las que es responsable (IT, 2026-12-18).

El responsable de una cotizacion es su "Jefe de Proyecto" (columna Pm, texto libre que viene del Excel del Brief).
En Usuarios y roles cada comercial tiene uno o varios "nombres en cotizaciones"
(dbo.App_Finanzas_Pricing_UsuarioNombre, script 007_rol_comercial.sql). Una cotizacion es de un comercial si
clave_nombre(Pm) coincide con la clave de alguno de sus nombres.

El filtro y el recorte se hacen aqui, en la API: la app solo oculta pantallas. Un comercial:
- recibe la lista de sus cotizaciones (sin costos: la lista nunca trae el snapshot);
- al pedir una cotizacion ajena recibe 404, como si no existiera;
- de una cotizacion suya recibe la cabecera y del snapshot solo savedAt y, si su ultima solicitud esta
  aprobada con los mismos precios, documento_precio (lo que lleva el PDF de Precio);
- del historial de aprobaciones recibe estados, fechas, personas, comentarios y precios aprobados (sin costo,
  margen ni snapshot).
"""
from __future__ import annotations

import unicodedata
from typing import Any, Iterable

COMERCIAL = "COMERCIAL"
MAX_NOMBRE = 200

# Del snapshot de una cotizacion, lo unico que recibe un comercial.
_SNAPSHOT_COMERCIAL = ("savedAt",)
DOCUMENTO_KEY = "documento_precio"
# Del historial de aprobaciones, lo unico que recibe un comercial.
_APROBACION_COMERCIAL = ("id_publico", "estado", "solicitante", "solicitado_en", "aprobador_asignado",
                         "decidido_por", "decidido_en", "comentario", "precio_min", "precio_target")


def clave_nombre(nombre: Any) -> str:
    """Sin tildes, en minusculas y con los espacios unificados. Igual que claveNombre() en la app."""
    if not isinstance(nombre, str):
        return ""
    sin_tildes = "".join(c for c in unicodedata.normalize("NFD", nombre) if unicodedata.category(c) != "Mn")
    return " ".join(sin_tildes.lower().split())[:MAX_NOMBRE]


def limpiar_nombre(nombre: Any) -> str:
    """Nombre tal como se muestra: espacios unificados, sin cambiar mayusculas ni tildes."""
    return " ".join(nombre.split())[:MAX_NOMBRE] if isinstance(nombre, str) else ""


def es_comercial(user: dict | None) -> bool:
    return bool(user) and user.get("role") == COMERCIAL


def es_suya(pm: Any, claves: Iterable[str]) -> bool:
    c = clave_nombre(pm)
    return bool(c) and c in set(claves)


def filtrar(cotizaciones: list[dict], claves: Iterable[str]) -> list[dict]:
    ks = set(claves)
    return [c for c in cotizaciones if es_suya(c.get("pm"), ks)]


def documento_vigente(snapshot: dict, aprobacion: dict | None) -> dict | None:
    """El documento del PDF solo si la ultima solicitud esta aprobada y con los mismos precios que el documento."""
    doc = snapshot.get(DOCUMENTO_KEY) if isinstance(snapshot, dict) else None
    if not isinstance(doc, dict) or not aprobacion or aprobacion.get("estado") != "aprobada":
        return None
    huella = aprobacion.get("huella_precios")
    if not huella or doc.get("huella") != huella:
        return None
    return doc


def para_comercial(cotizacion: dict) -> dict:
    """Cotizacion tal como la recibe un comercial: cabecera, piezas del Brief y el documento del PDF si aplica."""
    out = {k: v for k, v in cotizacion.items() if k != "snapshot"}
    snap = cotizacion.get("snapshot") or {}
    reducido = {k: snap[k] for k in _SNAPSHOT_COMERCIAL if k in snap}
    doc = documento_vigente(snap, cotizacion.get("aprobacion"))
    if doc is not None:
        reducido[DOCUMENTO_KEY] = doc
    out["snapshot"] = reducido
    return out


def aprobacion_para_comercial(aprobacion: dict) -> dict:
    return {k: aprobacion.get(k) for k in _APROBACION_COMERCIAL if k in aprobacion}
