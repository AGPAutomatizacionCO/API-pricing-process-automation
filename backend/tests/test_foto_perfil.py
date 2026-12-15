"""Foto de perfil (GET /api/me/foto): con foto, sin foto, sin permiso de Graph y sin configuracion."""
import pytest
import requests
from fastapi.testclient import TestClient

from app.api.routes import admin_routes
from app.main import app
from app.services import mail_service
from app.services import profile_photo as pp

client = TestClient(app)
JPG = b"\xff\xd8\xff\xe0fake-jpeg"


class Resp:
    def __init__(self, status, content=b"", tipo="image/jpeg"):
        self.status_code, self.content = status, content
        self.headers = {"Content-Type": tipo, "request-id": "rid"}


@pytest.fixture
def graph(monkeypatch):
    """Graph simulado: cola de respuestas, registro de URLs pedidas y reloj controlable."""
    pp._reset()
    state = {"t": 1000.0, "respuestas": [], "urls": []}
    monkeypatch.setattr(pp, "_graph_configurado", lambda: True)
    monkeypatch.setattr(mail_service, "_access_token", lambda: "tok")
    monkeypatch.setattr(pp, "_now", lambda: state["t"])

    def fake_get(url, headers=None, timeout=None):
        assert headers == {"Authorization": "Bearer tok"}
        state["urls"].append(url)
        r = state["respuestas"].pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(pp, "_get", fake_get)
    yield state
    pp._reset()


def test_con_foto_96_se_entrega_y_queda_en_cache(graph):
    graph["respuestas"] = [Resp(200, JPG)]
    f = pp.foto_de("Ana@AGPglass.com")
    assert f.contenido == JPG and f.tipo == "image/jpeg"
    assert graph["urls"] == ["https://graph.microsoft.com/v1.0/users/ana@agpglass.com/photos/96x96/$value"]
    assert pp.foto_de("ana@agpglass.com") == f and len(graph["urls"]) == 1   # cache


def test_sin_tamano_96_usa_la_foto_original(graph):
    graph["respuestas"] = [Resp(404), Resp(200, JPG, "image/png")]
    assert pp.foto_de("ana@agpglass.com").tipo == "image/png"
    assert graph["urls"][1].endswith("/users/ana@agpglass.com/photo/$value")


def test_sin_foto_es_none_y_se_cachea(graph):
    graph["respuestas"] = [Resp(404), Resp(404)]
    assert pp.foto_de("ana@agpglass.com") is None
    assert pp.foto_de("ana@agpglass.com") is None and len(graph["urls"]) == 2
    graph["t"] += pp.TTL_SIN_FOTO + 1
    graph["respuestas"] = [Resp(200, JPG)]
    assert pp.foto_de("ana@agpglass.com") is not None   # vencio: vuelve a consultar


def test_sin_permiso_no_falla_no_insiste_y_se_activa_solo_al_otorgarlo(graph, caplog):
    graph["respuestas"] = [Resp(403)]
    assert pp.foto_de("ana@agpglass.com") is None
    assert "ProfilePhoto.Read.All" in caplog.text
    # Durante la hora no se consulta Graph para nadie.
    assert pp.foto_de("otro@agpglass.com") is None and len(graph["urls"]) == 1
    # IT otorga el permiso: al vencer la hora, la foto aparece sin desplegar nada.
    graph["t"] += pp.TTL_SIN_PERMISO + 1
    graph["respuestas"] = [Resp(200, JPG)]
    assert pp.foto_de("ana@agpglass.com").contenido == JPG


@pytest.mark.parametrize("resp", [Resp(200, b"<svg/>", "image/svg+xml"), Resp(200, b"", "image/jpeg"),
                                  Resp(200, b"x" * (pp.MAX_BYTES + 1), "image/jpeg")])
def test_tipo_o_tamano_no_permitido_es_sin_foto(graph, resp):
    graph["respuestas"] = [resp]
    assert pp.foto_de("ana@agpglass.com") is None


def test_graph_caido_o_token_fallido_es_sin_foto(graph, monkeypatch):
    graph["respuestas"] = [requests.ConnectionError("x")]
    assert pp.foto_de("ana@agpglass.com") is None
    pp._reset()

    def falla():
        raise mail_service.MailAuthError("x")

    monkeypatch.setattr(mail_service, "_access_token", falla)
    assert pp.foto_de("b@agpglass.com") is None


def test_sin_configuracion_o_sin_correo_no_consulta(monkeypatch):
    pp._reset()
    monkeypatch.setattr(pp, "_get", lambda *a, **k: pytest.fail("no debe consultar Graph"))
    monkeypatch.setattr(pp, "_graph_configurado", lambda: False)
    assert pp.foto_de("ana@agpglass.com") is None
    monkeypatch.setattr(pp, "_graph_configurado", lambda: True)
    assert pp.foto_de("") is None and pp.foto_de(None) is None and pp.foto_de("sin-arroba") is None


def _as(monkeypatch, email="yo@agpglass.com"):
    monkeypatch.setattr(admin_routes, "get_current_user",
                        lambda request: {"email": email, "role": "VIEWER", "role_source": "tabla"})


def test_ruta_devuelve_la_foto_del_usuario_con_sesion(monkeypatch):
    _as(monkeypatch)
    pedido = []
    monkeypatch.setattr(pp, "foto_de", lambda e: pedido.append(e) or pp.Foto(JPG, "image/jpeg"))
    r = client.get("/api/me/foto")
    assert r.status_code == 200 and r.content == JPG
    assert r.headers["content-type"] == "image/jpeg"
    assert "no-store" in r.headers["cache-control"]   # politica general de /api; la cache vive en el servidor
    assert r.headers["x-content-type-options"] == "nosniff"
    assert pedido == ["yo@agpglass.com"]


def test_ruta_sin_foto_es_204(monkeypatch):
    _as(monkeypatch)
    monkeypatch.setattr(pp, "foto_de", lambda e: None)
    r = client.get("/api/me/foto")
    assert r.status_code == 204 and r.content == b""


def test_ruta_no_acepta_el_correo_de_otro(monkeypatch):
    _as(monkeypatch)
    pedido = []
    monkeypatch.setattr(pp, "foto_de", lambda e: pedido.append(e))
    client.get("/api/me/foto", params={"email": "jefe@agpglass.com"})
    assert pedido == ["yo@agpglass.com"]
