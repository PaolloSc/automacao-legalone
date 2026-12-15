from legalone_cadastro import _escolher_tipo_consulta, _ranquear_tipos_consulta

TJMG = ["Consulta Unificada - Número CNJ", "E-Proc 1º Grau", "E-Proc 2º Grau",
        "JPe - Themis - 1º Grau - Número Processo", "JPe - Themis - 2º Grau - Número Processo",
        "PJe - Consulta Unificada", "PJe - Login e Senha", "PJe - Recursal",
        "Precatórios - Beneficiário", "Projudi - Número CNJ",
        "Projudi - Número do Processo", "Projudi - Recurso - Número de Processo"]


def test_tjmg_prefere_numero_cnj_e_nao_poe_jpe_na_frente():
    # ao vivo (15/12): Projudi-CNJ habilita o botao; Consulta Unificada pede
    # instancia; JPe pede tribunal/comarca/ano/complemento (botao nunca habilita)
    r = _ranquear_tipos_consulta(TJMG, '2')
    assert r[:2] == ["Consulta Unificada - Número CNJ", "Projudi - Número CNJ"]
    assert r.index("JPe - Themis - 2º Grau - Número Processo") >= 2  # nunca antes das CNJ
    assert "JPe - Themis - 1º Grau - Número Processo" not in r


def test_tjmg_1grau_nao_pega_2grau():
    assert "JPe - Themis - 2º Grau - Número Processo" not in _ranquear_tipos_consulta(TJMG, '1')


def test_sem_grau_pega_numero_sem_grau_explicito():
    assert _escolher_tipo_consulta(TJMG, '') == "Consulta Unificada - Número CNJ"


def test_nunca_login_e_senha_nem_sem_numero():
    assert _escolher_tipo_consulta(["PJe - Login e Senha", "Esaj - 2º Grau"], '2') == ''


def test_tjsp_antigo_continua():
    assert _escolher_tipo_consulta(["E-SAJ - 2º Grau - Número do Processo", "E-SAJ - 1º Grau - Número do Processo"], '2') \
        == "E-SAJ - 2º Grau - Número do Processo"


STJ = ["Consulta Publica - Número do Processo", "Consulta Publica - Número Origem",
       "Consulta Publica - NUP", "Consulta Publica - Registro STJ"]


def test_stj_pega_consulta_publica_por_numero_do_processo():
    # STJ nao tem grau no texto; regra antiga exigia igualdade exata e falhava
    for grau in ('', '1', '2'):
        assert _escolher_tipo_consulta(STJ, grau) == "Consulta Publica - Número do Processo"


def test_tjsp_real_2grau():
    tipos = ["E-SAJ - 2º Grau - Login e Senha", "E-SAJ - 2º Grau - Níveis de Recurso",
             "E-SAJ - 2º Grau - Número do Processo", "E-SAJ - Colégio Recursal/Turma de Uniformização - Número do Processo",
             "Número do Processo"]
    assert _escolher_tipo_consulta(tipos, '2') == "E-SAJ - 2º Grau - Número do Processo"
