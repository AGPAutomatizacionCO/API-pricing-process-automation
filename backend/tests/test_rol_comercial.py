"""Rol COMERCIAL (IT, 2026-12-18): un comercial ve solo las cotizaciones de las que es Jefe de Proyecto, y sin costos.
Datos ficticios."""
import pytest
from fastapi.testclient import TestClient

from app.api.routes import admin_routes, approval_routes, pricing_routes
from app.main import app
from app.services import approval_repository
from app.services import pricing_repository as repo
from app.services import responsables as rs
from app.services import user_repository as users
from app.services.pricing_repository import Conflict

client = TestClient(app)
LAURA = "laura@agpglass.com"
CLAVES_LAURA = {"laura gomez", "l. gomez"}


def cot(codigo, pm, **extra):
    return {"codigo": codigo, "pm": pm, "cliente": "Cliente Demo", "estado": "abierta", "aprobacion": None, **extra}


# ── Normalizacion del nombre ─────────────────────────────────

@pytest.mark.parametrize("escrito", ["Laura Gómez", "laura gomez", "  LAURA   GÓMEZ ", "Laura\tGomez", "LAURA GÓMEZ"])
def test_misma_clave_sin_tildes_mayusculas_ni_espacios(escrito):
    assert rs.clave_nombre(escrito) == "laura gomez"


@pytest.mark.parametrize("valor", [None, "", "   ", 5])
def test_clave_vacia(valor):
    assert rs.clave_nombre(valor) == ""


def test_n_con_tilde_y_nombres_distintos():
    assert rs.clave_nombre("Iván Muñoz") == "ivan munoz"
    assert rs.clave_nombre("Laura Gómez") != rs.clave_nombre("Laura Gómez Ruiz")


# ── Filtro y recorte ─────────────────────────────────────────

def test_filtra_solo_las_suyas():
    data = [cot("C1", "Laura Gómez"), cot("C2", "L. GOMEZ"), cot("C3", "Andrés Ruiz"), cot("C4", None), cot("C5", "")]
    assert [c["codigo"] for c in rs.filtrar(data, CLAVES_LAURA)] == ["C1", "C2"]
    assert rs.filtrar(data, set()) == []


APROBADA = {"estado": "aprobada", "huella_precios": "h1", "precio_min": 100.0, "precio_target": 120.0}
SNAP = {"savedAt": "2026-12-01T10:00:00Z", "pieces_pricing": [{"costoFull": 50}], "budget": {"costo": 1},
        "documento_precio": {"huella": "h1", "filas": [{"min": 100}]}}


def test_cotizacion_para_comercial_sin_costos():
    out = rs.para_comercial(cot("C1", "Laura Gómez", snapshot=SNAP, aprobacion=APROBADA, piezas=[{"part_no": "PN"}]))
    assert out["snapshot"] == {"savedAt": SNAP["savedAt"], "documento_precio": SNAP["documento_precio"]}
    assert out["piezas"] == [{"part_no": "PN"}] and out["codigo"] == "C1"


@pytest.mark.parametrize("aprobacion", [None, {**APROBADA, "estado": "pendiente"}, {**APROBADA, "estado": "rechazada"},
                                        {**APROBADA, "huella_precios": "otra"}, {**APROBADA, "huella_precios": None}])
def test_documento_del_pdf_solo_si_esta_aprobada_con_los_mismos_precios(aprobacion):
    out = rs.para_comercial(cot("C1", "Laura Gómez", snapshot=SNAP, aprobacion=aprobacion))
    assert out["snapshot"] == {"savedAt": SNAP["savedAt"]}


def test_historial_para_comercial_sin_costo_margen_ni_snapshot():
    a = {"id_publico": "x", "estado": "aprobada", "solicitante": "ana@agpglass.com", "comentario": "ok",
         "precio_min": 1.0, "precio_target": 2.0, "costo_total": 9.0, "margen_pct": 0.3, "snapshot": {"a": 1},
         "escenario": "SC1", "huella_precios": "h"}
    out = rs.aprobacion_para_comercial(a)
    assert not {"costo_total", "margen_pct", "snapshot", "escenario", "huella_precios"} & set(out)
    assert out["precio_min"] == 1.0 and out["comentario"] == "ok"


# ── Reglas de Usuarios y roles ───────────────────────────────

