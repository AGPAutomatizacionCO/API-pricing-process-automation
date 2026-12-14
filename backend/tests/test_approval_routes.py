import pytest
from fastapi.testclient import TestClient

from app.api.routes import approval_routes
from app.main import app
from app.services import approval_repository as repo
from app.services import mail_service as ms
from app.services.pricing_repository import Conflict

client = TestClient(app)
ID = "11111111-2222-3333-4444-555555555555"
TOKEN = "A" * 43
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
    r = client.post(f"/api/pricing/aprobaciones/{ID}/decision", json={"decision": "rechazar", "token": TOKEN})
    assert r.status_code == 422


def test_decision_de_no_aprobador_es_403(monkeypatch):
    as_role(monkeypatch, "ADMIN", email="otro@agpglass.com")

    def forbidden(*a, **k):
        raise repo.Forbidden("Solo el aprobador")

    monkeypatch.setattr(repo, "decidir_aprobacion", forbidden)
    r = client.post(f"/api/pricing/aprobaciones/{ID}/decision", json={"decision": "aprobar", "token": TOKEN})
    assert r.status_code == 403


def test_id_publico_invalido(monkeypatch):
    as_role(monkeypatch, "VIEWER")
    assert client.get("/api/pricing/aprobaciones/1%20OR%201=1").status_code == 422


def test_ver_marca_puede_decidir(monkeypatch):
    from app.services import user_repository
    monkeypatch.setattr(user_repository, "is_active_approver", lambda e, cur=None: True)
    as_role(monkeypatch, "VIEWER", email="MGalindo@agpglass.com")
    monkeypatch.setattr(repo, "get_aprobacion", lambda i: {"id_publico": i, "estado": "pendiente",
                                                           "solicitante": "ana@agpglass.com",
                                                           "aprobador_asignado": "mgalindo@agpglass.com"})
    assert client.get(f"/api/pricing/aprobaciones/{ID}").json()["data"]["puede_decidir"] is True
    # Un ANALYST que no es el aprobador asignado no decide (un ADMIN si: ver test_aprobacion_en_app).
    as_role(monkeypatch, "ANALYST", email="otro@agpglass.com")
    assert client.get(f"/api/pricing/aprobaciones/{ID}").json()["data"]["puede_decidir"] is False
    # Aprobador asignado pero desactivado (o sin PuedeAprobar) en Usuarios y roles: no puede decidir.
    as_role(monkeypatch, "VIEWER", email="mgalindo@agpglass.com")
    monkeypatch.setattr(user_repository, "is_active_approver", lambda e, cur=None: False)
    assert client.get(f"/api/pricing/aprobaciones/{ID}").json()["data"]["puede_decidir"] is False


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


def test_decision_exige_token(monkeypatch):
    as_role(monkeypatch, "VIEWER")
    called = []
    monkeypatch.setattr(repo, "decidir_aprobacion", lambda *a, **k: called.append(1) or {})
    assert client.post(f"/api/pricing/aprobaciones/{ID}/decision", json={"decision": "aprobar"}).status_code == 422
    r = client.post(f"/api/pricing/aprobaciones/{ID}/decision", json={"decision": "aprobar", "token": "x<script>" * 3})
    assert r.status_code == 422
    assert called == []


def test_decision_no_existe_por_get(monkeypatch):
    as_role(monkeypatch, "VIEWER")
    called = []
    monkeypatch.setattr(repo, "decidir_aprobacion", lambda *a, **k: called.append(1) or {})
    r = client.get(f"/api/pricing/aprobaciones/{ID}/decision?decision=aprobar&token={TOKEN}")
    assert r.status_code == 405 and called == []


def test_token_usado_o_vencido_es_410(monkeypatch):
    as_role(monkeypatch, "VIEWER")

    def gone(*a, **k):
        raise repo.Gone("expiro")

    monkeypatch.setattr(repo, "decidir_aprobacion", gone)
    r = client.post(f"/api/pricing/aprobaciones/{ID}/decision", json={"decision": "aprobar", "token": TOKEN})
    assert r.status_code == 410


def test_reenviar(monkeypatch):
    as_role(monkeypatch, "VIEWER")
    monkeypatch.setattr(repo, "reenviar_solicitud", lambda i, **k: {"id_publico": i})
    assert client.post(f"/api/pricing/aprobaciones/{ID}/reenviar").status_code == 200
