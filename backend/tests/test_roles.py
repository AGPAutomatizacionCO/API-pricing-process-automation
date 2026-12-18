"""Reglas de resolucion de rol: break-glass, tabla, 403/503 y cache. El dominio ya no da acceso (rol COMERCIAL)."""
import pytest
from fastapi import HTTPException

from app.core import access_control as ac
from app.core.config import Settings
from app.services import user_repository


@pytest.fixture
def env(monkeypatch):
    """Configura settings y una tabla de usuarios simulada. Devuelve (tabla, llamadas)."""
    table: dict[str, dict] = {}
    calls: list[str] = []
    state = {"fail": False}

    def fake_get_user(email):
        calls.append(email)
        if state["fail"]:
            raise RuntimeError("SQL caida")
        return table.get(email)

    def use(**kw):
        s = Settings(_env_file=None, **kw)
        monkeypatch.setattr(ac, "get_settings", lambda: s)
        return s

    use(admin_users="", default_viewer_domains="agpglass.com")
    monkeypatch.setattr(user_repository, "get_user", fake_get_user)
    ac.invalidate_role_cache()
    yield table, calls, state, use
    ac.invalidate_role_cache()


def role(email, claims=True):
    return ac.resolve_role(email, email_from_easy_auth_claims=claims)


def status_of(email, claims=True):
    with pytest.raises(HTTPException) as exc:
        role(email, claims)
    return exc.value.status_code


# ── 1. Break-glass ───────────────────────────────────────────

def test_break_glass_es_admin_aunque_no_este_en_la_tabla(env):
    table, calls, state, use = env
    use(admin_users="Jefe@agpglass.com, otro@agpglass.com")
    assert role("jefe@agpglass.com") == ("ADMIN", "break_glass")
    assert calls == []  # ni siquiera consulta la tabla


def test_break_glass_es_admin_aunque_la_tabla_falle(env):
    table, calls, state, use = env
    use(admin_users="jefe@agpglass.com")
    state["fail"] = True
    assert role("jefe@agpglass.com") == ("ADMIN", "break_glass")


def test_break_glass_gana_aunque_la_tabla_lo_tenga_inactivo_o_viewer(env):
    table, calls, state, use = env
    use(admin_users="jefe@agpglass.com")
    table["jefe@agpglass.com"] = {"rol": "VIEWER", "activo": False}
    assert role("jefe@agpglass.com") == ("ADMIN", "break_glass")


def test_break_glass_no_depende_de_mayusculas_ni_de_claims(env):
    table, calls, state, use = env
    use(admin_users="jefe@agpglass.com")
    assert role("  JEFE@AGPGLASS.COM ", claims=False)[0] == "ADMIN"


# ── 2. Tabla ─────────────────────────────────────────────────

@pytest.mark.parametrize("rol", ["ADMIN", "ANALYST", "VIEWER"])
def test_tabla_activo_da_su_rol(env, rol):
    table, *_ = env
    table["ana@agpglass.com"] = {"rol": rol, "activo": True}
    assert role("ana@agpglass.com") == (rol, "tabla")


def test_tabla_inactivo_es_403_y_no_cae_a_viewer_por_dominio(env):
    table, *_ = env
    table["ana@agpglass.com"] = {"rol": "ADMIN", "activo": False}
    assert status_of("ana@agpglass.com") == 403


def test_tabla_caida_sin_break_glass_es_503(env):
    table, calls, state, use = env
    state["fail"] = True
    assert status_of("ana@agpglass.com") == 503


def test_usuario_externo_registrado_en_tabla_entra_con_su_rol(env):
    table, *_ = env
    table["socio@externo.com"] = {"rol": "ANALYST", "activo": True}
    assert role("socio@externo.com") == ("ANALYST", "tabla")


# ── 3. Dominio: ya no da acceso (IT, 2026-12-18) ─────────────
# Antes, quien no estaba registrado entraba como VIEWER por DEFAULT_VIEWER_DOMAINS y veia todas las cotizaciones.

