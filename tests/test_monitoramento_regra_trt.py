from legalone_cadastro import escolher_card_monitoramento_trt as esc

CARDS = [
    "Tribunal Regional do Trabalho da 3ª Região\nConsulta Unificada - Numeração Única\nClasse: ATSum",
    "Tribunal Regional do Trabalho da 3ª Região\nPJe - 1° Grau\nClasse: ATSum",
]


def test_trt_1grau_escolhe_pje_1grau():
    assert esc("0012359-58.2026.5.03.0164", CARDS) == 1


def test_trt_origem_0000_exige_pje_2grau():
    assert esc("0016717-73.2026.5.03.0000", CARDS) == -1
    assert esc("0016717-73.2026.5.03.0000", CARDS + ["PJe - 2º Grau"]) == 2


def test_nao_trabalhista_ou_ambiguo_cai_no_brain():
    assert esc("1105840-62.2026.8.13.0024", CARDS) == -1
    assert esc("0012359-58.2026.5.03.0164", [CARDS[1], CARDS[1]]) == -1
