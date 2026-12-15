from legalone_cadastro import _candidatos_sem_uf


def test_cidade_barra_uf_vira_so_a_cidade_primeiro():
    # o 1o candidato e' o que se digita na busca; 'São Paulo/SP' nao achava nada
    assert _candidatos_sem_uf(["São Paulo/SP"]) == ["São Paulo", "São Paulo/SP"]
    assert _candidatos_sem_uf(["Betim/MG"]) == ["Betim", "Betim/MG"]


def test_uf_no_meio_do_texto():
    assert _candidatos_sem_uf(["Goiânia/GO (Vara Cível e de Arbitragem)"])[0] == "Goiânia (Vara Cível e de Arbitragem)"


def test_sem_uf_nao_muda_nada():
    assert _candidatos_sem_uf(["Belo Horizonte", "Tribunal de Justiça"]) == ["Belo Horizonte", "Tribunal de Justiça"]
    assert _candidatos_sem_uf(["S/A Indústria"]) == ["S/A Indústria"]  # 1 letra: nao e' UF
    assert _candidatos_sem_uf(["e/ou"]) == ["e/ou"]  # minuscula: nao e' UF


def test_varios_candidatos_mantem_ordem_sem_duplicar():
    assert _candidatos_sem_uf(["A/SP", "B"]) == ["A", "A/SP", "B"]
