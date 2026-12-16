import json

import jurisprudencia as jp
import jurisprudencia_stj as jstj

RESP = {
    "sumulas": [{"sumula": "385", "situacao": "vigente", "enunciado": "Da anotação irregular em cadastro de proteção ao crédito, não cabe indenização por dano moral, quando preexistente legítima inscrição."},
                {"sumula": "1", "situacao": "cancelada", "enunciado": "Texto de sumula cancelada que nao vale mais."}],
    "temas": [{"tema": "952", "situacao": "Trânsito em Julgado", "questao": "Discute-se o reajuste por faixa etária.", "tese": "O reajuste de mensalidade de plano de saúde individual ou familiar fundado na mudança de faixa etária do beneficiário é válido desde que previsto em contrato."},
              {"tema": "9", "situacao": "Cancelado", "questao": "q", "tese": "tese cancelada"},
              {"tema": "10", "situacao": "Afetado", "questao": "q sem tese", "tese": ""}],
    "acordaos": [{"processo": "REsp 123", "orgao": "TERCEIRA TURMA", "data_julgamento": "01/02/2025", "ementa": "O dano moral decorrente de inscrição indevida em cadastro de inadimplentes é presumido (in re ipsa)."}],
}


class Resp:
    status_code = 200
    def json(self): return RESP


class Brain:
    def __init__(self, resposta):
        self.resposta, self.prompts = resposta, []

    def ask(self, prompt, system=None, **k):
        self.prompts.append((prompt, system))
        return self.resposta if isinstance(self.resposta, str) else json.dumps(self.resposta)


def _usar_kangal(monkeypatch):
    chamadas = []
    monkeypatch.setattr(jstj, "KEY", "k")
    monkeypatch.setattr(jstj.requests, "get", lambda url, **kw: chamadas.append((url, kw)) or Resp())
    return chamadas


def test_candidatos_so_vigentes_e_com_tese(monkeypatch):
    chamadas = _usar_kangal(monkeypatch)
    ids = [c["id"] for c in jstj.buscar("Danos morais")]
    assert ids == ["STJ-SUM-385", "STJ-TEMA-952", "STJ-REsp 123"]   # cancelada, tema cancelado e tema sem tese ficam de fora
    assert chamadas[0][1]["params"]["busca"] == "Danos morais" and chamadas[0][1]["headers"]["x-api-key"] == "k"


def test_sem_chave_ou_com_falha_nao_ha_candidato(monkeypatch):
    monkeypatch.setattr(jstj, "KEY", "")
    assert jstj.buscar("Danos morais") == []
    monkeypatch.setattr(jstj, "KEY", "k")
    def cai(*a, **k): raise OSError("fora do ar")
    monkeypatch.setattr(jstj.requests, "get", cai)
    assert jstj.buscar("Danos morais") == []


def test_analisa_pelo_stj_e_traduz_o_polo(monkeypatch):
    _usar_kangal(monkeypatch)
    resp = {"pedidos": [{"pedido": "Danos morais", "precedente": "STJ-SUM-385", "favorece": "reu",
                         "trecho": "não cabe indenização por dano moral, quando preexistente legítima inscrição"}]}
    b = Brain(resp)
    r = jp.analisar([{"pedido": "Danos morais", "valor": "R$ 8.000,00"}], "Autor", b, "texto", fonte=jstj.FONTE)
    assert r["fontes"][0]["posicao"] == "contraria" and r["grau_probabilidade"] == "Remota" and r["probabilidade"] == "Perda"
    assert "STJ" in b.prompts[-1][1] and "STJ-SUM-385" in b.prompts[-1][0]
    assert r["orgao"] == "STJ"
    r = jp.analisar([{"pedido": "Danos morais", "valor": "R$ 8.000,00"}], "Réu", Brain(resp), "texto", fonte=jstj.FONTE)
    assert r["fontes"][0]["posicao"] == "favoravel" and r["probabilidade"] == "Êxito"


def test_exige_trecho_literal_e_candidato_do_pedido(monkeypatch):
    _usar_kangal(monkeypatch)
    inventado = {"pedidos": [{"pedido": "Danos morais", "precedente": "STJ-SUM-385", "favorece": "autor", "trecho": "frase que a sumula nao tem em lugar nenhum"}]}
    assert jp.analisar([{"pedido": "Danos morais", "valor": "R$ 1,00"}], "Autor", Brain(inventado), "", fonte=jstj.FONTE) is None
    de_memoria = {"pedidos": [{"pedido": "Danos morais", "precedente": "STJ-SUM-999", "favorece": "autor", "trecho": "qualquer frase longa o bastante para passar"}]}
    assert jp.analisar([{"pedido": "Danos morais", "valor": "R$ 1,00"}], "Autor", Brain(de_memoria), "", fonte=jstj.FONTE) is None


def test_o_tst_continua_igual():
    assert jp.analisar([{"pedido": "danos morais", "valor": ""}], "Reclamante", Brain({"pedidos": []}), "") is None


def test_a_busca_usa_palavras_chave_dos_fatos(monkeypatch):
    buscas = []
    monkeypatch.setattr(jstj, "buscar", lambda q, k=8: buscas.append(q) or [])
    class B:
        def ask(self, prompt, system=None, **k):
            return json.dumps({"consultas": {"Danos morais": "vicio produto consumidor dano moral", "Outro": "x" * 300}})
    jp.analisar([{"pedido": "Danos morais", "valor": "R$ 1,00"}, {"pedido": "Outro", "valor": ""}], "Autor", B(), "o produto veio com defeito", fonte=jstj.FONTE)
    assert buscas[0] == "vicio produto consumidor dano moral"
    assert buscas[1] == "Outro"   # palavra-chave absurda (longa demais) nao vale: fica o nome do pedido


def test_sem_resposta_da_consulta_busca_pelo_nome_do_pedido(monkeypatch):
    buscas = []
    monkeypatch.setattr(jstj, "buscar", lambda q, k=8: buscas.append(q) or [])
    jp.analisar([{"pedido": "Danos morais", "valor": ""}], "Autor", Brain("isto nao e json"), "texto", fonte=jstj.FONTE)
    assert buscas == ["Danos morais"]
