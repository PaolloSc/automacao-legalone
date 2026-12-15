import pytest

from legalone_cadastro import _classificar_selo_monitoramento

# Textos reais do painel 'Monitorar movimentações' na página do recurso (15/12/2026)
NAO_SOLICITADO = ("Monitorar movimentações\nParado\n\nMonitoramento não solicitado\n"
                  "Para solicitar monitoramento acesse a edição do recurso\nIr para edição")
NECESSITA_ACAO = "Monitorar movimentações\nNecessita ação"


@pytest.mark.parametrize("texto,esperado", [
    (NAO_SOLICITADO, "NAO_SOLICITADO"),
    (NECESSITA_ACAO, "SOLICITADO"),
    ("Monitorar movimentações\nMonitoramento configurado", "SOLICITADO"),  # TJMG real, 15/12/2026
    ("Monitorar movimentações\nAtivo", "DESCONHECIDO"),  # nunca visto: nao chuta
    ("", "DESCONHECIDO"),
    (None, "DESCONHECIDO"),
    ("Outra coisa qualquer", "DESCONHECIDO"),
])
def test_classifica_selo(texto, esperado):
    assert _classificar_selo_monitoramento(texto) == esperado


def test_nao_solicitado_vence_mesmo_com_a_palavra_monitoramento_antes():
    # 'Monitorar movimentações' aparece nos dois casos: so' a frase de descarte decide
    assert _classificar_selo_monitoramento(NAO_SOLICITADO) == "NAO_SOLICITADO"
