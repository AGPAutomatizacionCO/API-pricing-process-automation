from datetime import date, datetime, timedelta, timezone

import pytest

from app.services import approval_repository as repo
from app.services import email_templates as tpl
from app.services import mail_service as ms
from app.services import mail_worker as mw

COT = timezone(timedelta(hours=-5))
CFG = {
    "Correo.EnvioHabilitado": "1",
    "Correo.DominiosPermitidos": "agpglass.com",
    "Correo.Resumen.Hora": "07:00",
    "Correo.Resumen.DiasHabiles": "1,2,3,4,5",
    "Correo.Resumen.ExcluirFestivos": "0",
    "App.UrlBase": "https://pricing.example",
}


@pytest.mark.parametrize("local,esperado", [
    (datetime(2026, 12, 14, 6, 59, tzinfo=COT), False),   # lunes antes de la hora
    (datetime(2026, 12, 14, 7, 0, tzinfo=COT), True),     # lunes 7:00
    (datetime(2026, 12, 14, 10, 30, tzinfo=COT), True),   # dentro de la ventana
    (datetime(2026, 12, 14, 11, 0, tzinfo=COT), False),   # fuera de la ventana
    (datetime(2026, 12, 12, 7, 5, tzinfo=COT), False),    # sabado
    (datetime(2026, 12, 13, 7, 5, tzinfo=COT), False),    # domingo
])
def test_resumen_solo_dias_habiles_a_las_7(local, esperado):
    assert mw.resumen_debe_encolarse(local, CFG, set()) is esperado


def test_resumen_excluye_festivos_si_se_configura():
    lunes = datetime(2026, 12, 14, 7, 0, tzinfo=COT)
    assert mw.resumen_debe_encolarse(lunes, CFG, {date(2026, 12, 14)}) is True
    cfg = {**CFG, "Correo.Resumen.ExcluirFestivos": "1"}
    assert mw.resumen_debe_encolarse(lunes, cfg, {date(2026, 12, 14)}) is False


def test_tick_usa_hora_colombia(monkeypatch):
    enq = []
    monkeypatch.setattr(repo, "get_config", lambda: CFG)
    monkeypatch.setattr(repo, "enqueue_resumen", lambda d, cfg: enq.append(d) or True)
    monkeypatch.setattr(mw, "process_outbox", lambda cfg: 0)
    mw.tick(datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc))  # 7:00 en Bogota
    mw.tick(datetime(2026, 12, 14, 11, 0, tzinfo=timezone.utc))  # 6:00 en Bogota
    assert enq == [date(2026, 12, 14)]


APROB = {
    "id_publico": "11111111-2222-3333-4444-555555555555", "estado": "pendiente",
    "solicitante": "ana@agpglass.com", "solicitado_en": "2026-12-14T15:00:00",
    "costo_total": 10.0, "precio_min": 12.5, "precio_target": 14.0, "margen_pct": 20.0, "escenario": "target",
    "cotizacion": {"codigo": "COT-1", "cliente": "<script>alert(1)</script>", "fecha": "2026-12-14",
                   "unidad_comercial": "UC", "programa": "P", "pm": "PM", "num_piezas": 2, "total_unidades": 4},
}


def _mail(**kw):
    return {"id": 1, "tipo": "solicitud_aprobacion", "id_aprobacion": 7, "fecha_clave": None,
            "para": ["mgalindo@agpglass.com"], "cc": ["ana@agpglass.com"], "asunto": "Aprobacion", **kw}


@pytest.fixture
def outbox(monkeypatch):
    marks, sent = [], []
    monkeypatch.setattr(repo, "mark_mail", lambda i, estado, **k: marks.append((i, estado, k)))
    monkeypatch.setattr(repo, "get_aprobacion_by_id", lambda i: APROB)
    monkeypatch.setattr(ms, "is_configured", lambda: True)

    def fake_send(to, subject, html, cc=None):
        sent.append((to, subject, html, cc))
        return ms.MailResult(202, "rid-9", "crid")

    monkeypatch.setattr(ms, "send_mail", fake_send)
    return marks, sent


def test_outbox_envia_y_marca(monkeypatch, outbox):
    marks, sent = outbox
    monkeypatch.setattr(repo, "claim_pending_mails", lambda limit: [_mail()])
    assert mw.process_outbox(CFG) == 1
    to, subject, html, cc = sent[0]
    assert to == ["mgalindo@agpglass.com"] and cc == ["ana@agpglass.com"]
    assert "<script>" not in html and "&lt;script&gt;" in html
    # Un solo boton a la app, sin token ni vencimiento: la decision se toma alli con la sesion corporativa.
    assert "/?revisar=11111111-2222-3333-4444-555555555555" in html
    assert "Revisar y decidir en Pricing Studio" in html
    assert "#t=" not in html and "aprobacion.html" not in html and "vence" not in html
    assert ">Aprobar<" not in html and ">Rechazar<" not in html
    assert marks == [(1, "enviado", {"request_id": "rid-9"})]


