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
