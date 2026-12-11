import base64
import json

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.core import easy_auth
from app.core.config import Settings


def make_request(headers: dict[str, str] | None = None) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "method": "GET", "path": "/api/x", "headers": raw})


def principal(email: str) -> str:
    body = {"claims": [{"typ": "preferred_username", "val": email}, {"typ": "name", "val": "Ana"}]}
    return base64.b64encode(json.dumps(body).encode()).decode()


@pytest.fixture
def settings(monkeypatch):
    def use(**kw):
        s = Settings(_env_file=None, **kw)
        monkeypatch.setattr(easy_auth, "get_settings", lambda: s)
        return s
    monkeypatch.delenv("WEBSITE_SITE_NAME", raising=False)
    return use


def test_easy_auth_sin_header_es_401_aunque_app_env_sea_local(settings):
    # APP_ENV por defecto es 'local': antes caia al usuario local sin login.
    settings(easy_auth_enabled=True, app_env="local", local_auth_enabled=True)
    with pytest.raises(HTTPException) as exc:
        easy_auth.get_authenticated_user(make_request())
    assert exc.value.status_code == 401


def test_easy_auth_con_header_devuelve_usuario(settings):
    settings(easy_auth_enabled=True)
    user = easy_auth.get_authenticated_user(make_request({"x-ms-client-principal": principal("Ana@agpglass.com")}))
    assert user["email"] == "ana@agpglass.com" and user["auth_provider"] == "azure_easy_auth"


def test_header_ignorado_si_easy_auth_apagado(settings):
    settings(easy_auth_enabled=False, app_env="production")
    with pytest.raises(HTTPException) as exc:
        easy_auth.get_authenticated_user(make_request({"x-ms-client-principal": principal("admin@agpglass.com")}))
    assert exc.value.status_code == 401


def test_usuario_local_solo_fuera_de_app_service(settings, monkeypatch):
    settings(easy_auth_enabled=False, app_env="local", local_auth_enabled=True)
    assert easy_auth.get_authenticated_user(make_request())["auth_provider"] == "local_dev"

    monkeypatch.setenv("WEBSITE_SITE_NAME", "pricing-process-automation")
    with pytest.raises(HTTPException) as exc:
        easy_auth.get_authenticated_user(make_request())
    assert exc.value.status_code == 401
