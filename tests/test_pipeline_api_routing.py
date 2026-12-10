from automacao_legalone_completa import AutomacaoLegalOne, escolher_cadastro


def test_escolhe_api_quando_flag_ligada(monkeypatch):
    monkeypatch.setattr(
        "config_automacao.LEGALONE_API_CONFIG",
        {
            "use_api": True,
            "client_id": "x",
            "client_secret": "y",
            "token_url": "u",
            "base_url": "b",
            "default_status_id": "1",
            "default_area_id": "3",
            "timeout": 30,
        },
        raising=False,
    )
    assert escolher_cadastro() == "api"


def test_get_cad_api_reusa_mesma_instancia_entre_processos(monkeypatch):
    """Reaproveitar o client/resolver entre processos evita pegar token
    OAuth novo e re-buscar catalogos de sistema a cada cadastro — sem
    isso, o consumo de cota da API sobe ~2,3x sem necessidade."""
    monkeypatch.setattr(
        "config_automacao.LEGALONE_API_CONFIG",
        {
            "use_api": True,
            "client_id": "x",
            "client_secret": "y",
            "token_url": "u",
            "base_url": "b",
            "default_status_id": "1",
            "default_office_id": "1",
            "timeout": 30,
        },
        raising=False,
    )
    auto = AutomacaoLegalOne(config={"skip_email": True})
    primeira = auto._get_cad_api()
    segunda = auto._get_cad_api()
    assert primeira is segunda


def test_escolhe_browser_quando_flag_desligada(monkeypatch):
    monkeypatch.setattr(
        "config_automacao.LEGALONE_API_CONFIG",
        {
            "use_api": False,
            "client_id": "",
            "client_secret": "",
            "token_url": "u",
            "base_url": "b",
            "default_status_id": "",
            "default_area_id": "",
            "timeout": 30,
        },
        raising=False,
    )
    assert escolher_cadastro() == "browser"


def test_iniciar_recusa_fonte_de_email_desktop():
    import pytest
    from automacao_legalone_completa import AutomacaoLegalOne as A
    a = object.__new__(A)
    a.email_mode = "desktop"
    with pytest.raises(SystemExit, match="desktop"):
        a.iniciar()
