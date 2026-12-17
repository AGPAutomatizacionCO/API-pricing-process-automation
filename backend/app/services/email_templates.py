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


def revisar_url(base_url: str, id_publico: str) -> str:
    """Enlace de los correos: abre Pricing Studio (con la sesion corporativa) en Estado de Cotizaciones con la
    revision completa de la solicitud. No lleva token ni vence: la decision exige sesion y permiso en la app."""
    return f"{(base_url or '').rstrip('/')}/?revisar={quote(str(id_publico), safe='')}"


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


# ── Analisis de la pestaña Analisis (narrativa + tabla "Precio Promedio de Mercado") ──
# Lo captura el cotizador al enviar a aprobacion y viaja en el SnapshotJson de la solicitud bajo ANALISIS_KEY.
# Se guarda ya normalizado (analisis_seguro) y se vuelve a normalizar al renderizar: nunca se confia en su
# forma, todo texto pasa por _e() y solo hay negrita donde el segmento la marca. Las columnas son fijas aqui.
ANALISIS_KEY = "analisis"
MERCADO_COLUMNAS = ["Referencia", "Fórmula", "Precio pieza", "Precio m²", "Costo MP kit", "vs MP",
                    "Costo transf.", "Margen", "GM Eq P", "Área", "Qtde"]
_TONOS = {  # mismos colores de las tablas en Pricing Studio
    "original": ("#F0F4FF", "#1A2A5A"),
    "margen40": ("#FFF8F0", "#7A4A00"),
    "tresMP": ("#F0F8F0", "#1A5A2A"),
    "mercado": ("#EBF7F9", "#0F6B74"),
    "clienteM2": ("#F5EEF8", "#5A0080"),
    "clienteMgn": ("#F0F8FF", "#004080"),
    "minimo": ("#FEF6E8", "#8A5A00"),
    "target": ("#EAF7EE", "#1A6A30"),
}
_MAX_BLOQUES = 12
_MAX_SEGMENTOS = 60
_MAX_TEXTO_BLOQUE = 3000
_MAX_FILAS = 10
_MAX_CELDA = 160


def _segmentos(raw: Any) -> list[dict]:
    """Lista de {"t": texto, "b": negrita} recortada a _MAX_TEXTO_BLOQUE caracteres en total."""
    out: list[dict] = []
    total = 0
    if not isinstance(raw, list):
        return out
    for seg in raw[:_MAX_SEGMENTOS]:
        if not isinstance(seg, dict) or not isinstance(seg.get("t"), str):
            continue
        texto = " ".join(seg["t"].split())
        if seg["t"][:1].isspace():
            texto = " " + texto
        if seg["t"][-1:].isspace() and texto.strip():
            texto += " "
        texto = texto[: max(_MAX_TEXTO_BLOQUE - total, 0)]
        if not texto:
            continue
        total += len(texto)
        out.append({"t": texto, "b": seg.get("b") is True})
    return out if any(s["t"].strip() for s in out) else []


def _bloques(raw: Any) -> list[list[dict]]:
    if not isinstance(raw, list):
        return []
    return [b for b in (_segmentos(x) for x in raw[:_MAX_BLOQUES]) if b]


def _filas(raw: Any) -> list[dict]:
    filas = []
    for fila in (raw if isinstance(raw, list) else [])[:_MAX_FILAS]:
        if not isinstance(fila, dict) or not isinstance(fila.get("celdas"), list):
            continue
        celdas = [" ".join(str(c).split())[:_MAX_CELDA] if isinstance(c, (str, int, float)) else ""
                  for c in fila["celdas"][: len(MERCADO_COLUMNAS)]]
        celdas += [""] * (len(MERCADO_COLUMNAS) - len(celdas))
        if not celdas[0]:
            continue
        tono = fila.get("tono") if fila.get("tono") in _TONOS else ""
        filas.append({"tono": tono, "celdas": celdas})
    return filas


def analisis_seguro(raw: Any) -> dict | None:
    """Normaliza el analisis enviado por el cotizador. None si no trae nada utilizable."""
    if not isinstance(raw, dict):
        return None
    narrativa = _bloques(raw.get("narrativa"))
    vinetas = _bloques(raw.get("vinetas"))
    escenarios = _filas(raw.get("escenarios"))
    nota = raw.get("escenarios_nota")
    escenarios_nota = " ".join(nota.split())[:300] if isinstance(nota, str) else ""
    mercado = _filas(raw.get("mercado"))
    if not (narrativa or vinetas or escenarios or mercado):
        return None
    return {"escenarios": escenarios, "escenarios_nota": escenarios_nota if escenarios else "",
            "narrativa": narrativa, "vinetas": vinetas, "mercado": mercado}


