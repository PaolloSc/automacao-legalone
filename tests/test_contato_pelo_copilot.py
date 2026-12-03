"""Forms extinto (03/12/2026): o cadastro/complemento de contato PF/PJ chega
pelo Copilot, que escreve "Pessoa Física" com acento e caixa mista."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from automacao_legalone_completa import AutomacaoLegalOne


def test_copilot_pessoa_fisica_vai_para_o_contato():
    auto = AutomacaoLegalOne.__new__(AutomacaoLegalOne)
    auto.stats = {"emails_recebidos": 0, "erros": 0}
    chamado = []
    auto._processar_contato = lambda email, dados: chamado.append(dados)
    auto._obter_outro_dado = lambda dados, *nomes, **kw: None
    auto.processar_email({"subject": "LegalOne - Dados Extraidos de Peticao", "sender": "x",
                          "dados_diretos": {"tipo_cadastro": "CADASTRO DE CONTATO",
                                            "tipo_entidade": "Pessoa Física",
                                            "cpf": "111.444.777-35", "nome": "FULANA DE TAL"}})
    assert chamado and chamado[0]["tipo_entidade"] == "PESSOA FISICA"


# Cadastro do processo leva junto a qualificacao das partes (03/12/2026): o robo
# completa o contato JA LIGADO ao processo, sem procurar por CPF (nao duplica).
from test_legalone_api_contato import CONTATO, Client
import legalone_api_contato as c


class ClienteDoProcesso(Client):
    def get_json(self, path, params=None):
        if path == "Lawsuits/9196/participants":
            return {"value": [{"contactId": 20, "type": "Customer", "isMainParticipant": True},
                              {"contactId": 77, "type": "OtherParty", "isMainParticipant": False}]}
        return super().get_json(path, params)


def test_qualificacao_completa_o_contato_ligado_ao_processo():
    cli = ClienteDoProcesso(CONTATO)
    dados = {"cnj": "x", "outros_dados": {
        "contato_cliente": {"nome": "Fulana de Tal", "cpf": "111.444.777-35", "telefone": "(31) 3333-4444"},
        "contato_contrario": {"nome": "Exemplo Ltda", "cnpj": "11.222.333/0001-81"}}}
    linhas = c.completar_partes(cli, 9196, dados)
    assert ("Individuals/20/phones", {"number": "(31) 3333-4444", "typeId": c.FONE_RESIDENCIAL,
                                      "isMainPhone": False}) in cli.posts
    assert not any(p in ("Individuals", "Companies") for p, _ in cli.posts)  # nada criado
    assert any("cliente" in l and "telefone" in l for l in linhas)
    assert any("contrario" in l and "nao achei" in l for l in linhas)


def test_cpf_diferente_do_contato_nao_mexe_em_nada():
    cli = ClienteDoProcesso(CONTATO)
    linhas = c.completar_partes(cli, 9196, {"contato_cliente": {"cpf": "529.982.247-25", "telefone": "3333-4444"}})
    assert not cli.posts and not cli.patches
    assert any("outra pessoa" in l for l in linhas)


def test_sem_qualificacao_nao_chama_a_api():
    assert c.completar_partes(None, 9196, {"cnj": "x"}) == []


def test_falha_ao_completar_partes_vira_linha_no_email_e_nao_quebra():
    auto = AutomacaoLegalOne.__new__(AutomacaoLegalOne)
    auto.brain = None

    class Quebra:
        def get_json(self, *a, **k):
            raise RuntimeError("API fora")
    dados = {"contato_cliente": {"cpf": "111.444.777-35"}}
    auto._completar_partes(9196, dados, Quebra())
    assert dados["_qa_warnings"] == ["Contatos das partes nao completados: RuntimeError: API fora"]
