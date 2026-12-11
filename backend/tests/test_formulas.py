"""Biblioteca de formulas compartida (Paso 2): variantes, permisos, concurrencia y carga SQL."""
import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.routes import pricing_routes
from app.api.schemas import FORMULA_DETALLE_MAX, FormulaCreate
from app.main import app
from app.services import pricing_repository as repo
from scripts import formulas_to_sql as f2s

client = TestClient(app)

ENTRY = {"code": "L21-1", "tono": "Clear", "tipoProd": "LAT", "pvbT": False, "nivel": "3", "geo": "Curva",
         "area": 0.5357, "rechPct": 0.1, "costoTotal": 337.123456, "rows": [{"item": 1, "nombre": "CR 6"}]}
BODY = {"code": "L21-1", "tono": "Clear", "tipo_prod": "LAT", "pvb_t": False, "nivel": "3", "geo": "Curva",
        "area": 0.5357, "rech_pct": 0.1, "costo_total": 337.123456, "detalle": ENTRY}


def as_role(monkeypatch, role):
    monkeypatch.setattr(pricing_routes, "get_current_user",
                        lambda request: {"email": "t@agpglass.com", "role": role})


# ── Permisos ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("method,url,role,expected", [
    ("get", "/api/pricing/formulas", "VIEWER", 200),
    ("post", "/api/pricing/formulas", "VIEWER", 403),
    ("post", "/api/pricing/formulas", "ANALYST", 201),
    ("put", "/api/pricing/formulas/7", "VIEWER", 403),
    ("put", "/api/pricing/formulas/7", "ANALYST", 200),
    ("delete", "/api/pricing/formulas/7", "ANALYST", 403),
    ("delete", "/api/pricing/formulas/7", "ADMIN", 204),
])
def test_formula_roles(monkeypatch, method, url, role, expected):
    as_role(monkeypatch, role)
    monkeypatch.setattr(repo, "list_formulas", lambda **k: [])
    monkeypatch.setattr(repo, "create_formula", lambda p, **k: {"id": 7, **p})
    monkeypatch.setattr(repo, "update_formula", lambda i, p, e, **k: {"id": i})
    monkeypatch.setattr(repo, "delete_formula", lambda i, **k: None)
    kwargs = {}
    if method == "post":
        kwargs["json"] = BODY
    if method == "put":
        kwargs["json"] = {k: v for k, v in BODY.items() if k not in ("code", "tono", "tipo_prod", "pvb_t")}
        kwargs["headers"] = {"If-Match": '"0a"'}
    assert getattr(client, method)(url, **kwargs).status_code == expected


def test_list_with_detalle_flag(monkeypatch):
    as_role(monkeypatch, "VIEWER")
    seen = {}
    monkeypatch.setattr(repo, "list_formulas", lambda **k: seen.update(k) or [])
    assert client.get("/api/pricing/formulas?detalle=true&limit=500").status_code == 200
    assert seen["with_detail"] is True and seen["limit"] == 500
    client.get("/api/pricing/formulas")
    assert seen["with_detail"] is False


def test_formula_id_must_be_integer(monkeypatch):
    as_role(monkeypatch, "VIEWER")
    assert client.get("/api/pricing/formulas/L21-1").status_code == 422


def test_put_requires_if_match(monkeypatch):
    as_role(monkeypatch, "ANALYST")
    assert client.put("/api/pricing/formulas/7", json={"detalle": ENTRY}).status_code == 428


def test_put_never_changes_the_variant(monkeypatch):
    as_role(monkeypatch, "ANALYST")
    seen = {}
    monkeypatch.setattr(repo, "update_formula", lambda i, p, e, **k: seen.update(p) or {"id": i})
    r = client.put("/api/pricing/formulas/7", json={**BODY, "code": "OTRO"}, headers={"If-Match": '"0a"'})
    assert r.status_code == 200
    assert not {"code", "tono", "tipo_prod", "pvb_t"} & set(seen)


def test_duplicate_variant_maps_to_409(monkeypatch):
    as_role(monkeypatch, "ANALYST")

    def dup(p, **k):
        raise repo.Conflict("Ya existe la formula L21-1 · Clear · LAT.")

    monkeypatch.setattr(repo, "create_formula", dup)
    r = client.post("/api/pricing/formulas", json=BODY)
    assert r.status_code == 409 and "Ya existe" in r.json()["detail"]


# ── Contrato ─────────────────────────────────────────────────────────────────

def test_create_schema_strips_and_defaults():
    m = FormulaCreate(code="  L1 ", detalle={})
    assert (m.code, m.tono, m.tipo_prod, m.pvb_t) == ("L1", "", "", False)


def test_create_schema_rejects_blank_code_and_huge_detalle():
    with pytest.raises(ValidationError):
        FormulaCreate(code="   ", detalle={})
    with pytest.raises(ValidationError):
        FormulaCreate(code="L1", detalle={"x": "a" * (FORMULA_DETALLE_MAX + 1)})


# ── Repositorio (con conexion simulada) ──────────────────────────────────────

