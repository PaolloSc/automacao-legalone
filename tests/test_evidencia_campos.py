"""Evidencia por campo: o modelo cita o trecho; o CODIGO confere que o trecho existe no texto e sustenta o valor."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

import evidencia_campos as ev

TEXTO = ("EXMO. SR. JUIZ DA 2a VARA DO TRABALHO DE CONTAGEM/MG\n"
         "ANA EXEMPLO  SOUZA, brasileira, vem propor reclamatoria em face de METALURGICA IMAGINARIA LTDA, "
         "CNPJ 00.000.000/0001-00, e FRANQUIA EXEMPLO LIVROS E IDIOMAS LTDA.\n"
         "Processo anterior no 0010077-51.2026.5.03.0001. Da-se a causa o valor de R$ 54.669,06 (cinquenta e quatro mil).\n"
         "Marco Tulio Fonseca Furtado OAB/MG 36.959") * 3


class Brain:
    def __init__(self, resposta=None, erro=None):
        self.resposta, self.erro, self.prompts = resposta, erro, []

    def ask(self, prompt, system=None, **kw):
        self.prompts.append(prompt)
        if self.erro:
            raise self.erro
        return self.resposta


def _json(**trechos):
    return json.dumps({"itens": [{"campo": k, "trecho": v} for k, v in trechos.items()]})


# ---- suportado(): o trecho precisa SUSTENTAR o valor, nao so' existir
@pytest.mark.parametrize("campo,valor,trecho,ok", [
    ("cliente", "Ana Exemplo Souza", "ANA EXEMPLO  SOUZA, brasileira", True),          # caixa, acento e espaco duplo
    ("cliente", "Ana Exemplo Souza", "brasileira, vem propor reclamatoria", False),    # trecho real, mas nao tem o nome
    ("contrario", "Metalúrgica Imaginária Ltda", "em face de METALURGICA IMAGINARIA LTDA, CNPJ", True),
    ("outros_envolvidos", "Franquia Exemplo Livros e Idiomas Ltda.", "e FRANQUIA EXEMPLO LIVROS E IDIOMAS LTDA.", True),
    ("valor_causa", "R$ 54.669,06", "o valor de R$ 54.669,06 (cinquenta e quatro mil)", True),
    ("valor_causa", "54669.06", "o valor de R$ 54.669,06", True),                       # formatos diferentes, mesmo numero
    ("valor_causa", "R$ 64.840,00", "o valor de R$ 54.669,06", False),
    ("cnj", "0010077-51.2026.5.03.0001", "Processo anterior no 0010077-51.2026.5.03.0001", True),
    ("cnj", "0010077-51.2026.5.03.0002", "Processo anterior no 0010077-51.2026.5.03.0001", False),
    ("cidade_comarca", "Contagem/MG", "VARA DO TRABALHO DE CONTAGEM/MG", True),
    ("cidade_comarca", "Betim/MG", "VARA DO TRABALHO DE CONTAGEM/MG", False),
    ("advogado", "Marco Tulio Fonseca Furtado", "Marco Tulio Fonseca Furtado OAB/MG 36.959", True),
    ("advogado", "Marcelo Pinheiro Chagas", "Marco Tulio Fonseca Furtado OAB/MG 36.959", False),
])
def test_suportado(campo, valor, trecho, ok):
    assert ev.suportado(campo, valor, trecho) is ok


# ---- coletar(): so' fica o trecho que existe LITERALMENTE no texto e sustenta o valor
def test_trecho_literal_que_sustenta_o_valor_e_aceito():
    b = Brain(_json(cliente="ANA EXEMPLO  SOUZA, brasileira", valor_causa="valor de R$ 54.669,06"))
    r = ev.coletar(TEXTO, {"cliente": "Ana Exemplo Souza", "valor_causa": "R$ 54.669,06"}, b)
    assert set(r) == {"cliente", "valor_causa"} and "ANA EXEMPLO" in r["cliente"]


def test_trecho_parafraseado_que_nao_esta_no_texto_e_descartado():
    b = Brain(_json(cliente="a autora Ana Exemplo Souza, brasileira, propoe a acao"))   # nao esta no texto
    assert ev.coletar(TEXTO, {"cliente": "Ana Exemplo Souza"}, b) == {}


def test_trecho_vazio_ou_curto_demais_e_descartado():
    b = Brain(_json(cliente="", contrario="em face"))
    assert ev.coletar(TEXTO, {"cliente": "Ana Exemplo Souza", "contrario": "Metalurgica Imaginaria Ltda"}, b) == {}


def test_trecho_que_existe_mas_nao_sustenta_o_valor_e_descartado():
    b = Brain(_json(advogado="Marco Tulio Fonseca Furtado OAB/MG 36.959"))
    assert ev.coletar(TEXTO, {"advogado": "Marcelo Pinheiro Chagas"}, b) == {}


def test_campo_que_o_modelo_nao_devolveu_ou_nao_foi_pedido_nao_aparece():
    b = Brain(_json(cliente="ANA EXEMPLO  SOUZA, brasileira", cnj="0010077-51.2026.5.03.0001"))   # cnj nao foi pedido
    assert set(ev.coletar(TEXTO, {"cliente": "Ana Exemplo Souza", "contrario": "Metalurgica Imaginaria Ltda"}, b)) == {"cliente"}


@pytest.mark.parametrize("brain", [Brain(erro=RuntimeError("fora do ar")), Brain("nao e json"), Brain('{"itens": "x"}')])
def test_se_o_passo_de_evidencia_falha_devolve_none_e_nao_derruba_nada(brain):
    assert ev.coletar(TEXTO, {"cliente": "Ana Exemplo Souza"}, brain) is None


def test_sem_valores_nao_chama_o_modelo():
    b = Brain(_json())
    assert ev.coletar(TEXTO, {}, b) == {} and b.prompts == []


def test_o_prompt_exige_copia_literal_e_leva_os_valores_e_o_texto():
    b = Brain(_json())
    ev.coletar(TEXTO, {"cliente": "Ana Exemplo Souza"}, b)
    assert "LITERALMENTE" in b.prompts[0] and "Ana Exemplo Souza" in b.prompts[0] and "FRANQUIA EXEMPLO" in b.prompts[0]


# ---- LangChain: se o brain oferece o modelo estruturado, e' ele que responde (formato garantido); senao, JSON puro
class _Estruturado:
    def __init__(self, itens): self.itens = itens
    def invoke(self, msgs): return ev.Evidencias(itens=self.itens)


class _ModeloLC:
    def __init__(self, itens): self.itens, self.schema = itens, None
    def with_structured_output(self, schema):
        self.schema = schema; return _Estruturado(self.itens)


class BrainLC(Brain):
    def __init__(self, modelo, **kw):
        super().__init__(**kw); self.modelo = modelo
    def _chat_model_langchain(self): return self.modelo


def test_usa_a_saida_estruturada_do_langchain_quando_disponivel():
    m = _ModeloLC([ev.Evidencia(campo="cliente", trecho="ANA EXEMPLO  SOUZA, brasileira")])
    b = BrainLC(m, resposta=_json())          # o JSON puro estaria vazio: so' o LangChain traz o trecho
    assert set(ev.coletar(TEXTO, {"cliente": "Ana Exemplo Souza"}, b)) == {"cliente"}
    assert m.schema is ev.Evidencias and b.prompts == []


@pytest.mark.parametrize("modelo", [None, "quebra"])
def test_sem_langchain_ou_com_falha_nele_cai_no_json_puro(modelo):
    class Quebra:
        def with_structured_output(self, s): raise ImportError("langchain ausente")
    b = BrainLC(Quebra() if modelo == "quebra" else None, resposta=_json(cliente="ANA EXEMPLO  SOUZA, brasileira"))
    assert set(ev.coletar(TEXTO, {"cliente": "Ana Exemplo Souza"}, b)) == {"cliente"} and len(b.prompts) == 1


def test_advogado_com_nome_mais_curto_na_assinatura_conta_como_sustentado():
    # o valor e' o nome cadastrado (4 palavras); a peca assina "Marcello Leite": 2 palavras bastam para o advogado
    assert ev.suportado("advogado", "Marcello Silva Nunes Leite", "Marcello Leite - OAB/MG 111.111")
    assert not ev.suportado("advogado", "Marcello Silva Nunes Leite", "Leite Advogados Associados")   # 1 palavra: nao
    assert not ev.suportado("cliente", "Empresa Grande Ficticia Ltda", "Empresa Ltda")                 # outros campos seguem a regra de 60%
