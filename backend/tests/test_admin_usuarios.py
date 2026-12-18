"""Proteccion del ultimo admin, auto-degradacion, validaciones y endpoints de Usuarios y roles."""
import pytest
from fastapi.testclient import TestClient

from app.api.routes import admin_routes
from app.core import access_control as ac
from app.main import app
from app.services import user_repository as users
from app.services.pricing_repository import Conflict

client = TestClient(app)
ADMIN = {"rol": "ADMIN", "activo": True, "puede_aprobar": False}


# ── Reglas puras ─────────────────────────────────────────────

def check(actor="yo@agpglass.com", target="otro@agpglass.com", current=ADMIN, rol="ADMIN", activo=True, admins=2):
    users.check_change_allowed(actor=actor, target=target, current=current, nuevo_rol=rol,
                               nuevo_activo=activo, admins_activos=admins)


@pytest.mark.parametrize("rol,activo", [("ANALYST", True), ("VIEWER", True), ("ADMIN", False)])
def test_no_se_puede_degradar_ni_desactivar_al_ultimo_admin(rol, activo):
    with pytest.raises(Conflict):
        check(rol=rol, activo=activo, admins=1)


@pytest.mark.parametrize("rol,activo", [("ANALYST", True), ("ADMIN", False)])
def test_con_otro_admin_activo_si_se_puede(rol, activo):
    check(rol=rol, activo=activo, admins=2)


@pytest.mark.parametrize("rol,activo", [("ANALYST", True), ("VIEWER", True), ("ADMIN", False)])
def test_un_admin_no_puede_quitarse_su_propio_admin(rol, activo):
    with pytest.raises(users.Forbidden):
        check(actor="Yo@agpglass.com", target="yo@agpglass.com", rol=rol, activo=activo, admins=5)


def test_admin_puede_cambiar_su_propio_puede_aprobar():
    check(actor="yo@agpglass.com", target="yo@agpglass.com", rol="ADMIN", activo=True, admins=1)


def test_reglas_no_aplican_a_quien_no_era_admin_activo():
    check(current={"rol": "ANALYST", "activo": True}, rol="VIEWER", admins=0)
    check(current={"rol": "ADMIN", "activo": False}, rol="VIEWER", admins=0)


@pytest.mark.parametrize("email,ok", [
    ("ana@agpglass.com", True), ("Ana.Maria+x@agpglass.com", True), ("o'neil@agp.co", True),
    ("sin-arroba", False), ("a@b", False), ("a b@agpglass.com", False), ("a@@agpglass.com", False),
    ("", False), ("x" * 250 + "@agpglass.com", False),
])
def test_formato_de_correo(email, ok):
    assert users.valid_email(email) is ok


# ── Endpoints ────────────────────────────────────────────────

def as_role(monkeypatch, role, email="yo@agpglass.com"):
    monkeypatch.setattr(admin_routes, "get_current_user",
                        lambda request: {"email": email, "role": role, "role_source": "tabla"})


@pytest.mark.parametrize("method,url,body", [
    ("get", "/api/admin/usuarios", None),
    ("post", "/api/admin/usuarios", {"email": "n@agpglass.com", "rol": "VIEWER"}),
    ("patch", "/api/admin/usuarios/n@agpglass.com", {"rol": "ADMIN"}),
    ("get", "/api/admin/usuarios/n@agpglass.com/historial", None),
])
@pytest.mark.parametrize("role", ["ANALYST", "VIEWER"])
def test_solo_admin(monkeypatch, method, url, body, role):
    as_role(monkeypatch, role)
    kwargs = {"json": body} if body else {}
    assert getattr(client, method)(url, **kwargs).status_code == 403


def test_no_hay_borrado_fisico(monkeypatch):
    as_role(monkeypatch, "ADMIN")
    assert client.delete("/api/admin/usuarios/n@agpglass.com").status_code == 405


def test_alta_normaliza_y_valida(monkeypatch):
    as_role(monkeypatch, "ADMIN")
    got = {}
    monkeypatch.setattr(users, "create_user",
                        lambda e, r, p, actor, nombres: got.update(email=e, rol=r, actor=actor) or {"email": e})
    r = client.post("/api/admin/usuarios", json={"email": " Nuevo@AGPglass.com ", "rol": "ANALYST"})
    assert r.status_code == 201 and got == {"email": "nuevo@agpglass.com", "rol": "ANALYST", "actor": "yo@agpglass.com"}
    assert client.post("/api/admin/usuarios", json={"email": "no-es-correo", "rol": "VIEWER"}).status_code == 422
    assert client.post("/api/admin/usuarios", json={"email": "a@agpglass.com", "rol": "SUPER"}).status_code == 422


def test_cambio_invalida_cache(monkeypatch):
    as_role(monkeypatch, "ADMIN")
    ac._cache["n@agpglass.com"] = (10**12, {"rol": "VIEWER", "activo": True})
    monkeypatch.setattr(users, "update_user", lambda e, **k: {"email": e, **k})
    r = client.patch("/api/admin/usuarios/n@agpglass.com", json={"rol": "ANALYST"})
    assert r.status_code == 200 and "n@agpglass.com" not in ac._cache


def test_ultimo_admin_es_409_y_auto_degradacion_403(monkeypatch):
    as_role(monkeypatch, "ADMIN")

    def last(*a, **k):
        raise Conflict("ultimo ADMIN")

    monkeypatch.setattr(users, "update_user", last)
    assert client.patch("/api/admin/usuarios/n@agpglass.com", json={"activo": False}).status_code == 409

    def self_(*a, **k):
        raise users.Forbidden("propio")

    monkeypatch.setattr(users, "update_user", self_)
    assert client.patch("/api/admin/usuarios/yo@agpglass.com", json={"rol": "VIEWER"}).status_code == 403


def test_patch_vacio_y_correo_invalido(monkeypatch):
    as_role(monkeypatch, "ADMIN")
    assert client.patch("/api/admin/usuarios/n@agpglass.com", json={}).status_code == 422
    assert client.patch("/api/admin/usuarios/no-es-correo", json={"rol": "VIEWER"}).status_code == 422


def test_listado_marca_break_glass(monkeypatch):
    as_role(monkeypatch, "ADMIN")
    monkeypatch.setattr(users, "list_users", lambda q: [{"email": "jefe@agpglass.com"}, {"email": "b@agpglass.com"}])
    monkeypatch.setattr(admin_routes, "break_glass_admins", lambda: {"jefe@agpglass.com"})
    body = client.get("/api/admin/usuarios").json()
    assert body["break_glass"] == ["jefe@agpglass.com"]
    assert [u["break_glass"] for u in body["data"]] == [True, False]


def test_me(monkeypatch):
    as_role(monkeypatch, "VIEWER", email="v@agpglass.com")
    monkeypatch.setattr(users, "is_active_approver", lambda e, cur=None: False)
    d = client.get("/api/me").json()["data"]
    assert d["rol"] == "VIEWER" and d["puede_aprobar"] is False
