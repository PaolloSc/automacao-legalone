"""Login do Legal One com a tela nova (30/10/2026).

signon.thomsonreuters.com so' repassa para o Auth0 (identifier -> password),
com o e-mail vazio. O robo preenchia a senha na tela antiga, dormia 8s e
retornava True parado no Auth0. Agora: repassa pelo #SignIn e so' da login
como feito quando volta para a app.
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import legalone_cadastro as lc
from legalone_cadastro import LegalOneCadastro, url_logada_legalone


def _bot(url):
    bot = object.__new__(LegalOneCadastro)
    bot.page = MagicMock()
    bot.page.url = url
    bot.username = "robo@x"
    return bot


def test_url_logada():
    assert url_logada_legalone("https://carvalhofurtadoadv.novajus.com.br/processos/processos/create")
    assert url_logada_legalone("https://firm.legalone.com.br/home")
    assert not url_logada_legalone("https://auth.thomsonreuters.com/u/login/password?state=x")
    assert not url_logada_legalone("https://signon.thomsonreuters.com/?productId=L1NJ")
    assert not url_logada_legalone("https://login.novajus.com.br/OnePass/LoginOnePass/?returnUrl=x")
    assert not url_logada_legalone("")
    # porta explicita e dominio falso
    assert url_logada_legalone("https://firm.legalone.com.br:443/home")
    assert not url_logada_legalone("https://xnovajus.com.br/home")
    assert not url_logada_legalone("https://novajus.com.br.evil.com/home")


def test_signon_repassa_para_auth0_sem_digitar_senha():
    bot = _bot("https://signon.thomsonreuters.com/?productId=L1NJ")
    bot._passar_do_signon_para_auth0()
    bot.page.fill.assert_called_once_with("#Username", "robo@x", timeout=10000)
    bot.page.click.assert_called_once_with("#SignIn", timeout=10000)
    bot.page.wait_for_url.assert_called_once()


def test_fora_do_signon_nao_mexe():
    bot = _bot("https://auth.thomsonreuters.com/u/login/identifier")
    bot._passar_do_signon_para_auth0()
    bot.page.fill.assert_not_called()
    bot.page.click.assert_not_called()


def test_parado_no_auth0_nao_conta_como_logado(monkeypatch):
    def proibido(_):
        raise AssertionError("time.sleep congela page.url no Playwright sync")
    monkeypatch.setattr(lc.time, "sleep", proibido)
    bot = _bot("https://auth.thomsonreuters.com/u/login/password")
    assert bot._aguardar_volta_ao_legalone(timeout=0.01) is False
    # ponto-chave: espera pelo Playwright (processa eventos), nunca time.sleep
    bot.page.wait_for_timeout.assert_called_with(1000)


def test_voltou_para_app_conta_como_logado():
    bot = _bot("https://carvalhofurtadoadv.novajus.com.br/home")
    assert bot._aguardar_volta_ao_legalone(timeout=1) is True