class FakeCursor:
    def __init__(self, results):
        self.results = list(results)   # lo que devuelve fetchone, en orden
        self.calls = []

    def execute(self, sql, *params):
        self.calls.append((" ".join(sql.split()), params))
        return self

    def fetchone(self):
        return self.results.pop(0) if self.results else None


def fake_connection(monkeypatch, cursor):
    conn = SimpleNamespace(cursor=lambda: cursor, committed=False)
    conn.commit = lambda: setattr(conn, "committed", True)

    @contextmanager
    def get_connection():
        yield conn

    monkeypatch.setattr(repo, "get_connection", get_connection)
    return conn


PREV = SimpleNamespace(Code="L21-1", Tono="Clear", TipoProd="LAT", PvbT=False, CostoTotal=300.0,
                       DetalleJson=json.dumps({"costoTotal": 300.0}), RowVer=bytes.fromhex("00ff"))
USER = {"email": "ana@agpglass.com", "role": "ANALYST"}


def test_update_with_stale_etag_is_conflict_and_writes_nothing(monkeypatch):
    cur = FakeCursor([PREV])
    conn = fake_connection(monkeypatch, cur)
    with pytest.raises(repo.Conflict):
        repo.update_formula(7, {"detalle": {}}, "0001", user=USER, ip=None)
    assert not any(sql.startswith("UPDATE") for sql, _ in cur.calls)
    assert conn.committed is False


def test_update_keeps_previous_version_in_audit(monkeypatch):
    cur = FakeCursor([PREV])
    conn = fake_connection(monkeypatch, cur)
    monkeypatch.setattr(repo, "get_formula", lambda i: {"id": i})
    repo.update_formula(7, {"costo_total": 337.0, "detalle": {"costoTotal": 337.0}}, "00ff", user=USER, ip=None)
    audit = [p for sql, p in cur.calls if "App_Finanzas_Pricing_Auditoria" in sql][0]
    detalle = json.loads(audit[-1])
    assert audit[2] == "FORMULA_ACTUALIZADA"
    assert detalle["anterior"] == {"costoTotal": 300.0} and detalle["costo_total_nuevo"] == 337.0
    assert detalle["variante"] == "L21-1 · Clear · LAT"
    assert conn.committed


def test_create_duplicate_variant_is_conflict(monkeypatch):
    cur = FakeCursor([(1,)])          # ya existe la variante
    fake_connection(monkeypatch, cur)
    with pytest.raises(repo.Conflict):
        repo.create_formula({**BODY}, user=USER, ip=None)
    assert not any(sql.startswith("INSERT") for sql, _ in cur.calls)


def test_create_checks_the_full_variant_key(monkeypatch):
    cur = FakeCursor([None, (42,)])   # no existe; INSERT devuelve el id 42
    fake_connection(monkeypatch, cur)
    monkeypatch.setattr(repo, "get_formula", lambda i: {"id": i})
    assert repo.create_formula({**BODY, "pvb_t": True}, user=USER, ip=None) == {"id": 42}
    _, params = cur.calls[0]
    assert params == ("L21-1", "Clear", "LAT", True)


def test_delete_is_logical_and_audited(monkeypatch):
    cur = FakeCursor([SimpleNamespace(Code="L21-1", Tono="Clear", TipoProd="LAT", PvbT=True)])
    fake_connection(monkeypatch, cur)
    repo.delete_formula(7, user=USER, ip=None)
    sql, _ = cur.calls[0]
    assert sql.startswith("UPDATE") and "Eliminada = 1" in sql and "DELETE" not in sql
    audit = [p for s, p in cur.calls if "Auditoria" in s][0]
    assert json.loads(audit[-1])["variante"] == "L21-1 · Clear · LAT · PVB-T"


# ── Generador del SQL de carga ───────────────────────────────────────────────

def test_sql_generator_keeps_variants_rounds_columns_and_exact_detail():
    viejo = {**ENTRY, "savedAt": "1/8/2026, 9:00:00 a. m.", "costoTotal": 1.0}
    nuevo = {**ENTRY, "savedAt": "2/8/2026, 9:00:00 a. m.", "nombre": "Parabrisas O'Neil"}
    items = [viejo, {**ENTRY, "tono": "Gray Light"}, nuevo]
    rows, reemplazadas, errores = f2s.build_rows(items)
    assert errores == [] and len(rows) == 2 and len(reemplazadas) == 1
    clear = next(r for r in rows if r["tono"] == "Clear")
    assert clear["costo_total"] == 337.1235              # columna redondeada a su escala
    assert clear["detalle"]["costoTotal"] == 337.123456  # valor exacto en el detalle
    sql = f2s.render_sql(rows, "formula_library.json")
    assert "O''Neil" in sql                            # comilla simple escapada
    assert sql.count("'") % 2 == 0                        # comillas balanceadas (escapadas)
    assert "WHERE NOT EXISTS" in sql and "DELETE" not in sql.upper().replace("ELIMINADA", "")


def test_sql_generator_reports_invalid_entries():
    rows, _, errores = f2s.build_rows([{**ENTRY, "rechPct": 5}])
    assert rows == [] and errores and errores[0].startswith("L21-1")
