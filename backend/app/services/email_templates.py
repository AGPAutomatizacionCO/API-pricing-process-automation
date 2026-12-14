"""Plantillas HTML de los correos de Pricing. Todo dato dinamico pasa por _e() (html.escape)."""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

# Explicito IANA: el contenedor corre en UTC. Requiere el paquete tzdata (requirements.txt).
COLOMBIA_TZ = ZoneInfo("America/Bogota")

ESTADOS = {
    "abierta": "Abierta",
    "en_aprobacion": "En aprobacion",
    "aprobada": "Aprobada",
    "archivada": "Archivada",
}

_STYLE_TABLE = "border-collapse:collapse;font-family:Segoe UI,Arial,sans-serif;font-size:13px"
_STYLE_TH = "text-align:left;padding:6px 10px;background:#f2f4f5;border:1px solid #dde1e3"
_STYLE_TD = "padding:6px 10px;border:1px solid #dde1e3"


def _e(value: Any) -> str:
    if value is None or value == "":
        return "&mdash;"
    return escape(str(value), quote=True)


def _money(value: Any) -> str:
    if value is None:
        return "&mdash;"
    return _e(f"{float(value):,.2f}")


def _pct(value: Any) -> str:
    if value is None:
        return "&mdash;"
    return _e(f"{float(value):.2f} %")


