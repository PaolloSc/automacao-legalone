from automacao_legalone_completa import AutomacaoLegalOne
from forms_mapping import MAPEAMENTO_POR_TIPO

falta = AutomacaoLegalOne._falta_contrato_honorarios


def test_cadastro_inicial_sem_contrato_bloqueia():
    assert falta({}, "CADASTRO_INICIAL")
    assert falta({"contrato_honorarios": "  "}, "GENERICO")


def test_cadastro_inicial_com_contrato_segue():
    assert not falta({"contrato_honorarios": "Hon - 0000080/001"}, "CADASTRO_INICIAL")
    assert not falta({"negociacao_contrato": "Hon - 0000080/001"}, "GENERICO")


def test_outros_tipos_nao_exigem_contrato():
    for tipo in ("DECISAO", "RECURSO", "ARQUIVAMENTO"):
        assert not falta({}, tipo)


def test_mapping_obrigatorio_so_no_cadastro_inicial():
    def regra(tipo):
        return next(c for c in MAPEAMENTO_POR_TIPO[tipo] if c.campo == "contrato_honorarios")
    assert regra("CADASTRO INICIAL").obrigatorio
    assert not regra("RECURSO").obrigatorio