def test_comercial_no_puede_aprobar_y_necesita_un_nombre_al_crearlo():
    with pytest.raises(Conflict, match="no puede aprobar"):
        users.check_comercial("COMERCIAL", True)
    with pytest.raises(Conflict, match="al menos un nombre"):
        users.check_comercial("COMERCIAL", False, 0)
    users.check_comercial("COMERCIAL", False, 1)
    users.check_comercial("VIEWER", True, 0)   # las reglas son solo del rol COMERCIAL


def test_nombres_sin_correo_agrupa_por_clave_y_omite_los_vinculados():
    filas = [{"pm": "Mónica Herrera", "codigo": "C1", "cliente": "A"}, {"pm": "monica  herrera", "codigo": "C2", "cliente": "B"},
             {"pm": "Laura Gómez", "codigo": "C3", "cliente": "C"}, {"pm": "Pedro Salas", "codigo": "C4", "cliente": "D"},
             {"pm": "  ", "codigo": "C5", "cliente": "E"}]
    out = users.agrupar_sin_correo(filas, {"laura gomez"})
    assert [(g["nombre"], g["cotizaciones"]) for g in out] == [("Mónica Herrera", 2), ("Pedro Salas", 1)]
    assert out[0]["ejemplos"] == [{"codigo": "C1", "cliente": "A"}, {"codigo": "C2", "cliente": "B"}]


# ── Endpoints ────────────────────────────────────────────────

def as_user(monkeypatch, role, email=LAURA):
    u = lambda request: {"email": email, "role": role, "role_source": "tabla"}  # noqa: E731
    for mod in (pricing_routes, approval_routes, admin_routes):
        monkeypatch.setattr(mod, "get_current_user", u)
    monkeypatch.setattr(users, "claves_de", lambda e: CLAVES_LAURA if e == LAURA else set())


def test_lista_del_comercial_sale_filtrada_y_nunca_de_la_lista_general(monkeypatch):
    as_user(monkeypatch, "COMERCIAL")
    got = {}
    monkeypatch.setattr(repo, "list_cotizaciones", lambda **k: pytest.fail("un comercial no usa la lista general"))
    monkeypatch.setattr(repo, "list_cotizaciones_de",
                        lambda claves, **k: got.update(claves=claves, **k) or [cot("C1", "Laura Gómez")])
    r = client.get("/api/pricing/cotizaciones?estado=abierta&limit=10&offset=0")
    assert r.status_code == 200 and [c["codigo"] for c in r.json()["data"]] == ["C1"]
    assert got["claves"] == CLAVES_LAURA and got["estado"] == "abierta"


def test_cotizacion_ajena_es_404_y_la_suya_llega_sin_costos(monkeypatch):
    as_user(monkeypatch, "COMERCIAL")
    data = {"C1": cot("C1", "Laura Gómez", snapshot=SNAP, aprobacion=APROBADA, etag="e"),
            "C3": cot("C3", "Andrés Ruiz", snapshot=SNAP, aprobacion=APROBADA, etag="e")}
    monkeypatch.setattr(repo, "get_cotizacion", lambda c: dict(data[c]))
    assert client.get("/api/pricing/cotizaciones/C3").status_code == 404
    r = client.get("/api/pricing/cotizaciones/C1")
    assert r.status_code == 200
    assert set(r.json()["data"]["snapshot"]) == {"savedAt", "documento_precio"}
    assert "pieces_pricing" not in r.text and "budget" not in r.text


def test_otros_roles_reciben_la_cotizacion_completa(monkeypatch):
    as_user(monkeypatch, "VIEWER", "ana@agpglass.com")
    monkeypatch.setattr(repo, "get_cotizacion", lambda c: cot("C3", "Andrés Ruiz", snapshot=SNAP, etag="e"))
    assert "pieces_pricing" in client.get("/api/pricing/cotizaciones/C3").json()["data"]["snapshot"]


def test_historial_de_aprobaciones_solo_de_las_suyas(monkeypatch):
    as_user(monkeypatch, "COMERCIAL")
    monkeypatch.setattr(repo, "pm_de", lambda c: {"C1": "laura gómez", "C3": "Andrés Ruiz"}[c])
    monkeypatch.setattr(approval_repository, "list_aprobaciones_cotizacion",
                        lambda c: [{"estado": "aprobada", "costo_total": 9.0, "snapshot": {}, "precio_min": 1.0}])
    assert client.get("/api/pricing/cotizaciones/C3/aprobaciones").status_code == 404
    r = client.get("/api/pricing/cotizaciones/C1/aprobaciones")
    assert r.status_code == 200 and r.json()["data"] == [{"estado": "aprobada", "precio_min": 1.0}]


