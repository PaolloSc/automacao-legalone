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
    res = cad.atualizar_decisao(408, {"resultado": "Procedente", "data_julgamento": "17/09/2026"})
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
    res = cad.arquivar_processo(408, {"status": "Encerrado", "data_encerramento": "17/09/2026"})
    assert res["sucesso"] is False
    assert "400" in str(res["erro"])


@responses.activate
def test_patch_vazio_nunca_e_enviado_em_decisao_nem_arquivamento():
    cad = _make()
    r_dec = cad.atualizar_decisao(408, {"cnj": "0010307-23.2026.5.03.0089"})
    r_arq = cad.arquivar_processo(408, {"cnj": "0010307-23.2026.5.03.0089"})
    assert r_dec["sucesso"] is False and r_dec["estado"] == "NAO_SE_APLICA"
    assert r_arq["sucesso"] is False and r_arq["estado"] == "NAO_SE_APLICA"
    assert len(responses.calls) == 0


BLOQUEIO_HONORARIO = (
    "Não foi possível salvar a pasta de Processo pela API, pois a configuração "
    "que torna a negociação do contrato de honorário obrigatória está selecionada."
)


@responses.activate
def test_cadastrar_bloqueio_honorario_aparece_no_erro():
    """Corpo 400 real do tenant do escritório (21/10/2026): a mensagem do
    honorário vem como 3º detalhe e nao pode se perder no erro retornado."""
    _add_token()
    _add_system_tables()
    responses.add(
        responses.POST,
        f"{BASE}/Lawsuits",
        json={"error": {
            "code": "Validation",
            "message": "Existem erros de validação para os dados informados.",
            "target": "lawsuitModel",
            "details": [
                {"code": "NullValue", "target": "costCenters",
                 "message": "Não foi encontrado o registro com o id informado no campo 'costCenters'."},
                {"code": "NullValue", "target": "contrario",
                 "message": "Não foi encontrado o registro com o id informado no campo 'contrario'."},
                {"code": "", "message": BLOQUEIO_HONORARIO},
            ],
        }},
        status=400,
    )
    res = _make().cadastrar_processo({"cnj": "0010307-23.2026.5.03.0089", "natureza": "Trabalhista"})
    assert res["sucesso"] is False
    assert res["id"] is None
    assert "honorário" in res["erro"]


@responses.activate
def test_cadastrar_processo_envia_customfields_obrigatorios():
    """GET /customfieldsdefinitions (21/10/2026): so 2 campos de lista sao
    obrigatorios no tenant: 3668 Datacloud configurado? e 3674 Voce cadastrou
    o Centro de Custo? (7 e 11 = 'Sim')."""
    import json as _json
    _add_token()
    _add_system_tables()
    responses.add(responses.POST, f"{BASE}/Lawsuits", json={"id": 1}, status=201)
    responses.add(responses.POST, f"{BASE}/Appeals", json={"id": 2}, status=201)
    cad = _make()
    cad.cadastrar_processo({"cnj": "0010307-23.2026.5.03.0089"})
    cad.cadastrar_recurso({"cnj": "0010307-23.2026.5.03.0089"}, related_lawsuit_id=1)
    posts = [c.request for c in responses.calls if c.request.method == "POST" and c.request.url.endswith(("/Lawsuits", "/Appeals"))]
    assert len(posts) == 2
    for req in posts:
        cf = {x["customFieldId"]: x["listItemIdValue"] for x in _json.loads(req.body)["customFields"]}
        assert cf == {3668: 7, 3674: 11}
