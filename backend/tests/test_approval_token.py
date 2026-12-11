import pytest

from app.services import approval_repository as repo


def test_token_opaco_y_solo_se_guarda_el_hash():
    token, digest = repo.new_token()
    assert len(token) >= 43 and token.replace("-", "").replace("_", "").isalnum()
    assert len(digest) == 32 and token.encode() not in digest
    assert repo.token_hash(token) == digest
    assert repo.new_token()[0] != token


def test_token_valido():
    token, digest = repo.new_token()
    repo.validar_token(token, digest, vigente=True, usado=False)


@pytest.mark.parametrize("caso", ["otro", "vacio", "sin_hash"])
def test_token_invalido_es_forbidden(caso):
    token, digest = repo.new_token()
    args = {
        "otro": (repo.new_token()[0], digest),
        "vacio": ("", digest),
        "sin_hash": (token, None),  # reenviado o cancelado: el hash anterior se borro
    }[caso]
    with pytest.raises(repo.Forbidden):
        repo.validar_token(*args, vigente=True, usado=False)


def test_token_usado_es_gone():
    token, digest = repo.new_token()
    with pytest.raises(repo.Gone):
        repo.validar_token(token, digest, vigente=True, usado=True)


def test_token_vencido_es_gone():
    token, digest = repo.new_token()
    with pytest.raises(repo.Gone):
        repo.validar_token(token, digest, vigente=False, usado=False)


def test_vencido_no_revela_nada_a_quien_no_tiene_el_token():
    _, digest = repo.new_token()
    with pytest.raises(repo.Forbidden):
        repo.validar_token(repo.new_token()[0], digest, vigente=False, usado=False)


def test_aprobador_asignado():
    assert repo.es_aprobador_asignado("MGalindo@agpglass.com ", "mgalindo@agpglass.com")
    assert repo.es_aprobador_asignado("b@agpglass.com", "a@agpglass.com;b@agpglass.com")
    assert not repo.es_aprobador_asignado("x@agpglass.com", "mgalindo@agpglass.com")
    assert not repo.es_aprobador_asignado(None, "mgalindo@agpglass.com")


@pytest.mark.parametrize("valor,esperado", [(None, 72), ("24", 24), ("0", 1), ("99999", 720), ("abc", 72)])
def test_horas_de_vigencia(valor, esperado):
    assert repo.token_horas({"Aprobacion.TokenHoras": valor} if valor is not None else {}) == esperado
