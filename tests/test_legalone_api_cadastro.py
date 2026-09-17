import responses

from legalone_api_cadastro import LegalOneApiCadastro

TOKEN_URL = "https://api.example.com/oauth"
BASE = "https://api.example.com/rest/v1"


def _add_token():
    responses.add(
        responses.POST,
        TOKEN_URL,
        json={"access_token": "tok", "expires_in": 3600},
        status=200,
    )


def _add_system_tables():
    responses.add(
        responses.GET,
        f"{BASE}/SystemTables.Litigation/LitigationNatures",
        json={"value": [{"id": 10, "name": "Trabalhista"}]},
        status=200,
    )
    responses.add(
        responses.GET,
        f"{BASE}/SystemTables.General/Areas",
        json={"value": [{"id": 3, "name": "Trabalhista"}]},
        status=200,
    )


def _make():
    from legalone_api_client import LegalOneApiClient

    client = LegalOneApiClient("id", "secret", TOKEN_URL, BASE, timeout=5)
    return LegalOneApiCadastro(client=client, default_status_id=1)


@responses.activate
def test_cadastrar_sucesso_retorna_id():
    _add_token()
    _add_system_tables()
    responses.add(responses.POST, f"{BASE}/Lawsuits", json={"id": 4242}, status=201)
    cad = _make()
    dados = {
        "cnj": "0010307-23.2026.5.03.0089",
        "natureza": "Trabalhista",
        "responsavel": "Trabalhista",
    }
    res = cad.cadastrar_processo(dados)
    assert res["sucesso"] is True
    assert res["id"] == 4242


@responses.activate
def test_cadastrar_falha_http_retorna_erro():
    _add_token()
    _add_system_tables()
    responses.add(
        responses.POST,
        f"{BASE}/Lawsuits",
        json={"message": "validation error"},
        status=400,
    )
    cad = _make()
    res = cad.cadastrar_processo({"cnj": "123", "natureza": "Trabalhista"})
    assert res["sucesso"] is False
    assert "400" in str(res["erro"]) or "validation" in str(res["erro"]).lower()


def test_cadastrar_sem_cnj_falha_cedo():
    cad = _make()
    res = cad.cadastrar_processo({})
    assert res["sucesso"] is False
    assert "cnj" in str(res["erro"]).lower()


@responses.activate
def test_criar_tarefa_cria_e_vincula_ao_processo():
    _add_token()
    responses.add(responses.POST, f"{BASE}/Tasks", json={"id": 555}, status=201)
    responses.add(
        responses.POST,
        f"{BASE}/Tasks/555/Relationships",
        json={"id": 1, "linkId": 4242, "linkType": "Litigation"},
        status=201,
    )
    cad = _make()
    tarefa = {"descricao": "Revisar cadastro"}
    res = cad.criar_tarefa(4242, tarefa)
    assert res["sucesso"] is True
    assert res["id"] == 555


@responses.activate
def test_criar_tarefa_falha_no_vinculo_reporta_erro():
    _add_token()
    responses.add(responses.POST, f"{BASE}/Tasks", json={"id": 555}, status=201)
    responses.add(
        responses.POST,
        f"{BASE}/Tasks/555/Relationships",
        json={"message": "invalid linkId"},
        status=400,
    )
    cad = _make()
    res = cad.criar_tarefa(4242, {"descricao": "Revisar cadastro"})
    assert res["sucesso"] is False
    assert res["id"] == 555
    assert "400" in str(res["erro"])


@responses.activate
def test_cadastrar_recurso_sucesso_retorna_id():
    _add_token()
    responses.add(responses.POST, f"{BASE}/Appeals", json={"id": 4243}, status=201)
    cad = _make()
    dados = {
        "cnj": "0010307-23.2026.5.03.0089",
        "natureza": "Trabalhista",
    }
    res = cad.cadastrar_recurso(dados, related_lawsuit_id=408)
    assert res["sucesso"] is True
    assert res["id"] == 4243


@responses.activate
def test_cadastrar_recurso_falha_http_retorna_erro():
    _add_token()
    responses.add(
        responses.POST,
        f"{BASE}/Appeals",
        json={"message": "validation error"},
        status=400,
    )
    cad = _make()
    res = cad.cadastrar_recurso({"cnj": "123"}, related_lawsuit_id=408)
    assert res["sucesso"] is False


def test_cadastrar_recurso_sem_cnj_falha_cedo():
    cad = _make()
    res = cad.cadastrar_recurso({}, related_lawsuit_id=408)
    assert res["sucesso"] is False
    assert "cnj" in str(res["erro"]).lower()


@responses.activate
def test_atualizar_decisao_sucesso():
    _add_token()
    responses.add(responses.PATCH, f"{BASE}/Lawsuits/408", status=204)
    cad = _make()
    res = cad.atualizar_decisao(408, {"resultado": "Procedente", "data_julgamento": "17/09/2026"})
    assert res["sucesso"] is True


@responses.activate
def test_atualizar_decisao_falha_http_retorna_erro():
    _add_token()
    responses.add(
        responses.PATCH,
        f"{BASE}/Lawsuits/408",
        json={"message": "invalid result.id"},
        status=400,
    )
    cad = _make()
    res = cad.atualizar_decisao(408, {"resultado": "Procedente"})
    assert res["sucesso"] is False
    assert "400" in str(res["erro"])


@responses.activate
def test_arquivar_processo_sucesso():
    _add_token()
    responses.add(responses.PATCH, f"{BASE}/Lawsuits/408", status=204)
    cad = _make()
    res = cad.arquivar_processo(408, {"status": "Encerrado", "data_encerramento": "17/09/2026"})
    assert res["sucesso"] is True


@responses.activate
def test_arquivar_processo_falha_http_retorna_erro():
    _add_token()
    responses.add(
        responses.PATCH,
        f"{BASE}/Lawsuits/408",
        json={"message": "invalid statusId"},
        status=400,
    )
    cad = _make()
    res = cad.arquivar_processo(408, {"status": "Encerrado"})
    assert res["sucesso"] is False
    assert "400" in str(res["erro"])
