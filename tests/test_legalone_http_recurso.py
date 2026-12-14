"""Testes unitarios para cadastrar_recurso_http (form HTTP interno + GET /Appeals)."""
import legalone_http_cadastro as h


class _Resp:
    def __init__(self, status=200, text="", data=None):
        self.status = status
        self.ok = 200 <= status < 300
        self._text = text
        self._data = data

    def text(self):
        return self._text

    def json(self):
        return self._data


class _Req:
    def __init__(self, post_resp=None):
        self.post_resp = post_resp or _Resp(302, "")
        self.posts = []

    def post(self, url, data=None, headers=None):
        self.posts.append((url, data))
        return self.post_resp


class _Page:
    def __init__(self, post_resp=None, faltou=None):
        self.context = type("Ctx", (), {"request": _Req(post_resp)})()
        self.faltou = list(faltou or [])
        self.goto_urls = []
        self.filled = None

    def goto(self, url, **kw):
        self.goto_urls.append(url)

    def wait_for_selector(self, sel, **kw):
        return True

    def evaluate(self, script, arg=None):
        if arg is not None:
            self.filled = arg
            return self.faltou
        return "NumeroCNJ=4105424-55.2026.8.26.0000&Areas[0].AreaId=6"


class _Client:
    def __init__(self, lawsuits_rows, appeals_resps, patch_status=204):
        self.lawsuits_rows = list(lawsuits_rows)
        self.appeals_resps = list(appeals_resps)
        self.patch_status = patch_status
        self.patches = []

    def get_json(self, path, params=None):
        if path == "Lawsuits":
            return {"value": self.lawsuits_rows}
        if path.endswith("/participants"):
            return [{"type": "Customer", "contactId": 1023, "contactName": "Cliente X", "positionId": 1, "isMainParticipant": True},
                    {"type": "OtherParty", "contactId": 1883, "contactName": "Contrario Y", "positionId": 2, "isMainParticipant": True}]
        if path == "Appeals":
            rows = self.appeals_resps.pop(0) if self.appeals_resps else []
            return {"value": rows}
        return {}

    def patch_json(self, path, body):
        self.patches.append((path, body))
        return self.patch_status, {}


class _Resolver:
    def __getattr__(self, name):
        return lambda *a, **kw: None


class _CadApi:
    default_status_id = 1
    default_office_id = 1

    def __init__(self, client):
        self.client = client
        self.resolver = _Resolver()

    def _extrair_pedidos(self, dados):
        return []


DADOS_REC = {
    "cnj": "0001666-68.2012.5.03.0111",
    "outros_dados": {
        "cnj_recurso": "4105424-55.2026.8.26.0000",
        "natureza": "Cível",
        "data_distribuicao": "03/12/2026",
        "numero_turma": "3",
        "observacoes": "Agravo de instrumento contra liminar",
    },
}


def test_cria_recurso_vinculado_com_area_e_confirma_em_appeals():
    page = _Page()
    client = _Client(
        lawsuits_rows=[{"id": 9006, "folder": "Proc - 9006"}],
        appeals_resps=[
            [],  # dedupe pre-check: nao existe ainda
            [{"id": 7701, "folder": "Rec - 7701", "relatedLitigationId": 9006}],
        ],
    )
    r = h.cadastrar_recurso_http(page, DADOS_REC, _CadApi(client), _atrasos_pos_post=(0.0,), _sleep=lambda _: None)

    assert r["sucesso"] is True and r["estado"] == "OK" and r["id"] == 7701 and r["pasta"] == "Rec - 7701"
    assert page.goto_urls == [f"{h.RECURSO_CREATE_URL}?MatterLinkId=9006&MatterId=9006"]
    assert page.filled is not None
    assert page.filled["area"] == "6"
    assert page.filled["campos"]["NumeroCNJ"] == "4105424-55.2026.8.26.0000"
    assert page.filled["campos"]["DataDistribuicao"] == "03/12/2026"
    assert page.filled["campos"]["NumeroVaraTurma"] == "3"
    assert page.filled["campos"]["DatacloudConfigurado_ProcessoEntitySchema_p3668_o.Id"] == "7"
    assert page.context.request.posts[0][0] == h.RECURSO_EDIT_URL


def test_recurso_ja_existente_nao_duplica():
    page = _Page()
    client = _Client(
        lawsuits_rows=[{"id": 9006}],
        appeals_resps=[[{"id": 7701, "relatedLitigationId": 9006}]],
    )
    r = h.cadastrar_recurso_http(page, DADOS_REC, _CadApi(client))

    # BLOQUEADO (nao FALHOU_ANTES): o navegador nao pode tentar criar de novo e duplicar.
    assert not r["sucesso"] and r["estado"] == "BLOQUEADO" and "ja existe" in r["erro"]
    assert page.goto_urls == []
    assert page.context.request.posts == []


def test_erro_html_devolve_falhou_antes_e_sem_confirmacao_devolve_incerto():
    html = '<div class="validation-summary-errors"><ul><li>Numero CNJ invalido</li></ul></div>'
    p_err = _Page(post_resp=_Resp(200, html))
    c_err = _Client([{"id": 9006}], [[], []])
    r_err = h.cadastrar_recurso_http(p_err, DADOS_REC, _CadApi(c_err), _atrasos_pos_post=(0.0,), _sleep=lambda _: None)
    assert not r_err["sucesso"] and r_err["estado"] == "FALHOU_ANTES" and "Numero CNJ invalido" in r_err["erro"]

    p_inc = _Page(post_resp=_Resp(200, "<html>ok</html>"))
    c_inc = _Client([{"id": 9006}], [[], []])
    r_inc = h.cadastrar_recurso_http(p_inc, DADOS_REC, _CadApi(c_inc), _atrasos_pos_post=(0.0,), _sleep=lambda _: None)
    assert not r_inc["sucesso"] and r_inc["estado"] == "INCERTO"


def test_cliente_do_recurso_vem_dos_participantes_da_origem():
    """Form de recurso exige Cliente.EnvolvidoId/PosicaoEnvolvidoId (achado ao vivo em 14/12/2026)."""
    page = _Page()
    client = _Client([{"id": 9006, "folder": "Proc - 9006"}],
                     [[], [{"id": 7701, "folder": "Rec - 7701", "relatedLitigationId": 9006}]])
    h.cadastrar_recurso_http(page, DADOS_REC, _CadApi(client), _atrasos_pos_post=(0.0,), _sleep=lambda _: None)
    campos = page.filled["campos"]
    assert campos["Cliente.EnvolvidoId"] == "1023"
    assert campos["Cliente.PosicaoEnvolvidoId"] == "1"
    assert campos["Cliente.EnvolvidoText"] == "Cliente X"
    assert campos["Contrario.EnvolvidoId"] == "1883"
    assert campos["Contrario.EnvolvidoText"] == "Contrario Y"


def test_classe_do_recurso_vem_de_tipo_classe_recurso():
    """O Copilot manda a classe em tipo_classe_recurso; antes so natureza/procedimento eram tentados."""
    from legalone_api_payload import build_appeal_payload

    class R:
        def __getattr__(self, name):
            return lambda *a, **kw: None

        def resolve_tipo_acao(self, nome):
            return {"agravo de instrumento": 29}.get(str(nome).strip().lower())

    p = build_appeal_payload({"cnj": "0001666-68.2012.5.03.0111", "natureza": "Cível",
                              "tipo_classe_recurso": "Agravo de instrumento"}, R(), related_lawsuit_id=9006)
    assert p["actionTypeId"] == 29
