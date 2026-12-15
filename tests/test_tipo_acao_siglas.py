import pytest

from legalone_cadastro import SIGLAS_TIPO_ACAO, _tipo_acao_por_sigla

# Catalogo real de 'Tipo de ação' dos recursos, lido do LegalOne em 15/12/2026:
# GET /config/AcoesRecursosIncidentesProcesso/LookupTipoAcaoRecInc?idTipo=1&term=&pageSize=500
# (Count=23). Se o catalogo mudar, atualizar aqui E o mapa de siglas.
CATALOGO = {
    "Agravo", "Agravo de instrumento", "Agravo de instrumento em agravo de petição",
    "Agravo de instrumento em recurso de revista", "Agravo de instrumento em recurso ordinário",
    "Agravo de petição", "Agravo em Recurso Especial", "Agravo em Recurso Extraordinário",
    "Agravo Interno", "Agravo Regimental", "Apelação", "Embargos de Declaração",
    "Embargos de Divergência", "Embargos infringente", "Recurso Administrativo",
    "Recurso de Revista", "Recurso em Sentido Estrito", "Recurso Especial",
    "Recurso Extraordinário", "Recurso Inominado", "Recurso Ordinário",
    "Requerimento de efeito suspensivo em Recurso Especial",
    "Tutelas de Urgência Antecipada e Cautelar Requeridas em Caráter Antecedente",
}


def test_todo_destino_do_mapa_existe_no_catalogo_real():
    fora = {s: n for s, n in SIGLAS_TIPO_ACAO.items() if n not in CATALOGO}
    assert not fora, f"siglas apontando p/ nome que nao existe no catalogo: {fora}"


@pytest.mark.parametrize("entrada,esperado", [
    ("REsp", "Recurso Especial"), ("resp", "Recurso Especial"), ("R.Esp.", "Recurso Especial"),
    ("AREsp", "Agravo em Recurso Especial"), ("RE", "Recurso Extraordinário"),
    ("ARE", "Agravo em Recurso Extraordinário"), ("EREsp", "Embargos de Divergência"),
    ("AgInt", "Agravo Interno"), ("AgRg", "Agravo Regimental"), ("EDcl", "Embargos de Declaração"),
    ("AI", "Agravo de instrumento"), ("RR", "Recurso de Revista"), ("RO", "Recurso Ordinário"),
])
def test_sigla_vira_nome_do_catalogo(entrada, esperado):
    assert _tipo_acao_por_sigla(entrada) == esperado


def test_o_que_nao_e_sigla_passa_intacto():
    # nome por extenso, texto livre e valor vazio nao mudam
    for v in ("Recurso Especial", "Apelação", "Embargos de Declaração no REsp", ""):
        assert _tipo_acao_por_sigla(v) == v
    assert _tipo_acao_por_sigla(None) is None
