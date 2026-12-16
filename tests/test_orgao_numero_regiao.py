import pytest

from legalone_cadastro import LegalOneCadastro

bot = object.__new__(LegalOneCadastro)

TRT9 = "Tribunal Regional do Trabalho da 9ª Região"
# Lista que o LegalOne devolve para a busca 'Tribunal Regional do': so' as 10
# primeiras em ordem alfabetica (ao vivo, 15/12/2026) — a 9ª nao esta nela.
LISTA_TRUNCADA = [f"Tribunal Regional do Trabalho da {n}ª Região" for n in range(10, 20)]


def test_nao_escolhe_19a_regiao_quando_o_dado_e_9a():
    # antes: 'da 19ª' vencia por semelhanca 0.99 e o recurso era gravado no TRT errado
    vetadas = [t for t in LISTA_TRUNCADA if not bot._compartilha_identidade([TRT9], t)]
    assert vetadas == LISTA_TRUNCADA


@pytest.mark.parametrize("candidato,opcao", [
    (TRT9, "Tribunal Regional do Trabalho da 9ª Região"),
    ("Tribunal Regional do Trabalho da 19ª Região", "Tribunal Regional do Trabalho da 19ª Região"),
    ("2º Grau", "2º Grau"),
    ("Tribunal Regional do Trabalho", "Tribunal Regional do Trabalho da 9ª Região"),   # sem numero: nao veta
    ("Vara do Trabalho de Betim", "2ª Vara do Trabalho de Betim"),                       # idem
    ("2ª Vara do Trabalho de Betim", "2ª Vara do Trabalho de Betim - Gabinete 10"),      # numero em comum
])
def test_numero_igual_ou_ausente_nao_veta(candidato, opcao):
    assert bot._compartilha_identidade([candidato], opcao)


def test_busca_tenta_o_nome_completo_primeiro_quando_tem_numero():
    # o nome completo devolve so' a opcao certa; as buscas curtas devolvem as 10 primeiras
    b = LegalOneCadastro._prefixos_busca_lookup(TRT9)
    assert b[0] == TRT9
    assert b[-1] is None                      # ultimo recurso continua sendo a lista inteira
    assert "Trabalho 9ª" in b                 # e as buscas antigas continuam depois


def test_sem_numero_a_ordem_das_buscas_nao_muda():
    b = LegalOneCadastro._prefixos_busca_lookup("Tribunal de Justiça do Estado de São Paulo")
    assert b[0] != "Tribunal de Justiça do Estado de São Paulo"
    assert b == ["São Paulo", "Tribunal de Justiça", "Tribunal de", "Trib", None]
