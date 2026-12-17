"""Correo de solicitud con el analisis de la pestaña Analisis: Escenarios Base, narrativa y Precio Promedio de Mercado."""
import json

from app.services import approval_repository as repo
from app.services import email_templates as tpl

FILA = ["Original", "L40-2", "$8,716.44", "$1,985.52", "$1,767.97", "5.00", "$3,824.93", "36.00%", "$2,072.00", "4.39", "8"]
MERC = ["Precio Mercado (GM Eq P = $259.00)", "L40-2", "$8,716.44", "$1,985.52", "$1,767.97", "4.93", "$3,824.93",
        "36.00%", "$259.00", "4.39", "8"]


def _analisis(**extra):
    base = {
        "escenarios": [{"tono": "original", "celdas": FILA}],
        "escenarios_nota": "Mercado: Philippines · GM Eq P objetivo: $600.00",
        "narrativa": [[{"t": "Para ", "b": False}, {"t": "CLIENTE", "b": True}, {"t": " la formula cuesta.", "b": False}]],
        "vinetas": [[{"t": "Precio 3×MP: ", "b": False}, {"t": "$5,226", "b": True}]],
        "mercado": [{"tono": "mercado", "celdas": MERC}],
    }
    base.update(extra)
    return base


def _aprob(analisis):
    return {"id_publico": "11111111-2222-3333-4444-555555555555", "solicitante": "ana@agpglass.com",
            "cotizacion": {"codigo": "COT-1", "cliente": "Cliente"}, "analisis": analisis}


def test_normaliza_y_conserva_lo_valido():
    an = tpl.analisis_seguro(_analisis())
    assert an["escenarios"][0] == {"tono": "original", "celdas": FILA}
    assert an["narrativa"][0][1] == {"t": "CLIENTE", "b": True}
    assert an["mercado"][0]["tono"] == "mercado"
    assert an["escenarios_nota"].startswith("Mercado: Philippines")


def test_descarta_basura_y_limita_tamanos():
    an = tpl.analisis_seguro({
        "escenarios": [{"tono": "<script>", "celdas": ["A", 1]}, "x", {"celdas": ["", "b"]}] + [{"celdas": ["F"]}] * 20,
        "narrativa": [[{"t": "x" * 5000, "b": "si"}]] * 30,
        "vinetas": "no es lista",
        "mercado": None,
    })
    assert an["escenarios"][0]["tono"] == ""                         # tono fuera de la lista blanca
    assert len(an["escenarios"][0]["celdas"]) == len(tpl.MERCADO_COLUMNAS)
    assert len(an["escenarios"]) == 8                                # 10 leidas: una no es fila, otra sin etiqueta
    assert len(an["narrativa"]) == 12
    assert len(an["narrativa"][0][0]["t"]) == 3000 and an["narrativa"][0][0]["b"] is False
    assert an["vinetas"] == [] and an["mercado"] == []
    assert tpl.analisis_seguro({}) is None
    assert tpl.analisis_seguro("x") is None


def test_correo_muestra_las_tres_secciones_en_orden():
    # IT, 2026-12-17: primero la narrativa, luego Escenarios base y al final la tabla de la propuesta, sin titulo.
    html = tpl.render_solicitud(_aprob(_analisis()), "https://app")
    i_nar = html.index("lisis narrativo")
    i_esc = html.index("Escenarios base")
    i_mer = html.index(">Referencia<")
    i_btn = html.index(">Revisar y decidir en Pricing Studio<")
    assert i_nar < i_esc < i_mer < i_btn                         # el aprobador lee todo antes de los botones
    assert "Precio promedio de mercado" not in html
    assert html.count("<h3") == 2                                 # narrativa y Escenarios base; la propuesta no lleva
    assert "<strong>CLIENTE</strong>" in html and "<strong>$5,226</strong>" in html
    assert "$2,072.00" in html and "Precio Mercado (GM Eq P = $259.00)" in html
    assert "#F0F4FF" in html and "#EBF7F9" in html                # colores de cada escenario


def test_correo_escapa_el_texto_del_analisis():
    an = _analisis(narrativa=[[{"t": "<img src=x onerror=alert(1)>", "b": True}]],
                   escenarios=[{"tono": "original", "celdas": ["<b>x</b>"] + FILA[1:]}],
                   escenarios_nota="<i>nota</i>")
    html = tpl.render_solicitud(_aprob(an), "https://app")
    assert "<img" not in html and "&lt;img src=x onerror=alert(1)&gt;" in html
    assert "<b>x</b>" not in html and "<i>nota</i>" not in html


def test_correo_sin_analisis_no_cambia():
    html = tpl.render_solicitud(_aprob(None), "https://app")
    assert "Escenarios base" not in html and ">Referencia<" not in html


def test_analisis_se_lee_del_snapshot():
    snap = json.dumps({tpl.ANALISIS_KEY: _analisis(), "piezas": []})
    assert repo._analisis(snap)["mercado"][0]["celdas"] == MERC
    assert repo._analisis(json.dumps({"piezas": []})) is None
    assert repo._analisis("no es json") is None
