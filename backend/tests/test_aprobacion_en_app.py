"""Decision de aprobacion dentro de Pricing Studio (sin token del correo), bandeja de pendientes y ultima
solicitud en la cotizacion."""
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.routes import approval_routes
from app.main import app
from app.services import approval_repository as repo
from app.services import pricing_repository as prepo
from app.services import user_repository

client = TestClient(app)
ID = "11111111-2222-3333-4444-555555555555"
APROBADOR = "mgalindo@agpglass.com"
SOLICITANTE = "ana@agpglass.com"


def as_role(monkeypatch, role, email):
    monkeypatch.setattr(approval_routes, "get_current_user", lambda request: {"email": email, "role": role})


# ── Reglas de permiso ────────────────────────────────────────

PEND = {"estado": "pendiente", "solicitante": SOLICITANTE, "aprobador_asignado": f"{APROBADOR};otro@agpglass.com"}


@pytest.mark.parametrize("user,activo,esperado", [
    ({"email": "MGalindo@agpglass.com", "role": "VIEWER"}, True, "aprobador"),
    ({"email": APROBADOR, "role": "VIEWER"}, False, None),          # desactivado en Usuarios y roles
    ({"email": APROBADOR, "role": "ADMIN"}, False, "admin"),         # inactivo pero ADMIN: decide como ADMIN
    ({"email": "jefe@agpglass.com", "role": "ADMIN"}, False, "admin"),
    ({"email": "jefe@agpglass.com", "role": "ANALYST"}, True, None),  # aprobador activo pero no asignado
    ({"email": SOLICITANTE, "role": "ADMIN"}, True, None),            # nadie decide su propia solicitud
])
def test_permiso_decidir(user, activo, esperado):
    assert repo.permiso_decidir(user, PEND, aprobador_activo=activo) == esperado


def test_permiso_decidir_solo_pendientes():
    for estado in ("aprobada", "rechazada", "cancelada"):
        assert repo.permiso_decidir({"email": "x@agpglass.com", "role": "ADMIN"}, {**PEND, "estado": estado},
                                    aprobador_activo=True) is None


# ── Rutas ────────────────────────────────────────────────────

def test_ver_marca_como_decide(monkeypatch):
    monkeypatch.setattr(repo, "get_aprobacion", lambda i: {"id_publico": i, **PEND})
    monkeypatch.setattr(user_repository, "is_active_approver", lambda e, cur=None: True)
    as_role(monkeypatch, "VIEWER", APROBADOR)
    d = client.get(f"/api/pricing/aprobaciones/{ID}").json()["data"]
    assert d["puede_decidir"] is True and d["decide_como"] == "aprobador" and d["comentario_obligatorio"] is False
    as_role(monkeypatch, "ADMIN", "jefe@agpglass.com")
    d = client.get(f"/api/pricing/aprobaciones/{ID}").json()["data"]
    assert d["puede_decidir"] is True and d["decide_como"] == "admin" and d["comentario_obligatorio"] is True
    as_role(monkeypatch, "ADMIN", SOLICITANTE)
    d = client.get(f"/api/pricing/aprobaciones/{ID}").json()["data"]
    assert d["puede_decidir"] is False and d["es_solicitante"] is True


def test_decision_app_sin_token(monkeypatch):
    llamadas = []
    monkeypatch.setattr(user_repository, "is_active_approver", lambda e, cur=None: True)

    def decidir(i, decision, comentario, **k):
        llamadas.append((i, decision, comentario, k["user"]["email"]))
        return {"id_publico": i, **PEND, "estado": "aprobada"}

    monkeypatch.setattr(repo, "decidir_en_app", decidir)
    as_role(monkeypatch, "VIEWER", APROBADOR)
    r = client.post(f"/api/pricing/aprobaciones/{ID}/decision-app", json={"decision": "aprobar"})
    assert r.status_code == 200 and r.json()["data"]["estado"] == "aprobada"
    assert llamadas == [(ID, "aprobar", None, APROBADOR)]
    # El rechazo exige comentario ya en la validacion.
    r = client.post(f"/api/pricing/aprobaciones/{ID}/decision-app", json={"decision": "rechazar"})
    assert r.status_code == 422


def test_decision_app_errores(monkeypatch):
    as_role(monkeypatch, "ANALYST", SOLICITANTE)

    def propia(*a, **k):
        raise repo.Forbidden("No puedes aprobar ni rechazar tu propia solicitud.")

    monkeypatch.setattr(repo, "decidir_en_app", propia)
    r = client.post(f"/api/pricing/aprobaciones/{ID}/decision-app", json={"decision": "aprobar"})
    assert r.status_code == 403 and "propia" in r.json()["detail"]
    assert client.post("/api/pricing/aprobaciones/x/decision-app", json={"decision": "aprobar"}).status_code == 422


