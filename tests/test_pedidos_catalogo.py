"""Pedidos da peticao -> nomes do catalogo do Legal One (a API so aceita nome do catalogo)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

import pedidos_catalogo as pc


class Brain:
    def __init__(self, resposta=None, erro=None):
        self.resposta, self.erro, self.prompts = resposta, erro, []

    def ask(self, prompt, system=None, **kw):
        self.prompts.append(prompt)
        if self.erro:
            raise self.erro
        return self.resposta


def _j(*nomes):
    return json.dumps({"pedidos": list(nomes)})


def test_o_catalogo_embutido_tem_os_pedidos_trabalhistas():
    assert len(pc.CATALOGO) > 200 and "Horas extras e reflexos" in pc.CATALOGO and "Justiça gratuita" in pc.CATALOGO


def test_devolve_a_grafia_do_catalogo_mesmo_se_o_modelo_mudar_caixa_ou_acento():
    b = Brain(_j("horas extras e reflexos", "JUSTICA GRATUITA"))
    assert pc.escolher("texto da peca", b) == ["Horas extras e reflexos", "Justiça gratuita"]


def test_nome_inventado_ou_com_valor_junto_nao_passa():
    b = Brain(_j("Horas extras e reflexos (R$ 10.000,00)", "Pedido que nao existe", "Danos Morais"))
    assert pc.escolher("texto", b) == ["Danos Morais"]


def test_sem_repeticao_e_na_ordem_em_que_o_modelo_listou():
    b = Brain(_j("Danos Morais", "Horas Extras", "danos morais"))
    assert pc.escolher("texto", b) == ["Danos Morais", "Horas Extras"]


def test_o_prompt_leva_o_catalogo_inteiro_e_a_peca():
    b = Brain(_j())
    pc.escolher("DOS PEDIDOS: horas extras", b)
    p = b.prompts[0]
    assert "CATALOGO DE PEDIDOS" in p and "Horas extras e reflexos" in p and "DOS PEDIDOS: horas extras" in p


@pytest.mark.parametrize("brain", [Brain(erro=RuntimeError("fora")), Brain("nao e json"), Brain('{"pedidos": "x"}'), Brain('{"outro": []}')])
def test_falha_devolve_none_e_nao_derruba_nada(brain):
    assert pc.escolher("texto", brain) is None


def test_modelo_que_nao_acha_nada_devolve_lista_vazia():
    assert pc.escolher("texto", Brain(_j())) == []


def test_texto_vazio_nao_chama_o_modelo():
    b = Brain(_j("Danos Morais"))
    assert pc.escolher("   ", b) == [] and b.prompts == []


def test_o_que_o_resolvedor_exige_casa_com_o_catalogo():
    """Os nomes devolvidos passam pelo mesmo parser do cadastro (_pedidos) sem alterar o nome."""
    from legalone_api_payload import _pedidos
    nomes = pc.escolher("t", Brain(_j("Horas extras e reflexos", "Justiça gratuita")))
    assert [p["pedido"] for p in _pedidos("; ".join(nomes))] == nomes
