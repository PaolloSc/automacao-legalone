import pytest

from legalone_cadastro import _instancia_para_superiores

STJ, STF, CNJ_ORG = "0099001-90.2026.3.00.0000", "0099001-90.2026.1.00.0000", "0099001-90.2026.2.00.0000"
TJMG = "1105840-62.2026.8.13.0024"


@pytest.mark.parametrize("cnj,esperado", [(STJ, "STJ"), (STF, "STF"), (CNJ_ORG, "CNJ")])
def test_superiores_com_instancia_de_grau_deriva_do_cnj(cnj, esperado):
    # catalogo de Instancia com Justica 'Superiores' = CJF, CNJ, STF, STJ (ao vivo 15/12/2026);
    # '2º Grau' do Forms nao existe ali e o campo ficava vazio
    assert _instancia_para_superiores("Superiores", "2º Grau", cnj) == esperado
    assert _instancia_para_superiores("Superiores", "", cnj) == esperado


def test_instancia_valida_do_forms_e_mantida():
    assert _instancia_para_superiores("Superiores", "STJ", STJ) is None
    assert _instancia_para_superiores("Superiores", "stj", STJ) is None
    assert _instancia_para_superiores("Superiores", "CJF", STJ) is None  # CJF nao tem J no CNJ: respeita o Forms


def test_nao_superiores_ou_sem_como_derivar_nao_mexe():
    assert _instancia_para_superiores("Justiça Estadual", "2º Grau", TJMG) is None
    assert _instancia_para_superiores("Superiores", "2º Grau", TJMG) is None  # J=8: nao e' tribunal superior
    assert _instancia_para_superiores("Superiores", "2º Grau", "") is None
    assert _instancia_para_superiores(None, "2º Grau", STJ) is None