def test_pendientes(monkeypatch):
    as_role(monkeypatch, "VIEWER", APROBADOR)
    monkeypatch.setattr(repo, "list_pendientes_para", lambda u: [{"id_publico": ID, "como": "aprobador"}])
    r = client.get("/api/pricing/aprobaciones/pendientes")
    assert r.status_code == 200 and r.json()["count"] == 1


# ── Repositorio con conexion simulada ────────────────────────

class FakeCursor:
    def __init__(self, fetchone=(), fetchall=(), rowcount=1):
        self.one = list(fetchone)
        self.all = list(fetchall)
        self.rowcount = rowcount
        self.calls = []

    def execute(self, sql, *params):
        self.calls.append((" ".join(sql.split()), params))
        return self

    def fetchone(self):
        return self.one.pop(0) if self.one else None

    def fetchall(self):
        return self.all.pop(0) if self.all else []


def fake_db(monkeypatch, cur):
    conn = SimpleNamespace(cursor=lambda: cur, committed=0)
    conn.commit = lambda: setattr(conn, "committed", conn.committed + 1)

    @contextmanager
    def get_connection():
        yield conn

    monkeypatch.setattr(repo, "get_connection", get_connection)
    monkeypatch.setattr(prepo, "get_connection", get_connection)
    return conn


def _lock_row(**kw):
    base = dict(IdAprobacion=7, IdCotizacion=3, Estado="pendiente", Solicitante=SOLICITANTE,
                AprobadorAsignado=APROBADOR, PrecioMin=10, PrecioTarget=12, TokenHash=b"x" * 32,
                TokenVigente=True, TokenUsado=False, Codigo="COT-1", Cliente="CLIENTE EJEMPLO")
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture
def repo_db(monkeypatch):
    monkeypatch.setattr(repo, "_read_config", lambda cur: {"Correo.DominiosPermitidos": "agpglass.com"})
    monkeypatch.setattr(repo, "get_aprobacion", lambda i: {"id_publico": i})

    def build(row, activo=True):
        monkeypatch.setattr(user_repository, "is_active_approver", lambda e, cur=None: activo)
        cur = FakeCursor(fetchone=[row])
        return cur, fake_db(monkeypatch, cur)
    return build


def _sql(cur, fragment):
    return [c for c in cur.calls if fragment in c[0]]


def test_decidir_en_app_aprobador(monkeypatch, repo_db):
    cur, conn = repo_db(_lock_row())
    repo.decidir_en_app(ID, "aprobar", None, user={"email": APROBADOR, "role": "VIEWER"}, ip=None)
    upd = _sql(cur, "UPDATE dbo.App_Finanzas_Pricing_Aprobacion SET Estado")
    assert upd and "TokenHash = ?" not in upd[0][0].split("WHERE")[1]   # sin token
    assert _sql(cur, "SET Estado = 'aprobada', PrecioMinAprobado")
    assert any(p[0] == "resultado_aprobacion" for _, p in _sql(cur, "INSERT INTO dbo.App_Finanzas_Pricing_Correo"))
    audit = [p for s, p in _sql(cur, "INSERT INTO dbo.App_Finanzas_Pricing_Auditoria")]
    assert audit[-1][2] == "APROBACION_APROBADA" and '"via": "app"' in audit[-1][7]
    assert conn.committed == 1


def test_decidir_en_app_admin_exige_comentario(monkeypatch, repo_db):
    admin = {"email": "jefe@agpglass.com", "role": "ADMIN"}
    cur, conn = repo_db(_lock_row(), activo=False)
    with pytest.raises(prepo.Conflict, match="administrador"):
        repo.decidir_en_app(ID, "aprobar", "  ", user=admin, ip=None)
    assert conn.committed == 0
    cur, conn = repo_db(_lock_row(), activo=False)
    repo.decidir_en_app(ID, "aprobar", "Ok de gerencia", user=admin, ip=None)
    audit = [p for s, p in _sql(cur, "INSERT INTO dbo.App_Finanzas_Pricing_Auditoria")]
    assert '"via": "app-admin"' in audit[-1][7]