def test_outbox_descarta_si_envio_deshabilitado(monkeypatch, outbox):
    marks, sent = outbox
    monkeypatch.setattr(repo, "claim_pending_mails", lambda limit: [_mail()])
    mw.process_outbox({**CFG, "Correo.EnvioHabilitado": "0"})
    assert sent == [] and marks[0][1] == "descartado"


def test_outbox_rechaza_dominio_externo(monkeypatch, outbox):
    marks, sent = outbox
    monkeypatch.setattr(repo, "claim_pending_mails", lambda limit: [_mail(para=["x@gmail.com"])])
    mw.process_outbox(CFG)
    assert sent == [] and marks[0][1] == "error" and "gmail.com" in marks[0][2]["error"]


def test_outbox_registra_error_de_graph_sin_romper(monkeypatch, outbox):
    marks, _ = outbox

    def fail(*a, **k):
        raise ms.MailForbidden("403", status_code=403, request_id="rid-x")

    monkeypatch.setattr(ms, "send_mail", fail)
    monkeypatch.setattr(repo, "claim_pending_mails", lambda limit: [_mail(), _mail(id=2)])
    assert mw.process_outbox(CFG) == 2
    assert [m[1] for m in marks] == ["error", "error"]
    assert marks[0][2]["request_id"] == "rid-x"


def test_render_resumen_escapa_y_lista():
    data = {"conteo": {"abierta": 3, "en_aprobacion": 1}, "pendientes": [APROB], "decididas": [],
            "sin_movimiento": [{"codigo": "COT-2", "cliente": "A&B", "programa": None,
                                "creado_por": "x@agpglass.com", "ultimo_cambio": "2026-12-01T00:00:00"}],
            "dias_sin_movimiento": 7}
    html = tpl.render_resumen(data, "2026-12-14", now=datetime(2026, 12, 14, 12, tzinfo=timezone.utc))
    assert "&lt;script&gt;" in html and "A&amp;B" in html
    assert "En aprobacion" in html and "Sin decisiones" in html


def test_outbox_descarta_solicitud_ya_decidida(monkeypatch, outbox):
    marks, sent = outbox
    monkeypatch.setattr(repo, "get_aprobacion_by_id", lambda i: {**APROB, "estado": "aprobada"})
    monkeypatch.setattr(repo, "claim_pending_mails", lambda limit: [_mail()])
    mw.process_outbox(CFG)
    assert sent == [] and marks[0][1] == "descartado"


def test_zona_horaria_explicita_america_bogota():
    tz = mw._tz({"Correo.Resumen.ZonaHoraria": "America/Bogota"})
    assert getattr(tz, "key", None) == "America/Bogota"
    # valor viejo (nombre de Windows) o vacio => America/Bogota, nunca la zona del contenedor
    assert mw._tz({"Correo.Resumen.ZonaHoraria": "SA Pacific Standard Time"}).key == "America/Bogota"
    assert mw._tz({}).key == "America/Bogota"
    assert tpl.COLOMBIA_TZ.key == "America/Bogota"


def test_resumen_con_reloj_utc_del_contenedor(monkeypatch):
    enq = []
    monkeypatch.setattr(repo, "get_config", lambda: {**CFG, "Correo.Resumen.ZonaHoraria": "America/Bogota"})
    monkeypatch.setattr(repo, "enqueue_resumen", lambda d, cfg: enq.append(d) or True)
    monkeypatch.setattr(mw, "process_outbox", lambda cfg: 0)
    # Viernes 23:30 en Bogota = sabado 04:30 UTC: no debe salir (ni contar como sabado 7:00)
    mw.tick(datetime(2026, 12, 19, 4, 30, tzinfo=timezone.utc))
    # Sabado 12:00 UTC = sabado 7:00 Bogota: no sale
    mw.tick(datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
    # Lunes 12:00 UTC = lunes 7:00 Bogota: sale
    mw.tick(datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))
    assert enq == [date(2026, 12, 21)]


def test_enlace_no_lleva_el_token_en_la_query():
    url = tpl.aprobacion_url("https://x/", "id-1", "aprobar", "tok_123")
    base, _, fragment = url.partition("#")
    assert "tok_123" not in base and fragment == "t=tok_123"
