"""Processo 9195 (02/12/2026) saiu so com o esqueleto: o Copilot manda valor,
risco, advogado... em outros_dados, e as tabelas da API vem em paginas de 30.
Modelo do cadastro completo: 9192 (0011146-54.2026.5.03.0184)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from legalone_api_payload import build_lawsuit_payload, build_localizacao
from legalone_field_resolver import FieldResolver


class Resolver:
    """Tabelas minimas com os ids reais do tenant (GET de 03/12/2026)."""
    FILTRADO = {
        ("LitigationJustices", "name eq 'Justiça Estadual'"): {"id": 13},
        ("LitigationJustices", "name eq 'Justiça do Trabalho'"): {"id": 15},
        ("States", "stateCode eq 'MG'"): {"id": 11, "name": "Minas Gerais"},
        ("LitigationCourts", "name eq 'Tribunal de Justiça do Estado de Minas Gerais'"): {"id": 170},
        ("LitigationCourts", "name eq 'Tribunal Regional do Trabalho da 3ª Região'"): {"id": 172},
        ("LitigationLevels", "name eq '1º Grau' and justiceId eq 13"): {"id": 79},
        ("LitigationLevels", "name eq '1º Grau' and justiceId eq 15"): {"id": 91},
        ("Cities", "name eq 'Betim' and stateId eq 11"): {"id": 1417},
        ("Cities", "name eq 'Belo Horizonte' and stateId eq 11"): {"id": 1411},
        ("LitigationJurisdictions", "name eq 'Betim' and stateId eq 11 and justiceId eq 13"): {"id": 1760},
        ("LitigationJurisdictions", "name eq 'Belo Horizonte' and stateId eq 11 and justiceId eq 15"): {"id": 1755},
    }

    def resolve_filtrado(self, path, filtro):
        return self.FILTRADO.get((path, filtro))

    def resolve_natureza(self, n):
        return 2

    def resolve_tipo_acao(self, n):
        return {"Ação Ordinária": 66, "Trabalhista": 22}.get(n)

    def resolve_status(self, n):
        return 1

    def resolve_risk(self, n):
        return {"Alto": 1}.get(n)

    def resolve_claim_probability(self, n, t=None):
        return 1

    def resolve_posicao(self, n):
        return {"Autor": 1, "Réu": 2, "Responsável": 6}.get(n)

    def resolve_contact_by_name(self, n):
        return {"Residencial Barcelona": 1023, "Município de Betim": 1883,
                "Marcello Silva Nunes Leite": 2674}.get(n)


DADOS_COPILOT = {
    "cnj": "1105840-62.2026.8.13.0024", "cliente": "Residencial Barcelona",
    "contrario": "Município de Betim", "natureza": "Ação Ordinária", "tribunal": "TJMG",
    "comarca": "Betim/MG", "instancia": "1ª", "posicao": "Autor",
    "outros_dados": {"contingencia": "Ativa", "probabilidade": "Exito", "grau_probabilidade": "Possivel",
                     "risco": "Alto", "advogado": "Marcello Silva Nunes Leite",
                     "valor_causa": "R$ 1.538.313,83", "data_distribuicao": "NAO LOCALIZADO"},
    "data_baixa": None,
}


def test_copilot_com_outros_dados_vira_processo_completo():
    p = build_lawsuit_payload(DADOS_COPILOT, Resolver())
    assert p["title"] == "Residencial Barcelona x Município de Betim"
    assert p["actionTypeId"] == 66
    assert p["monetaryAmount"] == {"value": 1538313.83}
    assert (p["contingency"], p["probabilityType"], p["risk"]) == ("Active", "Success", {"id": 1})
    assert {k: p[k] for k in ("courtId", "justiceId", "levelId", "stateId", "cityId", "jurisdictionId")} == {
        "courtId": 170, "justiceId": 13, "levelId": 79, "stateId": 11, "cityId": 1417, "jurisdictionId": 1760}
    assert {"contactId": 2674, "isMainParticipant": True, "type": "PersonInCharge", "positionId": 6} in p["participants"]
    assert "distributionDate" not in p  # "NAO LOCALIZADO" nao e' valor


def test_localizacao_trabalhista_bate_com_o_modelo_9192():
    loc = build_localizacao({"cnj": "0011146-54.2026.5.03.0184", "comarca": "Belo Horizonte/MG",
                             "instancia": "1ª"}, Resolver())
    assert loc == {"courtId": 172, "justiceId": 15, "levelId": 91, "stateId": 11,
                   "cityId": 1411, "jurisdictionId": 1755}


def test_tabela_paginada_le_todas_as_paginas():
    class Paginado:
        def get_json(self, path, params=None):
            skip = (params or {}).get("$skip", 0)
            pagina = [{"id": i, "name": f"Tipo {i}"} for i in range(skip, min(skip + 30, 119))]
            return {"value": pagina, **({"@odata.nextLink": "x"} if skip + 30 < 119 else {})}

    assert FieldResolver(Paginado()).resolve_tipo_acao("Tipo 66") == 66


class ResolverCompleto(Resolver):
    from legalone_api_cadastro import STATIC_MAP as _S

    def resolve_court_panel(self, n):
        return self._S["court_panel"].get(n)

    def resolve_procedure(self, n):
        from legalone_field_resolver import _normalize
        return self._S["procedure"].get(_normalize(n))

    def resolve_responsabilidade(self, n):
        from legalone_field_resolver import _normalize
        return self._S["responsabilidade"].get(_normalize(n))

    def resolve_claim_type(self, n, nature_id=None):
        return {"Diferença Salarial": 24, "Honorários advocatícios": 52}.get(n)


def test_vara_procedimento_pedidos_e_campos_como_o_modelo_9192():
    dados = {**DADOS_COPILOT, "outros_dados": {
        **DADOS_COPILOT["outros_dados"], "vara": "46ª Vara do Trabalho de Belo Horizonte",
        "procedimento": "Rito Ordinário", "data_citacao": "27/11/2026", "responsabilidade": "Direta",
        "pedidos": "Diferença Salarial; Honorários advocatícios; Pedido inventado"}}
    fora = []
    p = build_lawsuit_payload(dados, ResolverCompleto(), pedidos_fora=fora)
    assert fora == ["Pedido inventado"]  # vira aviso no e-mail, nao some calado
    assert p["courtPanel"] == {"id": 4} and p["courtPanelNumberText"] == "46"
    assert p["procedure"] == {"id": 5}
    # data da citacao nao e gravada (IA inventa); so vai para o e-mail
    assert p["customFields"] == [{"customFieldId": 3764, "listItemIdValue": 100}]
    assert [c["claim"]["id"] for c in p["claims"]] == [24, 52]  # fora do catalogo fica de fora
    assert p["claims"][0]["claimRatings"][0]["Rating"] == {"id": 1}  # "Principal", obrigatoria


def test_procedimento_civel_do_copilot():
    p = build_lawsuit_payload({**DADOS_COPILOT, "procedimento": "Procedimento Comum / Ação Ordinária"},
                              ResolverCompleto())
    assert p["procedure"] == {"id": 10}


def test_pedidos_e_campos_vao_pelas_rotas_proprias():
    from legalone_http_cadastro import completar_pela_api

    class Cliente:
        def __init__(self):
            self.chamadas = []

        def patch_json(self, path, body):
            self.chamadas.append(("PATCH", path, body))
            return 204, {}

        def post_json(self, path, body):
            self.chamadas.append(("POST", path, body))
            return 201, {}

        def get_json(self, path, params=None):
            if path.endswith("customfields"):
                return {"value": [{"id": 500, "customFieldId": 3655}]}
            return {"id": 1, "title": "T"}

    c = Cliente()
    avisos = completar_pela_api(c, 1, {
        "title": "T", "courtPanel": {"id": 4}, "monetaryAmount": {"value": 1},
        "claims": [{"claim": {"id": 24}}],
        "customFields": [{"customFieldId": 3655, "dateValue": "x"},
                         {"customFieldId": 3764, "listItemIdValue": 100}]})
    assert avisos == []
    assert ("POST", "Lawsuits/1/claims", {"claim": {"id": 24}}) in c.chamadas
    assert ("PATCH", "Lawsuits/1/customfields/500", {"dateValue": "x"}) in c.chamadas
    assert ("POST", "Lawsuits/1/customfields", {"customFieldId": 3764, "listItemIdValue": 100}) in c.chamadas
    assert not any("claims" in b for m, p, b in c.chamadas if p == "Lawsuits/1")


def test_pedido_casa_sem_conectivos():
    class Cat:
        def get_json(self, path, params=None):
            return {"value": [{"id": 7, "description": "Multa artigo 477 clt", "linksNature": []}]}

    assert FieldResolver(Cat()).resolve_claim_type("Multa do Artigo 477 da CLT") == 7


def test_pedidos_como_o_agente_manda_hoje():
    """Resposta real do agente no teste de 03/12/2026."""
    from legalone_api_payload import _pedidos

    class Cat:
        def get_json(self, path, params=None):
            return {"value": [{"id": i, "description": d, "linksNature": []} for i, d in
                              enumerate(["Horas Extras", "Adicional de Insalubridade",
                                         "Multa artigo 477 clt", "Honorários advocatícios"])]}

    r = FieldResolver(Cat())
    texto = ("Trabalhista: Horas Extras; Trabalhista: Adicional de Insalubridade; "
             "Trabalhista: Multa do art. 477 da CLT; Trabalhista: Honorários Advocatícios")
    assert [r.resolve_claim_type(p["pedido"]) for p in _pedidos(texto)] == [0, 1, 2, 3]


def test_resumo_da_ia_para_o_advogado_conferir():
    from legalone_api_payload import resumo_da_ia
    r = dict(resumo_da_ia({"pedidos": "x", "outros_dados": {
        "pedidos": "Trabalhista: Horas Extras; Reflexos", "vara": "5ª Vara do Trabalho",
        "data_citacao": "20/11/2026", "responsabilidade": "NAO LOCALIZADO"}}))
    assert r["Pedidos"] == "x"  # nivel de cima ganha, como no payload
    assert r["Vara"] == "5ª Vara do Trabalho" and "Responsabilidade" not in r
    assert r["Data da citação"].startswith("20/11/2026 (NAO gravada")
