from automacao_legalone_completa import aviso_monitoramento_descartado

DADOS = {"cnj": "0178733-23.2026.3.00.0000", "numero_pasta": "Proc - 0007473/021"}


def test_descartado_gera_aviso_com_cnj_pasta_e_acao():
    a = aviso_monitoramento_descartado({**DADOS, "monitoramento_selo": "NAO_SOLICITADO"})
    assert a["prefixo_assunto"].startswith("[SEM MONITORAMENTO]")
    assert "0178733-23.2026.3.00.0000" in a["html"] and "Proc - 0007473/021" in a["html"]
    assert "Ir para edição" in a["html"]          # o que a pessoa precisa fazer
    assert "NÃO SOLICITADO" in a["texto"].upper()


def test_sem_aviso_quando_ok_desconhecido_ou_ausente():
    for selo in ("SOLICITADO", "DESCONHECIDO", None, ""):
        assert aviso_monitoramento_descartado({**DADOS, "monitoramento_selo": selo}) is None
    assert aviso_monitoramento_descartado({}) is None
    assert aviso_monitoramento_descartado(None) is None
