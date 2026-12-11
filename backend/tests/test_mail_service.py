import logging
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.services import mail_service as ms

SECRET = "super-secreto-que-no-debe-salir"
TOKEN = "eyJ-token-que-no-debe-salir"


class FakeResponse:
    def __init__(self, status, headers=None, body=None):
        self.status_code = status
        self.headers = headers or {}
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("sin body")
        return self._body


@pytest.fixture
def configured(monkeypatch):
    settings = Settings(_env_file=None, graph_tenant_id="tenant", graph_client_id="client",
                        graph_client_secret=SECRET, mail_sender="atcol@agpglass.com")
    monkeypatch.setattr(ms, "get_settings", lambda: settings)
    monkeypatch.setattr(ms, "_get_credential", lambda: SimpleNamespace(get_token=lambda scope: SimpleNamespace(token=TOKEN)))
    sleeps = []
    monkeypatch.setattr(ms, "_sleep", sleeps.append)
    return sleeps


def responder(monkeypatch, *responses):
    calls = []
    queue = list(responses)

    def fake_post(url, json, headers, timeout):
        calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        return queue.pop(0)

    monkeypatch.setattr(ms, "_post", fake_post)
    return calls


def test_202_ok_payload_and_endpoint(monkeypatch, configured):
    calls = responder(monkeypatch, FakeResponse(202, {"request-id": "rid-1"}))
    result = ms.send_mail(["a@agpglass.com"], "Asunto", "<p>hola</p>", cc=["b@agpglass.com"])

    assert result.status_code == 202 and result.request_id == "rid-1"
    call = calls[0]
    assert call["url"] == "https://graph.microsoft.com/v1.0/users/atcol@agpglass.com/sendMail"
    assert call["timeout"] == 30
    assert call["headers"]["Authorization"] == f"Bearer {TOKEN}"
    msg = call["json"]["message"]
    assert call["json"]["saveToSentItems"] is True
    assert msg["body"] == {"contentType": "HTML", "content": "<p>hola</p>"}
    assert msg["toRecipients"] == [{"emailAddress": {"address": "a@agpglass.com"}}]
    assert msg["ccRecipients"] == [{"emailAddress": {"address": "b@agpglass.com"}}]
    assert "attachments" not in msg


def test_429_respeta_retry_after_y_reintenta(monkeypatch, configured):
    calls = responder(monkeypatch, FakeResponse(429, {"Retry-After": "5"}), FakeResponse(202))
    assert ms.send_mail(["a@agpglass.com"], "s", "b").status_code == 202
    assert len(calls) == 2
    assert configured == [5.0]
    # el mismo client-request-id en todos los intentos
    assert calls[0]["headers"]["client-request-id"] == calls[1]["headers"]["client-request-id"]


def test_503_sin_retry_after_usa_backoff_y_se_rinde(monkeypatch, configured):
    calls = responder(monkeypatch, *[FakeResponse(503) for _ in range(4)])
    with pytest.raises(ms.MailError) as exc:
        ms.send_mail(["a@agpglass.com"], "s", "b")
    assert exc.value.status_code == 503
    assert len(calls) == 4  # 1 intento + 3 reintentos
    assert configured == [2, 4, 8]


@pytest.mark.parametrize("status,error_cls,texto", [
    (401, ms.MailAuthError, "GRAPH_CLIENT_SECRET"),
    (403, ms.MailForbidden, "consentimiento"),
    (404, ms.MailSenderNotFound, "MAIL_SENDER"),
])
def test_errores_claros(monkeypatch, configured, status, error_cls, texto):
    responder(monkeypatch, FakeResponse(status, {"request-id": "rid"}, {"error": {"code": "ErrorX"}}))
    with pytest.raises(error_cls) as exc:
        ms.send_mail(["a@agpglass.com"], "s", "b")
    assert texto in str(exc.value)
    assert exc.value.request_id == "rid"


def test_faltan_variables(monkeypatch):
    monkeypatch.setattr(ms, "get_settings", lambda: Settings(_env_file=None, graph_tenant_id="t"))
    assert ms.missing_settings() == ["GRAPH_CLIENT_ID", "GRAPH_CLIENT_SECRET", "MAIL_SENDER"]
    with pytest.raises(ms.MailNotConfigured):
        ms.send_mail(["a@agpglass.com"], "s", "b")


def test_arranque_sin_variables_solo_avisa(monkeypatch, caplog):
    monkeypatch.setattr(ms, "get_settings", lambda: Settings(_env_file=None))
    with caplog.at_level(logging.WARNING, logger="pricing.mail"):
        assert ms.check_configuration_at_startup() is False
    assert "GRAPH_TENANT_ID" in caplog.text


def test_adjuntos_que_exceden_el_limite(monkeypatch, configured):
    calls = responder(monkeypatch)
    big = [{"name": "a.xlsx", "content": b"x" * (ms.MAX_ATTACHMENTS_BYTES + 1)}]
    with pytest.raises(ms.MailAttachmentsTooLarge):
        ms.send_mail(["a@agpglass.com"], "s", "b", attachments=big)
    assert calls == []


def test_adjunto_en_base64(monkeypatch, configured):
    calls = responder(monkeypatch, FakeResponse(202))
    ms.send_mail(["a@agpglass.com"], "s", "b", attachments=[
        {"name": "p.xlsx", "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "content": b"hola"}])
    att = calls[0]["json"]["message"]["attachments"][0]
    assert att["@odata.type"] == "#microsoft.graph.fileAttachment"
    assert att["contentBytes"] == "aG9sYQ=="


def test_logs_sin_secreto_token_ni_cuerpo(monkeypatch, configured, caplog):
    responder(monkeypatch, FakeResponse(403, {"request-id": "rid"}, {"error": {"code": "ErrorAccessDenied"}}))
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ms.MailForbidden):
            ms.send_mail(["a@agpglass.com"], "Asunto visible", "<p>CUERPO-PRIVADO</p>")
    assert "Asunto visible" in caplog.text and "rid" in caplog.text
    for prohibido in (SECRET, TOKEN, "CUERPO-PRIVADO"):
        assert prohibido not in caplog.text


def test_fallo_de_token_no_expone_detalle(monkeypatch, configured, caplog):
    def boom(scope):
        raise RuntimeError(f"AADSTS7000215 invalid secret {SECRET}")

    monkeypatch.setattr(ms, "_get_credential", lambda: SimpleNamespace(get_token=boom))
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ms.MailAuthError) as exc:
            ms.send_mail(["a@agpglass.com"], "s", "b")
    assert SECRET not in caplog.text and SECRET not in str(exc.value)


def test_no_usa_variables_azure(monkeypatch):
    monkeypatch.setenv("AZURE_CLIENT_ID", "no-debe-usarse")
    settings = Settings(_env_file=None, graph_tenant_id="t", graph_client_id="c",
                        graph_client_secret="s", mail_sender="atcol@agpglass.com")
    monkeypatch.setattr(ms, "get_settings", lambda: settings)
    ms._reset_credential()
    try:
        cred = ms._get_credential()
        assert type(cred).__name__ == "ClientSecretCredential"
        assert cred._client_id == "c"
    finally:
        ms._reset_credential()


def test_dominios_permitidos():
    addrs = ms.normalize_addresses("A@agpglass.com; b@gmail.com,a@agpglass.com")
    assert addrs == ["a@agpglass.com", "b@gmail.com"]
    assert ms.disallowed_recipients(addrs + ["sin-arroba"], ["agpglass.com"]) == ["b@gmail.com", "sin-arroba"]