def _fecha_local(iso: str | None) -> str:
    if not iso:
        return "&mdash;"
    dt = datetime.fromisoformat(iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return _e(dt.astimezone(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M"))


def aprobacion_url(base_url: str, id_publico: str, accion: str | None = None, token: str | None = None) -> str:
    """Abrir el enlace (GET) solo carga aprobacion.html: nunca cambia estado.
    El token va en el fragmento (#t=) para que no llegue a servidores, proxies ni logs."""
    url = f"{(base_url or '').rstrip('/')}/aprobacion.html?id={quote(str(id_publico), safe='')}"
    if accion:
        url += f"&accion={quote(accion, safe='')}"
    if token:
        url += f"#t={quote(token, safe='')}"
    return url


def _shell(titulo: str, cuerpo: str) -> str:
    return (
        "<div style=\"font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#1f2a30\">"
        f"<h2 style=\"font-size:18px;margin:0 0 12px\">{_e(titulo)}</h2>{cuerpo}"
        "<p style=\"color:#6b7780;font-size:12px;margin-top:24px\">Correo automatico de Pricing Studio "
        "(uso interno AGP). No reenviar fuera de la compania.</p></div>"
    )


def _kv_table(rows: list[tuple[str, str]]) -> str:
    body = "".join(
        f"<tr><th style=\"{_STYLE_TH}\">{_e(k)}</th><td style=\"{_STYLE_TD}\">{v}</td></tr>" for k, v in rows
    )
    return f"<table style=\"{_STYLE_TABLE}\">{body}</table>"


def _button(url: str, label: str, color: str) -> str:
    return (
        f"<a href=\"{_e(url)}\" style=\"display:inline-block;padding:10px 18px;margin-right:8px;"
        f"background:{color};color:#ffffff;text-decoration:none;border-radius:4px;font-weight:600\">{_e(label)}</a>"
    )


def _resumen_cotizacion(a: dict) -> list[tuple[str, str]]:
    c = a["cotizacion"]
    return [
        ("Cotizacion", _e(c.get("codigo"))),
        ("Fecha", _e(c.get("fecha"))),
        ("Unidad comercial", _e(c.get("unidad_comercial"))),
        ("Cliente", _e(c.get("cliente"))),
        ("Programa", _e(c.get("programa"))),
        ("PM", _e(c.get("pm"))),
        ("Piezas (lineas / unidades)", f"{_e(c.get('num_piezas'))} / {_e(c.get('total_unidades'))}"),
        ("Costo total", _money(a.get("costo_total"))),
        ("Precio minimo", _money(a.get("precio_min"))),
        ("Precio target", _money(a.get("precio_target"))),
        ("Margen", _pct(a.get("margen_pct"))),
        ("Escenario elegido", _e(a.get("escenario"))),
        ("Solicitado por", _e(a.get("solicitante"))),
        ("Solicitado el", _fecha_local(a.get("solicitado_en"))),
    ]


def _nota_html(nota: Any) -> str:
    """Nota escrita por quien solicita (texto libre, escapado; respeta saltos de linea)."""
    if not isinstance(nota, str) or not nota.strip():
        return ""
    texto = "<br>".join(escape(line, quote=True) for line in nota.strip().splitlines())
    return (
        "<div style=\"margin:0 0 12px;padding:10px 12px;background:#fff6e5;border-radius:4px\">"
        f"<strong>Nota de quien solicita:</strong><br>{texto}</div>"
    )


def render_solicitud(a: dict, base_url: str, token: str, horas: int) -> str:
    cuerpo = (
        "<p>Hay una cotizacion pendiente de tu aprobacion:</p>"
        + _nota_html(a.get("nota"))
        + _kv_table(_resumen_cotizacion(a))
        + "<p style=\"margin:20px 0\">"
        + _button(aprobacion_url(base_url, a["id_publico"], "aprobar", token), "Aprobar", "#1b7f5c")
        + _button(aprobacion_url(base_url, a["id_publico"], "rechazar", token), "Rechazar", "#b3261e")
        + "</p><p style=\"font-size:12px;color:#6b7780\">Los botones abren Pricing Studio con tu sesion "
        "corporativa; la decision solo se registra cuando la confirmas alli (el rechazo pide un comentario). "
        f"El enlace es personal, sirve una sola vez y vence en {_e(horas)} horas.</p>"
    )
    return _shell("Aprobacion de cotizacion requerida", cuerpo)


def render_resultado(a: dict, base_url: str) -> str:
    aprobada = a.get("estado") == "aprobada"
    estado = "APROBADA" if aprobada else "RECHAZADA"
    color = "#1b7f5c" if aprobada else "#b3261e"
    rows = [
        ("Cotizacion", _e(a["cotizacion"].get("codigo"))),
        ("Cliente", _e(a["cotizacion"].get("cliente"))),
        ("Decision", f"<strong style=\"color:{color}\">{estado}</strong>"),
        ("Decidido por", _e(a.get("decidido_por"))),
        ("Fecha", _fecha_local(a.get("decidido_en"))),
        ("Comentario", _e(a.get("comentario")).replace("\n", "<br>")),
        ("Precio minimo", _money(a.get("precio_min"))),
        ("Precio target", _money(a.get("precio_target"))),
    ]
    siguiente = (
        "<p>Ya puedes descargar los precios para el cliente desde Pricing Studio.</p>" if aprobada else
        "<p>La cotizacion volvio a estado <strong>Abierta</strong>. Ajustala y enviala de nuevo a aprobacion.</p>"
    )
    cuerpo = _kv_table(rows) + siguiente + _button(aprobacion_url(base_url, a["id_publico"]), "Ver en Pricing Studio", "#0f6b74")
    return _shell(f"Cotizacion {estado.lower()}", cuerpo)


def _list_table(headers: list[str], rows: list[list[str]], vacio: str) -> str:
    if not rows:
        return f"<p style=\"color:#6b7780\">{_e(vacio)}</p>"
    head = "".join(f"<th style=\"{_STYLE_TH}\">{_e(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td style=\"{_STYLE_TD}\">{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table style=\"{_STYLE_TABLE}\"><tr>{head}</tr>{body}</table>"


def _dias(iso: str | None, now: datetime) -> str:
    if not iso:
        return "&mdash;"
    dt = datetime.fromisoformat(iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return _e(max((now - dt).days, 0))


def render_resumen(data: dict, fecha: str, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    conteo = data.get("conteo", {})
    conteo_rows = [[_e(ESTADOS.get(k, k)), _e(conteo.get(k, 0))] for k in ESTADOS] + [
        [_e(k), _e(v)] for k, v in conteo.items() if k not in ESTADOS
    ]
    pendientes = [
        [_e(a["cotizacion"].get("codigo")), _e(a["cotizacion"].get("cliente")), _e(a.get("solicitante")),
         _fecha_local(a.get("solicitado_en")), _dias(a.get("solicitado_en"), now), _money(a.get("precio_min"))]
        for a in data.get("pendientes", [])
    ]
    decididas = [
        [_e(a["cotizacion"].get("codigo")), _e(a["cotizacion"].get("cliente")),
         _e("Aprobada" if a.get("estado") == "aprobada" else "Rechazada"), _e(a.get("decidido_por")),
         _fecha_local(a.get("decidido_en")), _e(a.get("comentario"))]
        for a in data.get("decididas", [])
    ]
    sin_mov = [
        [_e(c.get("codigo")), _e(c.get("cliente")), _e(c.get("programa")), _e(c.get("creado_por")),
         _fecha_local(c.get("ultimo_cambio")), _dias(c.get("ultimo_cambio"), now)]
        for c in data.get("sin_movimiento", [])
    ]
    n = data.get("dias_sin_movimiento")
    cuerpo = (
        "<h3 style=\"font-size:15px\">Cotizaciones por estado</h3>"
        + _list_table(["Estado", "Cantidad"], conteo_rows, "Sin cotizaciones.")
        + "<h3 style=\"font-size:15px\">Pendientes de aprobacion</h3>"
        + _list_table(["Cotizacion", "Cliente", "Solicitante", "Solicitada", "Dias", "Precio minimo"],
                      pendientes, "No hay cotizaciones pendientes de aprobacion.")
        + "<h3 style=\"font-size:15px\">Aprobadas y rechazadas (ultimas 24 h)</h3>"
        + _list_table(["Cotizacion", "Cliente", "Decision", "Por", "Fecha", "Comentario"],
                      decididas, "Sin decisiones en las ultimas 24 horas.")
        + f"<h3 style=\"font-size:15px\">Abiertas sin movimiento hace mas de {_e(n)} dias</h3>"
        + _list_table(["Cotizacion", "Cliente", "Programa", "Creada por", "Ultimo cambio", "Dias"],
                      sin_mov, "Ninguna.")
    )
    return _shell(f"Resumen de cotizaciones - {fecha}", cuerpo)


def render_prueba(remitente: str) -> str:
    return _shell(
        "Correo de prueba de Pricing Studio",
        f"<p>Si recibes este correo, el envio por Microsoft Graph desde {_e(remitente)} funciona.</p>",
    )
