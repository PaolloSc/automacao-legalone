from legalone_cadastro import APP_URL, LOGIN_URL, LegalOneCadastro


class FakeElement:
    def __init__(self, name, events):
        self.name = name
        self.events = events

    def click(self):
        self.events.append((self.name, "click"))

    def fill(self, value):
        self.events.append((self.name, "fill", value))


class FakePage:
    def __init__(self):
        self.events = []
        self.url = "https://carvalhofurtadoadv.novajus.com.br/"

    def wait_for_timeout(self, ms):
        self.events.append(("wait_ms", ms))

    def wait_for_selector(self, selector, timeout=0):
        self.events.append(("wait", selector, timeout))
        if selector == 'input#username, input[name="username"], input[type="email"]':
            return FakeElement("username", self.events)
        if selector == 'button._button-login-id, button[name="action"][type="submit"]':
            return FakeElement("email_submit", self.events)
        if selector == 'input#password, input[name="password"], input[type="password"]':
            return FakeElement("password", self.events)
        if selector == 'button._button-login-password, button[name="action"][type="submit"]':
            return FakeElement("password_submit", self.events)
        raise AssertionError(f"unexpected selector: {selector}")

    def wait_for_load_state(self, state, timeout=0):
        self.events.append(("load_state", state, timeout))


class FakeOldSignonPage:
    def __init__(self):
        self.events = []
        self.url = "https://login.thomsonreuters.com/legado"

    def wait_for_timeout(self, ms):
        # o redirect de volta ao Legal One acontece enquanto o robo espera
        self.events.append(("wait_ms", ms))
        self.url = "https://carvalhofurtadoadv.novajus.com.br/"

    def wait_for_selector(self, selector, timeout=0):
        self.events.append(("wait", selector, timeout))
        if selector == 'input#username, input[name="username"], input[type="email"]':
            raise TimeoutError("new auth field absent")
        if selector == 'input:visible':
            return FakeElement("old_username", self.events)
        if selector == 'input#password, input[name="password"], input[type="password"]':
            return FakeElement("new_password_after_old_username", self.events)
        if selector == 'input[type="password"]':
            return FakeElement("old_password", self.events)
        if selector == 'button._button-login-password, button[name="action"][type="submit"]':
            return FakeElement("new_password_submit", self.events)
        if selector == 'button[type="submit"], input[type="submit"]':
            return FakeElement("old_submit", self.events)
        raise AssertionError(f"unexpected selector: {selector}")

    def wait_for_load_state(self, state, timeout=0):
        self.events.append(("load_state", state, timeout))


def test_login_url_usa_entrada_estavel_do_tenant_sem_state_fixo():
    assert LOGIN_URL == "https://flpa.novajus.com.br/"  # acesso atualizado (03/12/2026)
    assert APP_URL == "https://carvalhofurtadoadv.novajus.com.br/"
    assert "state=" not in LOGIN_URL
    assert "signon.thomsonreuters.com" not in LOGIN_URL


class _PaginaEntrar:
    def __init__(self, url_depois_do_app):
        self.url, self.gotos, self._depois = "", [], url_depois_do_app

    def goto(self, url, **_):
        self.gotos.append(url)
        # o escritorio passa pelo signon por um instante antes de assentar (03/12)
        self.url = "https://signon.thomsonreuters.com/?x" if url == APP_URL else "https://flpa.novajus.com.br/home"

    def wait_for_timeout(self, ms):
        self.url = self._depois

    def title(self):
        return "Legal One"


def _cad_entrar(monkeypatch, url_depois_do_app):
    monkeypatch.setattr("legalone_cadastro.time.sleep", lambda *_a, **_k: None)
    relogio = iter(range(0, 10_000, 5))
    monkeypatch.setattr("legalone_cadastro.time.time", lambda: next(relogio))
    cad = LegalOneCadastro(username="u", password="p")
    cad.page = _PaginaEntrar(url_depois_do_app)
    cad._agentql_context = lambda *_a, **_k: None
    return cad


def test_entrar_loga_pelo_flpa_e_segue_no_escritorio(monkeypatch):
    cad = _cad_entrar(monkeypatch, "https://carvalhofurtadoadv.novajus.com.br/home")
    assert cad._entrar() is True
    assert cad.page.gotos == [LOGIN_URL, APP_URL]


def test_entrar_falha_se_escritorio_pedir_login_de_novo(monkeypatch):
    cad = _cad_entrar(monkeypatch, "https://auth.thomsonreuters.com/u/login/identifier?state=x")
    assert cad._entrar() is False


def test_login_com_sessao_que_entrou_sozinha_nao_e_erro(monkeypatch):
    """02/12 13:56: esperava #Username e o Legal One ja tinha entrado."""
    monkeypatch.setattr("legalone_cadastro.time.sleep", lambda *_a, **_k: None)
    cad = LegalOneCadastro(username="u", password="p")

    class Pagina:
        url = "https://firm.legalone.com.br/home"

        def wait_for_selector(self, *_a, **_k):
            raise TimeoutError("Page.fill: Timeout 10000ms exceeded.")

        def wait_for_load_state(self, *_a, **_k):
            pass

    cad.page = Pagina()
    assert cad.fazer_login() is True


def test_fazer_login_fluxo_auth0_email_depois_senha(monkeypatch):
    monkeypatch.setattr("legalone_cadastro.time.sleep", lambda *_args, **_kwargs: None)
    cad = LegalOneCadastro(username="seu_email@exemplo.com", password="senha")
    page = FakePage()
    cad.page = page

    assert cad.fazer_login() is True

    assert ("username", "fill", "seu_email@exemplo.com") in page.events
    assert ("email_submit", "click") in page.events
    assert ("password", "fill", "senha") in page.events
    assert ("password_submit", "click") in page.events
    assert page.events.index(("email_submit", "click")) < page.events.index(("password", "fill", "senha"))


def test_fazer_login_fallback_tela_legal_one_firm_antiga(monkeypatch):
    monkeypatch.setattr("legalone_cadastro.time.sleep", lambda *_args, **_kwargs: None)
    cad = LegalOneCadastro(username="seu_email@exemplo.com", password="senha")
    page = FakeOldSignonPage()
    cad.page = page

    assert cad.fazer_login() is True

    assert ("old_username", "fill", "seu_email@exemplo.com") in page.events
    assert ("new_password_after_old_username", "fill", "senha") in page.events
    assert ("new_password_submit", "click") in page.events
