import pytest
from fastapi.testclient import TestClient

from app.api.routes import approval_routes
from app.main import app
from app.services import approval_repository as repo
from app.services import mail_service as ms
from app.services.pricing_repository import Conflict

client = TestClient(app)
ID = "11111111-2222-3333-4444-555555555555"
SOLICITUD = {"precio_min": 10, "precio_target": 12, "escenario": "target", "snapshot": {"pricing": {}}}


def as_role(monkeypatch, role, email="t@agpglass.com"):
    monkeypatch.setattr(approval_routes, "get_current_user", lambda request: {"email": email, "role": role})


def test_solicitar_requiere_analyst(monkeypatch):
    as_role(monkeypatch, "VIEWER")
    assert client.post("/api/pricing/cotizaciones/COT-1/aprobacion", json=SOLICITUD).status_code == 403


def test_solicitar_ok_y_conflicto(monkeypatch):
    as_role(monkeypatch, "ANALYST")
    monkeypatch.setattr(repo, "solicitar_aprobacion", lambda c, p, **k: {"id_publico": ID, "estado": "pendiente"})
    assert client.post("/api/pricing/cotizaciones/COT-1/aprobacion", json=SOLICITUD).status_code == 201

    def busy(*a, **k):
        raise Conflict("ya en aprobacion")

    monkeypatch.setattr(repo, "solicitar_aprobacion", busy)
    assert client.post("/api/pricing/cotizaciones/COT-1/aprobacion", json=SOLICITUD).status_code == 409


def test_rechazo_sin_comentario_es_422(monkeypatch):
    as_role(monkeypatch, "VIEWER")
    r = client.post(f"/api/pricing/aprobaciones/{ID}/decision", json={"decision": "rechazar"})
    assert r.status_code == 422


def test_decision_de_no_aprobador_es_403(monkeypatch):
    as_role(monkeypatch, "ADMIN", email="otro@agpglass.com")

    def forbidden(*a, **k):
        raise repo.Forbidden("Solo el aprobador")

    monkeypatch.setattr(repo, "decidir_aprobacion", forbidden)
    r = client.post(f"/api/pricing/aprobaciones/{ID}/decision", json={"decision": "aprobar"})
    assert r.status_code == 403


def test_id_publico_invalido(monkeypatch):
    as_role(monkeypatch, "VIEWER")
    assert client.get("/api/pricing/aprobaciones/1%20OR%201=1").status_code == 422


def test_ver_marca_puede_decidir(monkeypatch):
    as_role(monkeypatch, "VIEWER", email="MGalindo@agpglass.com")
    monkeypatch.setattr(repo, "get_aprobacion", lambda i: {"id_publico": i, "estado": "pendiente"})
    monkeypatch.setattr(repo, "get_config", lambda: {"Aprobacion.Aprobadores": "mgalindo@agpglass.com"})
    assert client.get(f"/api/pricing/aprobaciones/{ID}").json()["data"]["puede_decidir"] is True


@pytest.mark.parametrize("role,expected", [("ANALYST", 403), ("VIEWER", 403)])
def test_test_mail_solo_admin(monkeypatch, role, expected):
    as_role(monkeypatch, role)
    assert client.post("/api/internal/test-mail", json={"to": "a@agpglass.com"}).status_code == expected


def test_test_mail_rechaza_externo_y_envia_interno(monkeypatch):
    as_role(monkeypatch, "ADMIN")
    monkeypatch.setattr(repo, "get_config", lambda: {"Correo.DominiosPermitidos": "agpglass.com"})
    assert client.post("/api/internal/test-mail", json={"to": "x@gmail.com"}).status_code == 422

    monkeypatch.setattr(ms, "send_mail", lambda to, s, h, **k: ms.MailResult(202, "rid", "crid"))
    r = client.post("/api/internal/test-mail", json={"to": "a@agpglass.com"})
    assert r.status_code == 200 and r.json()["graph_status"] == 202


def test_test_mail_error_de_graph_es_502(monkeypatch):
    as_role(monkeypatch, "ADMIN")
    monkeypatch.setattr(repo, "get_config", lambda: {})

    def fail(*a, **k):
        raise ms.MailForbidden("sin consentimiento", status_code=403, request_id="rid")

    monkeypatch.setattr(ms, "send_mail", fail)
    r = client.post("/api/internal/test-mail", json={"to": "a@agpglass.com"})
    assert r.status_code == 502 and r.json()["detail"]["graph_status"] == 403