def _segmentos_html(segs: list[dict]) -> str:
    return "".join(f"<strong>{escape(s['t'], quote=True)}</strong>" if s["b"] else escape(s["t"], quote=True)
                   for s in segs)


_H3 = "font-size:15px;margin:22px 0 8px;color:#1E2A38"


def _tabla_html(titulo: str, primera: str, nota: str, filas: list[dict]) -> str:
    """Tabla de escenarios (mismas 11 columnas que en Pricing Studio), con estilos en linea para Outlook."""
    th = ("padding:7px 9px;background:#1E2A38;color:#ffffff;font-size:11px;font-weight:700;"
          "text-transform:uppercase;letter-spacing:.3px;border:1px solid #1E2A38;white-space:nowrap")
    head = "".join(
        f"<th style=\"{th};text-align:{'left' if i < 2 else 'right'}\">{_e(c)}</th>"
        for i, c in enumerate([primera] + MERCADO_COLUMNAS[1:])
    )
    rows = ""
    for fila in filas:
        bg, color = _TONOS.get(fila["tono"], ("#FFFFFF", "#1F2A30"))
        celdas = []
        for i, c in enumerate(fila["celdas"]):
            base = f"padding:8px 9px;border:1px solid #DDE1E3;white-space:nowrap;text-align:{'left' if i < 2 else 'right'}"
            if i == 0:
                estilo = f"{base};white-space:normal;min-width:170px;font-weight:700;color:{color};background:{bg}"
            elif i == 2:
                estilo = f"{base};font-weight:700;color:{color};background:{bg}"
            elif i == 7:
                estilo = f"{base};font-weight:700;color:#FFFFFF;background:#1E2A38"
            else:
                estilo = f"{base};background:{bg}"
            celdas.append(f"<td style=\"{estilo}\">{_e(c)}</td>")
        rows += "<tr>" + "".join(celdas) + "</tr>"
    sub = f"<div style=\"font-size:12px;color:#6B7780;margin:-4px 0 8px\">{_e(nota)}</div>" if nota else ""
    # Sin titulo (tabla de la propuesta): solo la tabla, separada de lo anterior.
    cab = f"<h3 style=\"{_H3}\">{titulo}</h3>{sub}" if titulo else ""
    margen = "" if titulo else ";margin-top:14px"
    return (f"{cab}"
            f"<table style=\"{_STYLE_TABLE};font-size:12px{margen}\"><tr>{head}</tr>{rows}</table>")


def _analisis_html(raw: Any) -> str:
    an = analisis_seguro(raw)
    if not an:
        return ""
    h3 = _H3
    html = ""
    # Orden (IT, 2026-12-17): narrativa, Escenarios base y la tabla de la propuesta (Minimo / Target) sin titulo.
    if an["narrativa"] or an["vinetas"]:
        html += f"<h3 style=\"{h3}\">An&aacute;lisis narrativo &mdash; precio, comparativo y proyecci&oacute;n</h3>"
        html += "".join(f"<p style=\"margin:0 0 10px;line-height:1.55\">{_segmentos_html(p)}</p>" for p in an["narrativa"])
        if an["vinetas"]:
            html += ("<ul style=\"margin:0 0 6px;padding-left:20px;line-height:1.7\">"
                     + "".join(f"<li>{_segmentos_html(v)}</li>" for v in an["vinetas"]) + "</ul>")
    if an["escenarios"]:
        html += _tabla_html("Escenarios base", "Estado", an["escenarios_nota"], an["escenarios"])
    if an["mercado"]:
        html += _tabla_html("", "Referencia", "", an["mercado"])
    return html


def render_solicitud(a: dict, base_url: str) -> str:
    cuerpo = (
        "<p>Hay una cotizacion pendiente de tu aprobacion. Revisa el resumen y, cuando estes listo, "
        "decide en Pricing Studio:</p>"
        + _nota_html(a.get("nota"))
        + _kv_table(_resumen_cotizacion(a))
        + _analisis_html(a.get("analisis"))
        + "<p style=\"margin:22px 0 10px\">"
        + _button(revisar_url(base_url, a["id_publico"]), "Revisar y decidir en Pricing Studio", "#0f6b74")
        + "</p><p style=\"font-size:12px;color:#6b7780\">Abre Pricing Studio con tu sesion corporativa, en "
        "Estado de Cotizaciones, con esta cotizacion abierta. Alli puedes aprobarla o rechazarla (el rechazo "
        "pide un comentario). Solo el aprobador asignado o un administrador puede decidir.</p>"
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
    cuerpo = _kv_table(rows) + siguiente + _button(revisar_url(base_url, a["id_publico"]), "Ver en Pricing Studio", "#0f6b74")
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
