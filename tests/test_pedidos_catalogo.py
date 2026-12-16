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


def _n(res):
    return [x["pedido"] for x in res]


def test_o_catalogo_embutido_tem_os_pedidos_trabalhistas():
    assert len(pc.CATALOGO) > 200 and "Horas extras e reflexos" in pc.CATALOGO and "Justiça gratuita" in pc.CATALOGO


def test_devolve_a_grafia_do_catalogo_mesmo_se_o_modelo_mudar_caixa_ou_acento():
    b = Brain(_j("horas extras e reflexos", "JUSTICA GRATUITA"))
    assert _n(pc.escolher("texto da peca", b)) == ["Horas extras e reflexos", "Justiça gratuita"]


def test_nome_inventado_ou_com_valor_junto_nao_passa():
    b = Brain(_j("Horas extras e reflexos (R$ 10.000,00)", "Pedido que nao existe", "Danos Morais"))
    assert _n(pc.escolher("texto", b)) == ["Danos Morais"]


def test_sem_repeticao_e_na_ordem_em_que_o_modelo_listou():
    b = Brain(_j("Danos Morais", "Horas Extras", "danos morais"))
    assert _n(pc.escolher("texto", b)) == ["Danos Morais", "Horas Extras"]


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
    nomes = _n(pc.escolher("t", Brain(_j("Horas extras e reflexos", "Justiça gratuita"))))
    assert [p["pedido"] for p in _pedidos("; ".join(nomes))] == nomes


# ---- valor de cada pedido: o modelo le, o CODIGO so' aceita valor que aparece na peca
PECA = "DOS PEDIDOS: a) horas extras e reflexos, no valor de R$ 10.000,00; b) danos morais, R$ 5.000,00; c) justica gratuita. Valor da causa R$ 15.000,00."


def _jv(*itens):
    return json.dumps({"pedidos": [{"nome": n, "valor": v} for n, v in itens]})


def test_cada_pedido_leva_o_valor_no_formato_padrao():
    b = Brain(_jv(("Horas extras e reflexos", "R$ 10.000,00"), ("Danos Morais", "5000.00"), ("Justiça gratuita", "")))
    r = pc.escolher(PECA, b)
    assert r == [{"pedido": "Horas extras e reflexos", "valor": "R$ 10.000,00"},
                 {"pedido": "Danos Morais", "valor": "R$ 5.000,00"},
                 {"pedido": "Justiça gratuita", "valor": ""}]


def test_valor_que_nao_aparece_na_peca_e_descartado_mas_o_pedido_fica():
    r = pc.escolher(PECA, Brain(_jv(("Horas extras e reflexos", "R$ 99.999,00"))))
    assert r == [{"pedido": "Horas extras e reflexos", "valor": ""}]


def test_valor_que_existe_na_peca_e_aceito_mesmo_sendo_o_da_causa():
    # nao ha como o codigo saber a que pedido o numero pertence: a tela mostra o valor e o advogado confere
    r = pc.escolher(PECA, Brain(_jv(("Danos Morais", "R$ 15.000,00"))))
    assert r[0]["valor"] == "R$ 15.000,00"   # aceito: o numero esta na peca; quem confere e' o advogado na tela


def test_valor_nao_numerico_vira_vazio():
    assert pc.escolher(PECA, Brain(_jv(("Danos Morais", "a apurar"))))[0]["valor"] == ""


def test_nome_como_string_simples_continua_valendo_sem_valor():
    assert pc.escolher(PECA, Brain(_j("Danos Morais"))) == [{"pedido": "Danos Morais", "valor": ""}]


def test_o_prompt_pede_o_valor_de_cada_pedido():
    b = Brain(_j())
    pc.escolher(PECA, b)
    assert "valor" in pc.SYSTEM.lower() and "nome" in pc.SYSTEM


def test_texto_do_campo_pedidos():
    r = [{"pedido": "Horas extras e reflexos", "valor": "R$ 10.000,00"}, {"pedido": "Justiça gratuita", "valor": ""}]
    assert pc.como_texto(r) == "Horas extras e reflexos | R$ 10.000,00; Justiça gratuita"


# --- uma natureza, um catalogo (a pagina atende Trabalhista, Civel e Empresarial)
def test_cada_natureza_tem_o_seu_catalogo():
    assert "Agravo de Instrumento" in pc.catalogo("Cível")[0] and "Horas extras e reflexos" not in pc.catalogo("Cível")[0]
    assert "Dissolução parcial da sociedade" in pc.catalogo("Empresarial")[0]
    assert pc.catalogo("Trabalhista")[0] is pc.CATALOGO
    assert pc.catalogo("Tributário") is None   # natureza sem catalogo gerado: o passo e' pulado, nao inventa


def test_escolher_usa_o_catalogo_da_natureza_e_o_prompt_o_mostra():
    b = Brain(_j("Agravo de Instrumento"))
    r = pc.escolher("a parte agrava de instrumento", b, "Cível")
    assert _n(r) == ["Agravo de Instrumento"] and "Agravo de Instrumento" in b.prompts[0] and "Horas extras e reflexos" not in b.prompts[0]
    assert pc.escolher("texto", Brain(_j("Horas extras e reflexos")), "Cível") == []   # nome de outra natureza nao vale
    assert pc.escolher("texto", Brain(_j("x")), "Tributário") is None
