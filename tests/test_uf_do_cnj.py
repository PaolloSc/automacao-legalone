from legalone_cadastro import LegalOneCadastro as L


def test_uf_da_justica_estadual_sai_do_cnj():
    assert L._uf_do_cnj("1105840-62.2026.8.13.0024") == "MG"
    assert L._uf_do_cnj("4105424-55.2026.8.26.0000") == "SP"
    assert L._uf_do_cnj("5300618-93.2023.8.09.0051") == "GO"


def test_sem_uf_unica_devolve_none():
    # TRT/TRF/STJ cobrem varios estados (ou nenhum): nao adivinha
    for cnj in ("0010155-82.2025.5.03.0097", "1234567-89.2020.4.03.6100",
                "1234567-89.2020.3.00.0000", "", None, "123"):
        assert L._uf_do_cnj(cnj) is None
