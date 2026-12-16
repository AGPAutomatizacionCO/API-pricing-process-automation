"""Autoaprobacion de un ADMIN (pestana Analisis): solicitud creada ya aprobada, sin correo, con comentario."""
import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.routes import approval_routes
from app.main import app
from app.services import approval_repository as repo
from app.services import pricing_repository as prepo

client = TestClient(app)
ADMIN = {"email": "Jefe@agpglass.com", "role": "ADMIN"}
ID = "11111111-2222-3333-4444-555555555555"
BODY = {"costo_total": 80, "precio_min": 100, "precio_target": 120, "margen_pct": 33.3, "escenario": "target",
        "huella": "h1", "snapshot": {"piezas": [{"id": 1}]}, "comentario": "Cliente con precio pactado"}


def as_role(monkeypatch, role, email="jefe@agpglass.com"):
    monkeypatch.setattr(approval_routes, "get_current_user", lambda request: {"email": email, "role": role})


# ── Ruta ─────────────────────────────────────────────────────

def test_solo_admin(monkeypatch):
    llamadas = []
    monkeypatch.setattr(repo, "autoaprobar_admin",
                        lambda codigo, payload, **k: llamadas.append((codigo, payload["comentario"])) or {"estado": "aprobada"})
    for rol in ("ANALYST", "VIEWER"):
        as_role(monkeypatch, rol)
        assert client.post("/api/pricing/cotizaciones/COT-1/autoaprobacion", json=BODY).status_code == 403
    assert llamadas == []
    as_role(monkeypatch, "ADMIN")
    r = client.post("/api/pricing/cotizaciones/COT-1/autoaprobacion", json=BODY)
    assert r.status_code == 201 and r.json()["data"]["estado"] == "aprobada"
    assert llamadas == [("COT-1", "Cliente con precio pactado")]


@pytest.mark.parametrize("cambio", [
    {"comentario": "   "},          # comentario obligatorio
    {"comentario": None},
    {"precio_min": 0},              # sin Price Brief no hay nada que aprobar
    {"precio_target": None},
])
def test_valida_cuerpo(monkeypatch, cambio):
    monkeypatch.setattr(repo, "autoaprobar_admin", lambda *a, **k: pytest.fail("no debia llamarse"))
    as_role(monkeypatch, "ADMIN")
    r = client.post("/api/pricing/cotizaciones/COT-1/autoaprobacion", json={**BODY, **cambio})
    assert r.status_code == 422


def test_cotizacion_no_abierta_da_409(monkeypatch):
    def conflicto(*a, **k):
        raise prepo.Conflict("La cotizacion esta 'en_aprobacion'; solo se aprueban las abiertas.")
    monkeypatch.setattr(repo, "autoaprobar_admin", conflicto)
    as_role(monkeypatch, "ADMIN")
    assert client.post("/api/pricing/cotizaciones/COT-1/autoaprobacion", json=BODY).status_code == 409


# ── Repositorio con conexion simulada ────────────────────────

class FakeCursor:
    def __init__(self, fetchone=()):
        self.one = list(fetchone)
        self.calls = []

    def execute(self, sql, *params):
        self.calls.append((" ".join(sql.split()), params))
        return self

    def fetchone(self):
        return self.one.pop(0) if self.one else None


def fake_db(monkeypatch, cur):
    conn = SimpleNamespace(cursor=lambda: cur, committed=0)
    conn.commit = lambda: setattr(conn, "committed", conn.committed + 1)

    @contextmanager
    def get_connection():
        yield conn

    monkeypatch.setattr(repo, "get_connection", get_connection)
    monkeypatch.setattr(repo, "get_aprobacion", lambda i: {"id_publico": i, "estado": "aprobada"})
    return conn


def _sql(cur, fragment):
    return [c for c in cur.calls if fragment in c[0]]


def test_crea_solicitud_aprobada_sin_correo(monkeypatch):
    cur = FakeCursor(fetchone=[SimpleNamespace(IdCotizacion=3, Estado="abierta"), (9, ID)])
    conn = fake_db(monkeypatch, cur)
    payload = {**BODY, "snapshot": {"piezas": [], repo.NOTA_KEY: "x"}}
    data = repo.autoaprobar_admin("COT-1", payload, user=ADMIN, ip="10.0.0.1")
    assert data == {"id_publico": ID, "estado": "aprobada"}

    sql, params = _sql(cur, "INSERT INTO dbo.App_Finanzas_Pricing_Aprobacion")[0]
    assert "VALUES (?, 'aprobada'," in sql
    # Solicitante = aprobador asignado = quien decide (el ADMIN, en minusculas) y el comentario guardado.
    assert params[:5] == (3, "jefe@agpglass.com", "jefe@agpglass.com", "jefe@agpglass.com", "Cliente con precio pactado")
    assert params[6:8] == (100, 120)
    assert repo.NOTA_KEY not in json.loads(params[-1])

    sql, params = _sql(cur, "UPDATE dbo.App_Finanzas_Pricing_Cotizacion")[0]
    assert "SET Estado = 'aprobada', PrecioMinAprobado = ?, PrecioTarget = ?" in sql and params[:2] == (100, 120)
    assert not _sql(cur, "App_Finanzas_Pricing_Correo")          # sin correo
    audit = [p for _, p in _sql(cur, "INSERT INTO dbo.App_Finanzas_Pricing_Auditoria")]
    assert audit[-1][2] == "APROBACION_AUTOAPROBADA" and '"via": "autoaprobacion-admin"' in audit[-1][7]
    assert conn.committed == 1


@pytest.mark.parametrize("estado", ["en_aprobacion", "aprobada", "archivada"])
def test_solo_cotizaciones_abiertas(monkeypatch, estado):
    cur = FakeCursor(fetchone=[SimpleNamespace(IdCotizacion=3, Estado=estado)])
    conn = fake_db(monkeypatch, cur)
    with pytest.raises(prepo.Conflict, match="abiertas"):
        repo.autoaprobar_admin("COT-1", BODY, user=ADMIN, ip=None)
    assert not _sql(cur, "INSERT INTO dbo.App_Finanzas_Pricing_Aprobacion") and conn.committed == 0


def test_cotizacion_inexistente(monkeypatch):
    fake_db(monkeypatch, FakeCursor(fetchone=[None]))
    with pytest.raises(prepo.NotFound):
        repo.autoaprobar_admin("COT-X", BODY, user=ADMIN, ip=None)


@pytest.mark.parametrize("user,comentario,error", [
    ({"email": "ana@agpglass.com", "role": "ANALYST"}, "ok", repo.Forbidden),
    (ADMIN, "  ", prepo.Conflict),
])
def test_rechaza_sin_rol_o_sin_comentario(monkeypatch, user, comentario, error):
    cur = FakeCursor(fetchone=[SimpleNamespace(IdCotizacion=3, Estado="abierta"), (9, ID)])
    fake_db(monkeypatch, cur)
    with pytest.raises(error):
        repo.autoaprobar_admin("COT-1", {**BODY, "comentario": comentario}, user=user, ip=None)
    assert cur.calls == []


def test_la_regla_de_solicitudes_propias_no_cambia():
    pend = {"estado": "pendiente", "solicitante": "jefe@agpglass.com", "aprobador_asignado": "otro@agpglass.com"}
    assert repo.permiso_decidir(ADMIN, pend, aprobador_activo=True) is None
