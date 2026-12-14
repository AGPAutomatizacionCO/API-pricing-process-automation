"""Correo de solicitud editable desde la ventana "Enviar a aprobación": Para, CC, asunto y nota."""
import json

import pytest
from fastapi.testclient import TestClient

from app.api.routes import approval_routes
from app.main import app
from app.services import approval_repository as repo
from app.services import email_templates as tpl
from app.services import user_repository
from app.services.pricing_repository import Conflict

client = TestClient(app)
DOM = ["agpglass.com"]
APROB = ["gabriel@agpglass.com", "mgalindo@agpglass.com"]
SOL = "ana@agpglass.com"


def as_role(monkeypatch, role, email=SOL):
    monkeypatch.setattr(approval_routes, "get_current_user", lambda request: {"email": email, "role": role})


# ── Destinatarios ────────────────────────────────────────────

def test_sin_para_ni_cc_se_comporta_como_antes():
    para, cc = repo.resolver_destinatarios({}, APROB, SOL, DOM)
    assert para == APROB
    assert cc == [SOL]


def test_para_elegido_entre_aprobadores_y_cc_libre_del_dominio():
    para, cc = repo.resolver_destinatarios(
        {"para": [" Gabriel@AGPglass.com "], "cc": ["luis@agpglass.com", "gabriel@agpglass.com", "luis@agpglass.com"]},
        APROB, SOL, DOM)
    assert para == ["gabriel@agpglass.com"]
    assert cc == ["luis@agpglass.com"]          # sin duplicados ni los que ya van en Para


def test_cc_vacio_es_valido():
    _, cc = repo.resolver_destinatarios({"para": ["gabriel@agpglass.com"], "cc": []}, APROB, SOL, DOM)
    assert cc == []


def test_para_que_no_es_aprobador_se_rechaza():
    with pytest.raises(Conflict, match="Puede aprobar"):
        repo.resolver_destinatarios({"para": ["otro@agpglass.com"]}, APROB, SOL, DOM)


def test_para_vacio_se_rechaza():
    with pytest.raises(Conflict, match="al menos un aprobador"):
        repo.resolver_destinatarios({"para": []}, APROB, SOL, DOM)


def test_sin_aprobadores_vigentes_se_rechaza():
    with pytest.raises(Conflict, match="No hay aprobador activo"):
        repo.resolver_destinatarios({}, [], SOL, DOM)


def test_cc_fuera_del_dominio_se_rechaza():
    with pytest.raises(Conflict, match="fuera de los dominios"):
        repo.resolver_destinatarios({"para": ["gabriel@agpglass.com"], "cc": ["x@gmail.com"]}, APROB, SOL, DOM)


def test_demasiados_aprobadores_no_caben_en_la_columna():
    muchos = [f"aprobador.numero.{i:02d}.con.nombre.largo@agpglass.com" for i in range(6)]
    with pytest.raises(Conflict, match="Demasiados"):
        repo.resolver_destinatarios({"para": muchos}, muchos, SOL, DOM)


# ── Esquema y rutas ──────────────────────────────────────────

def test_esquema_acepta_campos_nuevos_y_limita_tamanos(monkeypatch):
    as_role(monkeypatch, "ANALYST")
    seen = {}
    monkeypatch.setattr(repo, "solicitar_aprobacion", lambda c, p, **k: seen.update(p) or {"id_publico": "x"})
    body = {"snapshot": {}, "para": ["gabriel@agpglass.com"], "cc": [], "asunto": "Asunto", "nota": "Urgente"}
    assert client.post("/api/pricing/cotizaciones/COT-1/aprobacion", json=body).status_code == 201
    assert seen["para"] == ["gabriel@agpglass.com"] and seen["asunto"] == "Asunto" and seen["nota"] == "Urgente"
    assert client.post("/api/pricing/cotizaciones/COT-1/aprobacion",
                       json={**body, "nota": "x" * 2001}).status_code == 422
    assert client.post("/api/pricing/cotizaciones/COT-1/aprobacion",
                       json={**body, "asunto": "x" * 401}).status_code == 422


def test_lista_de_aprobadores_solo_para_quien_puede_enviar(monkeypatch):
    monkeypatch.setattr(user_repository, "list_approvers", lambda cur=None: APROB)
    as_role(monkeypatch, "VIEWER")
    assert client.get("/api/pricing/aprobadores").status_code == 403
    as_role(monkeypatch, "ANALYST")
    r = client.get("/api/pricing/aprobadores")
    assert r.status_code == 200
    assert r.json()["data"] == [{"email": e} for e in APROB]


# ── Nota en el correo ────────────────────────────────────────

def test_nota_se_lee_del_snapshot():
    assert repo._nota(json.dumps({repo.NOTA_KEY: "Respuesta antes del viernes"})) == "Respuesta antes del viernes"
    assert repo._nota(json.dumps({"otra": 1})) is None
    assert repo._nota("no es json") is None
    assert repo._nota(None) is None


def _aprob(nota=None):
    return {"id_publico": "11111111-2222-3333-4444-555555555555", "nota": nota, "solicitante": SOL,
            "cotizacion": {"codigo": "COT-1", "cliente": "Cliente"}}


def test_correo_muestra_la_nota_escapada_y_con_saltos():
    html = tpl.render_solicitud(_aprob("<b>urgente</b>\nsegunda linea"), "https://app", "T" * 43, 72)
    assert "Nota de quien solicita" in html
    assert "&lt;b&gt;urgente&lt;/b&gt;<br>segunda linea" in html
    assert "<b>urgente</b>" not in html


def test_correo_sin_nota_no_cambia():
    html = tpl.render_solicitud(_aprob(None), "https://app", "T" * 43, 72)
    assert "Nota de quien solicita" not in html


def test_asunto_por_defecto():
    assert repo.default_asunto("COT-1", None) == "Aprobacion requerida: COT-1 - sin cliente"