@pytest.mark.parametrize("email", ["nuevo@agpglass.com", "admin@agpglass.com", "comercial@agpglass.com"])
def test_no_registrado_del_dominio_es_403_aunque_el_dominio_este_configurado(env, email):
    assert status_of(email) == 403


def test_comercial_es_el_rol_de_menor_prioridad(env):
    assert ac.ROLE_PRIORITY["COMERCIAL"] < ac.ROLE_PRIORITY["VIEWER"] < ac.ROLE_PRIORITY["ANALYST"]


def test_comercial_registrado_entra_con_su_rol(env):
    table, *_ = env
    table["laura@agpglass.com"] = {"rol": "COMERCIAL", "activo": True}
    assert role("laura@agpglass.com") == ("COMERCIAL", "tabla")


@pytest.mark.parametrize("email", [
    "x@gmail.com",
    "x@agpglass.com.evil.com",
    "x@evilagpglass.com",
    "x@sub.agpglass.com",
    "agpglass.com@gmail.com",
])
def test_dominio_no_permitido_es_403(env, email):
    assert status_of(email) == 403


def test_dominio_solo_si_el_correo_viene_de_los_claims(env):
    assert status_of("nuevo@agpglass.com", claims=False) == 403


def test_sin_dominios_configurados_nadie_entra_por_dominio(env):
    table, calls, state, use = env
    use(default_viewer_domains="")
    assert status_of("nuevo@agpglass.com") == 403


# ── 4. Cache (max 60 s, se invalida al modificar) ────────────

def test_cache_evita_consultas_repetidas_e_invalida(env):
    table, calls, state, use = env
    table["ana@agpglass.com"] = {"rol": "VIEWER", "activo": True}
    role("ana@agpglass.com")
    role("ana@agpglass.com")
    assert calls == ["ana@agpglass.com"]
    table["ana@agpglass.com"] = {"rol": "ANALYST", "activo": True}
    ac.invalidate_role_cache("ana@agpglass.com")
    assert role("ana@agpglass.com")[0] == "ANALYST"


def test_cache_nunca_supera_60_segundos(env):
    table, calls, state, use = env
    use(role_cache_seconds=3600)
    assert ac._cache_ttl() == 60


def test_cache_expira(env, monkeypatch):
    table, calls, state, use = env
    table["ana@agpglass.com"] = {"rol": "VIEWER", "activo": True}
    t = {"now": 1000.0}
    monkeypatch.setattr(ac.time, "monotonic", lambda: t["now"])
    role("ana@agpglass.com")
    t["now"] += 61
    role("ana@agpglass.com")
    assert len(calls) == 2


def test_errores_de_base_no_se_cachean(env):
    table, calls, state, use = env
    state["fail"] = True
    assert status_of("ana@agpglass.com") == 503
    state["fail"] = False
    table["ana@agpglass.com"] = {"rol": "ANALYST", "activo": True}
    assert role("ana@agpglass.com")[0] == "ANALYST"


# ── Integracion con require_user_in_access_list ──────────────

def test_access_list_devuelve_fuente(env):
    table, *_ = env
    table["ana@agpglass.com"] = {"rol": "VIEWER", "activo": True}
    r = ac.require_user_in_access_list("ana@agpglass.com", None, email_from_easy_auth_claims=True)
    assert r["role"] == "VIEWER" and r["role_source"] == "tabla"


def test_obsoletas_se_ignoran(env, caplog):
    table, calls, state, use = env
    use(viewer_users="x@gmail.com", analyst_users="y@agpglass.com", default_viewer_domains="agpglass.com")
    assert status_of("x@gmail.com") == 403
    assert status_of("y@agpglass.com") == 403  # ANALYST_USERS ya no da ANALYST (ni el dominio, VIEWER)
    ac.warn_obsolete_settings()
    assert "ANALYST_USERS" in caplog.text and "VIEWER_USERS" in caplog.text and "DEFAULT_VIEWER_DOMAINS" in caplog.text