@pytest.mark.parametrize("method,url,body", [
    ("post", "/api/pricing/cotizaciones", {"codigo": "COT-1", "fecha": "2026-10-02", "snapshot": {}}),
    ("put", "/api/pricing/cotizaciones/C1", {"fecha": "2026-10-02", "snapshot": {}}),
    ("patch", "/api/pricing/cotizaciones/C1/estado", {"estado": "archivada"}),
    ("get", "/api/pricing/formulas", None),
    ("get", "/api/pricing/responsables/claves", None),
    ("get", "/api/pricing/aprobadores", None),
    ("get", "/api/pricing/aprobaciones/pendientes", None),
    ("get", "/api/pricing/aprobaciones/11111111-2222-3333-4444-555555555555", None),
    ("post", "/api/pricing/cotizaciones/C1/aprobacion", {}),
    ("get", "/api/admin/usuarios", None),
    ("get", "/api/admin/nombres-sin-correo", None),
])
def test_lo_que_un_comercial_no_puede_hacer(monkeypatch, method, url, body):
    as_user(monkeypatch, "COMERCIAL")
    kwargs = {"json": body} if body is not None else {}
    if method == "put":
        kwargs["headers"] = {"If-Match": '"x"'}
    assert getattr(client, method)(url, **kwargs).status_code == 403


def test_me_responde_al_comercial(monkeypatch):
    as_user(monkeypatch, "COMERCIAL")
    monkeypatch.setattr(users, "is_active_approver", lambda e: False)
    r = client.get("/api/me")
    assert r.status_code == 200 and r.json()["data"]["rol"] == "COMERCIAL"


@pytest.mark.parametrize("role", ["ANALYST", "VIEWER", "COMERCIAL"])
def test_nombres_solo_los_gestiona_un_admin(monkeypatch, role):
    as_user(monkeypatch, role)
    assert client.post(f"/api/admin/usuarios/{LAURA}/nombres", json={"nombre": "Laura"}).status_code == 403
    assert client.delete(f"/api/admin/usuarios/{LAURA}/nombres?nombre=Laura").status_code == 403


def test_admin_agrega_y_quita_nombres(monkeypatch):
    as_user(monkeypatch, "ADMIN", "admin@agpglass.com")
    calls = []
    monkeypatch.setattr(users, "add_nombre", lambda e, n, actor: calls.append(("add", e, n, actor)) or {"email": e})
    monkeypatch.setattr(users, "remove_nombre", lambda e, n, actor: calls.append(("del", e, n, actor)) or {"email": e})
    assert client.post("/api/admin/usuarios/Laura@AGPglass.com/nombres", json={"nombre": "Laura Gómez"}).status_code == 201
    assert client.delete("/api/admin/usuarios/laura@agpglass.com/nombres", params={"nombre": "Laura Gómez"}).status_code == 200
    assert calls == [("add", LAURA, "Laura Gómez", "admin@agpglass.com"), ("del", LAURA, "Laura Gómez", "admin@agpglass.com")]


def test_alta_de_comercial_lleva_sus_nombres(monkeypatch):
    as_user(monkeypatch, "ADMIN", "admin@agpglass.com")
    got = {}
    monkeypatch.setattr(users, "create_user",
                        lambda e, r, p, actor, nombres: got.update(rol=r, nombres=nombres) or {"email": e})
    r = client.post("/api/admin/usuarios", json={"email": LAURA, "rol": "COMERCIAL", "nombres": ["Laura Gómez", "L. Gómez"]})
    assert r.status_code == 201 and got == {"rol": "COMERCIAL", "nombres": ["Laura Gómez", "L. Gómez"]}


def test_claves_para_el_aviso_del_brief_sin_correos(monkeypatch):
    as_user(monkeypatch, "ANALYST", "ana@agpglass.com")
    monkeypatch.setattr(users, "todas_las_claves", lambda: {"laura gomez", "andres ruiz"})
    r = client.get("/api/pricing/responsables/claves")
    assert r.status_code == 200 and r.json()["data"] == ["andres ruiz", "laura gomez"]