@pytest.mark.parametrize("user,evento", [
    ({"email": SOLICITANTE, "role": "ADMIN"}, "APROBACION_PROPIA_DENEGADA"),
    ({"email": "otro@agpglass.com", "role": "ANALYST"}, "APROBACION_NO_AUTORIZADA"),
])
def test_decidir_en_app_denegado_queda_en_auditoria(monkeypatch, repo_db, user, evento):
    cur, conn = repo_db(_lock_row())
    with pytest.raises(repo.Forbidden):
        repo.decidir_en_app(ID, "aprobar", "x", user=user, ip=None)
    audit = [p for s, p in _sql(cur, "INSERT INTO dbo.App_Finanzas_Pricing_Auditoria")]
    assert audit[-1][2] == evento and audit[-1][5] == "DENIED"
    assert not _sql(cur, "UPDATE dbo.App_Finanzas_Pricing_Aprobacion")


def test_enlace_viejo_tampoco_permite_autoaprobar(monkeypatch, repo_db):
    cur, conn = repo_db(_lock_row(Solicitante=APROBADOR))
    with pytest.raises(repo.Forbidden, match="propia"):
        repo.decidir_aprobacion(ID, "aprobar", None, "T" * 43, user={"email": APROBADOR, "role": "VIEWER"}, ip=None)


def test_rechazo_vuelve_a_abierta(monkeypatch, repo_db):
    cur, _ = repo_db(_lock_row())
    repo.decidir_en_app(ID, "rechazar", "Margen bajo", user={"email": APROBADOR, "role": "VIEWER"}, ip=None)
    assert _sql(cur, "SET Estado = 'abierta'")


def test_list_pendientes_para_filtra(monkeypatch):
    rows = {
        "a1": dict(solicitante=SOLICITANTE, aprobador_asignado=APROBADOR),
        "a2": dict(solicitante=APROBADOR, aprobador_asignado=APROBADOR),            # la propia: no
        "a3": dict(solicitante=SOLICITANTE, aprobador_asignado="otro@agpglass.com"),
    }
    monkeypatch.setattr(repo, "_aprob_row", lambda r, with_snapshot=True: {"id_publico": r, "estado": "pendiente", **rows[r]})
    monkeypatch.setattr(user_repository, "is_active_approver", lambda e, cur=None: True)
    fake_db(monkeypatch, FakeCursor(fetchall=[list(rows)]))
    out = repo.list_pendientes_para({"email": APROBADOR, "role": "VIEWER"})
    assert [a["id_publico"] for a in out] == ["a1"]
    fake_db(monkeypatch, FakeCursor(fetchall=[list(rows)]))
    out = repo.list_pendientes_para({"email": APROBADOR, "role": "ADMIN"})
    assert [(a["id_publico"], a["como"]) for a in out] == [("a1", "aprobador"), ("a3", "admin")]


def test_cotizacion_trae_ultima_aprobacion():
    row = SimpleNamespace(
        IdCotizacion=1, Codigo="COT-1", Fecha=datetime(2026, 12, 1).date(), UnidadComercial="UC", Cliente="C",
        Pm="PM", Programa="P", Estado="en_aprobacion", PrecioMinAprobado=None, PrecioTarget=None,
        CreadoPor="a", CreadoEnUtc=datetime(2026, 12, 1), ModificadoPor=None, ModificadoEnUtc=None,
        RowVer=b"\x01", ApIdPublico="ABC-1", ApEstado="pendiente", ApSolicitante=SOLICITANTE,
        ApSolicitadoEnUtc=datetime(2026, 12, 14, 15), ApAprobadorAsignado=APROBADOR, ApDecididoPor=None,
        ApDecididoEnUtc=None, ApComentario=None, ApPrecioMin=10, ApPrecioTarget=12, ApHuellaPrecios="h1",
    )
    a = prepo._cot_row(row)["aprobacion"]
    assert a["id_publico"] == "abc-1" and a["estado"] == "pendiente" and a["solicitante"] == SOLICITANTE
    assert a["huella_precios"] == "h1" and a["precio_min"] == 10.0
    row.ApIdPublico = None
    assert prepo._cot_row(row)["aprobacion"] is None


def test_consulta_de_cotizaciones_incluye_ultima_aprobacion(monkeypatch):
    cur = FakeCursor(fetchall=[[]])
    fake_db(monkeypatch, cur)
    prepo.list_cotizaciones(estado=None, cliente=None, limit=10, offset=0)
    sql = cur.calls[0][0]
    assert "OUTER APPLY" in sql and "TOP 1" in sql and "ORDER BY a.SolicitadoEnUtc DESC" in sql
