from legalone_field_resolver import FieldResolver


class FakeClient:
    """Client fake: registra paths/params chamados e devolve listas fixas."""

    def __init__(self, tables):
        self.tables = tables
        self.calls = []
        self.params_calls = []

    def get_json(self, path, params=None):
        self.calls.append(path)
        self.params_calls.append(params)
        return {"value": self.tables.get(path, [])}


def test_resolve_natureza_via_get_and_cache():
    client = FakeClient({
        "LitigationNatures": [
            {"id": 10, "name": "Trabalhista"},
            {"id": 11, "name": "Civel"},
        ]
    })
    r = FieldResolver(client)
    assert r.resolve_natureza("Trabalhista") == 10
    assert r.resolve_natureza("trabalhista") == 10
    assert len(client.calls) == 1


def test_resolve_natureza_accent_and_case_insensitive():
    client = FakeClient({
        "LitigationNatures": [{"id": 11, "name": "Civel"}]
    })
    r = FieldResolver(client)
    assert r.resolve_natureza("civel") == 11


def test_resolve_returns_none_when_not_found():
    client = FakeClient({"LitigationNatures": []})
    r = FieldResolver(client)
    assert r.resolve_natureza("Inexistente") is None


def test_static_map_short_circuits_get():
    client = FakeClient({})
    r = FieldResolver(client, static_map={"natureza": {"trabalhista": 99}})
    assert r.resolve_natureza("Trabalhista") == 99
    assert client.calls == []


def test_resolve_posicao_and_tipo_acao_use_correct_paths():
    client = FakeClient({
        "LitigationParticipantPositions": [
            {"id": 5, "name": "Reu"}
        ],
        "LitigationActionAppealProceduralIssuetypes": [
            {"id": 7, "name": "Reclamacao Trabalhista"}
        ],
    })
    r = FieldResolver(client)
    assert r.resolve_posicao("Reu") == 5
    assert r.resolve_tipo_acao("Reclamacao Trabalhista") == 7


def test_resolve_status_uses_singular_endpoint_name():
    """LitigationStatus (singular) confirmado contra a API real; nao existe
    tabela "LitigationStatuses" nem no Excel oficial de mapeamento."""
    client = FakeClient({
        "LitigationStatus": [{"id": 1, "name": "Ativo"}]
    })
    r = FieldResolver(client)
    assert r.resolve_status("Ativo") == 1


def test_resolve_contact_by_name_strips_role_suffix():
    """Forms manda 'Fulano (Reclamante)' — o sufixo nunca bate com o nome
    cadastrado no LegalOne e precisa ser descartado antes de comparar."""
    client = FakeClient({"Contacts": [{"id": 42, "name": "Fulano"}]})
    r = FieldResolver(client)
    assert r.resolve_contact_by_name("Fulano (Reclamante)") == 42


def test_resolve_contact_by_name_escapes_single_quote_in_filter():
    """Nome com aspas simples nao pode quebrar a sintaxe do $filter OData."""
    client = FakeClient({"Contacts": []})
    r = FieldResolver(client)
    r.resolve_contact_by_name("O'Brien")
    assert client.params_calls[0]["$filter"] == "contains(name,'O''Brien')"


def test_resolve_contact_by_name_returns_none_when_not_found():
    client = FakeClient({"Contacts": []})
    r = FieldResolver(client)
    assert r.resolve_contact_by_name("Ninguem") is None


def test_resolve_tribunal_and_comarca_use_correct_paths():
    client = FakeClient({
        "LitigationCourts": [{"id": 299, "name": "Tribunal de Justiça de São Paulo"}],
        "LitigationJurisdictions": [{"id": 4491, "name": "São Paulo"}],
    })
    r = FieldResolver(client)
    assert r.resolve_tribunal("Tribunal de Justiça de São Paulo") == 299
    assert r.resolve_comarca("São Paulo") == 4491


def test_resolve_claim_type_matches_catalog_by_name():
    client = FakeClient({
        "litigationclaimtypename": [
            {"id": 42, "description": "Horas Extras"},
            {"id": 43, "description": "Danos Materiais"},
        ]
    })
    r = FieldResolver(client)
    assert r.resolve_claim_type("Horas Extras") == 42
    assert r.resolve_claim_type("Inexistente") is None


def test_resolve_claim_type_filters_by_nature_when_name_repeats():
    """Dois pedidos podem ter o mesmo nome em naturezas diferentes — o
    filtro por natureza (via linksNature, so' vem com $expand=linksNature
    — confirmado ao vivo em 17/09/2026) desempata pro id certo."""
    client = FakeClient({
        "litigationclaimtypename": [
            {"id": 42, "description": "Multa", "linksNature": [{"id": 1, "nature": {"id": 6, "description": "Trabalhista"}}]},
            {"id": 99, "description": "Multa", "linksNature": [{"id": 2, "nature": {"id": 7, "description": "Civel"}}]},
        ]
    })
    r = FieldResolver(client)
    assert r.resolve_claim_type("Multa", nature_id=7) == 99
    assert r.resolve_claim_type("Multa", nature_id=6) == 42
    assert client.params_calls[0] == {"$expand": "linksNature"}


def test_resolve_claim_probability_disambiguates_by_probability_type():
    """/litigationclaimratingprobability tem duas faixas paralelas de id
    por probabilityType (0/1) — confirmado ao vivo via PATCH em Lawsuits:
    id da faixa errada da 400 'Probabilidade selecionada nao foi
    encontrada'. 0 = Success (Exito), 1 = Loss (Perda)."""
    client = FakeClient({
        "litigationclaimratingprobability": [
            {"id": 2, "probabilityType": 0, "description": "Provável"},
            {"id": 6, "probabilityType": 1, "description": "Provável"},
        ]
    })
    r = FieldResolver(client)
    assert r.resolve_claim_probability("Provável", "Success") == 2
    assert r.resolve_claim_probability("Provável", "Loss") == 6
    assert r.resolve_claim_probability("Provável") == 2


def test_resolve_static_only_field_uses_static_map_without_get():
    """risk/resultType/result/resultReason nao tem endpoint GET nenhum
    (confirmado: nao existe path nem schema pra eles na spec oficial) — so
    resolvem via STATIC_MAP, minerado de processos reais existentes com
    $select. Sem GET de fallback: um kind sem entrada no static_map
    simplesmente retorna None, nunca tenta rede."""
    client = FakeClient({})
    r = FieldResolver(client, static_map={"risk": {"alto": 1}})
    assert r.resolve_risk("Alto") == 1
    assert r.resolve_result_type("Acórdão") is None
    assert client.calls == []


def test_resolve_lawsuit_probability_reuses_claim_probability_table():
    """probability do PROCESSO (nao do pedido) usa a mesma tabela
    /litigationclaimratingprobability — confirmado ao vivo: PATCH com id=6
    ("Provável") persistiu certo no processo."""
    client = FakeClient({
        "litigationclaimratingprobability": [{"id": 6, "description": "Provável"}]
    })
    r = FieldResolver(client)
    assert r.resolve_claim_probability("Provável") == 6


def test_resolve_claim_probability_matches_by_name():
    client = FakeClient({
        "litigationclaimratingprobability": [
            {"id": 1, "probabilityType": 0, "description": "Possível"},
            {"id": 2, "probabilityType": 0, "description": "Provável"},
        ]
    })
    r = FieldResolver(client)
    assert r.resolve_claim_probability("Provável") == 2


def test_resolve_contact_id_filters_by_identification_number_masked():
    """Contacts nao tem campo 'documentNumber' (confirmado ao vivo: a API
    responde "Could not find a property named 'documentNumber'"), e o campo
    certo (identificationNumber) guarda o valor COM pontuacao, nao em
    digitos puros — o filtro precisa mascarar CPF/CNPJ antes de comparar."""
    client = FakeClient({
        "Contacts": [{"id": 3, "identificationNumber": "00.910.509/0001-71"}]
    })
    r = FieldResolver(client)
    assert r.resolve_contact_id("00910509000171") == 3
    assert client.params_calls[0]["$filter"] == "identificationNumber eq '00.910.509/0001-71'"


def test_resolve_contact_id_masks_cpf():
    client = FakeClient({"Contacts": []})
    r = FieldResolver(client)
    r.resolve_contact_id("11122233344")
    assert client.params_calls[0]["$filter"] == "identificationNumber eq '111.222.333-44'"


def test_tipo_de_acao_civel_no_campo_natureza_vira_civel():
    # Copilot manda "Ação Ordinária" em natureza (02/12/2026): sem natureId o
    # form da tela recusa com "Campo obrigatório".
    from legalone_api_cadastro import STATIC_MAP
    r = FieldResolver(FakeClient({"LitigationNatures": []}), STATIC_MAP)
    for texto in ("Ação Ordinária", "Procedimento Comum", "Ação Ordinária (Procedimento Comum)"):
        assert r.resolve_natureza(texto) == 2, texto


def test_falha_da_api_nao_vai_para_o_cache():
    """Um 429/5xx (get_json devolve {}) nao pode virar 'nao encontrado' ate reiniciar o robo."""
    respostas = [{}, {"value": [{"id": 7, "name": "Cível"}]}]

    class Api:
        def get_json(self, path, params=None):
            return respostas.pop(0)

    r = FieldResolver(Api())
    assert r.resolve_natureza("Cível") is None   # API falhou
    assert r.resolve_natureza("Cível") == 7      # tentou de novo e achou


def test_sugerir_pedido_acha_o_mais_proximo_da_natureza():
    from legalone_field_resolver import FieldResolver
    r = FieldResolver(None, {})
    trab = [{"nature": {"id": 6}}]
    r._cache["litigationclaimtypename"] = [
        {"id": 40, "description": "Multa artigo 477 clt", "linksNature": trab},
        {"id": 41, "description": "Multa artigo 467 clt", "linksNature": trab},
        {"id": 466, "description": "Multa do artigo 523 do CPC", "linksNature": [{"nature": {"id": 2}}]},
    ]
    assert r.sugerir_pedido("Multa do artigo 477, §8º da CLT", 6) == "Multa artigo 477 clt"
    assert r.sugerir_pedido("zzz qqq", 6) is None
