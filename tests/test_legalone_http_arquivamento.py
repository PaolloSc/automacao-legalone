"""Testes unitarios para arquivar_processo_http (form HTTP interno + IsEncerrado)."""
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
    def __init__(self, lookups=None, post_resp=None):
        self.lookups = lookups or {}
        self.post_resp = post_resp or _Resp(302, "")
        self.gets = []
        self.posts = []

    def get(self, url, params=None, headers=None):
        self.gets.append((url, params))
        for k, rows in self.lookups.items():
            if k in url:
                return _Resp(200, data={"Rows": rows})
        return _Resp(200, data={"Rows": []})

    def post(self, url, data=None, headers=None):
        self.posts.append((url, data))
        return self.post_resp


class _Page:
    def __init__(self, lookups=None, post_resp=None, faltou=None):
        self.context = type("Ctx", (), {"request": _Req(lookups, post_resp)})()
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
        return "StatusId=9&IsEncerrado=true&IsEncerrado=false"


class _Client:
    def __init__(self, busca_rows, pos_post_resps):
        self.busca_rows = list(busca_rows)
        self.pos_post = list(pos_post_resps)
        self.calls = []

    def get_json(self, path, params=None):
        self.calls.append((path, params))
        if path == "Lawsuits":
            return {"value": self.busca_rows}
        return self.pos_post.pop(0) if self.pos_post else {}


class _Resolver:
    def __init__(self, status_id=9, phase_id=14, rt_id=4, res_id=2):
        self._status = status_id
        self._phase = phase_id
        self._rt = rt_id
        self._res = res_id

    def resolve_status(self, nome):
        return self._status if "arquiv" in nome.lower() else None

    def resolve_fase(self, nome):
        return self._phase if "arquiv" in nome.lower() else None

    def resolve_result_type(self, nome):
        return self._rt if "senten" in h._norm(nome) else None

    def resolve_result(self, nome):
        return self._res if "exito" in h._norm(nome) else None


class _CadApi:
    def __init__(self, client, resolver=None):
        self.client = client
        self.resolver = resolver or _Resolver()


DADOS_ARQ = {
    "cnj": "0001666-68.2012.5.03.0111",
    "outros_dados": {
        "data_arquivamento": "03/12/2026",
        "data_resultado": "01/12/2026",
        "data_sentenca": "28/11/2026",
        "tipo_resultado": "Sentença",
        "resultado": "Êxito Total",
        "motivo_resultado": "Ausência de prova",
    },
}


def test_arquiva_pelo_form_marca_encerrado_e_confirma_pela_api():
    page = _Page(lookups={
        "LookupReasonForResult": [{"Id": 14, "Value": "Ausência de prova"}],
    })
    client = _Client(
        busca_rows=[{"id": 9006, "folder": "Proc - 9006"}],
        pos_post_resps=[{"id": 9006, "folder": "Proc - 9006", "closed": True, "statusId": 9}],
    )
    r = h.arquivar_processo_http(page, DADOS_ARQ, _CadApi(client), _atrasos_pos_post=(0.0,), _sleep=lambda _: None)

    assert r == {"sucesso": True, "estado": "OK", "id": 9006, "pasta": "Proc - 9006", "erro": None}
    assert page.goto_urls == [f"{h.EDIT_URL}/9006"]
    assert page.filled["encerrado"] is True
    assert page.filled["campos"]["StatusId"] == "9"
    assert page.filled["campos"]["FaseId"] == "14"
    assert page.filled["campos"]["DataBaixa"] == "03/12/2026"
    assert page.filled["campos"]["DataEncerramento"] == "03/12/2026"
    assert page.filled["campos"]["DataResultado"] == "01/12/2026"
    assert page.filled["campos"]["DataSentenca"] == "28/11/2026"
    assert page.filled["campos"]["TipoResultadoId"] == "4"
    assert page.filled["campos"]["ResultadoId"] == "2"
    assert page.filled["campos"]["MotivoResultadoId"] == "14"
    assert len(page.context.request.posts) == 1
    assert page.context.request.posts[0][0] == f"{h.EDIT_URL}/9006"


def test_classificacao_por_pedido_devolve_nao_se_aplica_sem_tocar_no_form():
    page = _Page()
    client = _Client([{"id": 9006}], [])
    dados = {**DADOS_ARQ, "outros_dados": {**DADOS_ARQ["outros_dados"], "situacao_pedido": "Deferido"}}
    r = h.arquivar_processo_http(page, dados, _CadApi(client))

    assert not r["sucesso"] and r["estado"] == "NAO_SE_APLICA"
    assert page.goto_urls == []
    assert page.context.request.posts == []


def test_motivo_nao_resolvido_falha_antes_de_postar():
    page = _Page(lookups={"LookupReasonForResult": []})
    client = _Client([{"id": 9006}], [])
    r = h.arquivar_processo_http(page, DADOS_ARQ, _CadApi(client))

    assert not r["sucesso"] and r["estado"] == "FALHOU_ANTES"
    assert "motivo_resultado" in r["erro"]
    assert page.context.request.posts == []


def test_erro_validacao_html_pos_post_devolve_falhou_antes():
    html = '<div class="validation-summary-errors"><ul><li>Data de baixa obrigatoria</li></ul></div>'
    page = _Page(
        lookups={"LookupReasonForResult": [{"Id": 14, "Value": "Ausência de prova"}]},
        post_resp=_Resp(200, html),
    )
    client = _Client([{"id": 9006}], [{"id": 9006, "closed": False}])
    r = h.arquivar_processo_http(page, DADOS_ARQ, _CadApi(client), _atrasos_pos_post=(0.0,), _sleep=lambda _: None)

    assert not r["sucesso"] and r["estado"] == "FALHOU_ANTES"
    assert "Data de baixa obrigatoria" in r["erro"]


def test_sem_erro_html_mas_api_nao_confirma_closed_devolve_incerto():
    page = _Page(
        lookups={"LookupReasonForResult": [{"Id": 14, "Value": "Ausência de prova"}]},
        post_resp=_Resp(200, "<html>ok</html>"),
    )
    client = _Client([{"id": 9006}], [{"id": 9006, "closed": False}])
    r = h.arquivar_processo_http(page, DADOS_ARQ, _CadApi(client), _atrasos_pos_post=(0.0,), _sleep=lambda _: None)

    assert not r["sucesso"] and r["estado"] == "INCERTO"


def _arquiva_simples(outros):
    cli = _Client([{"id": 77, "folder": "Proc - 0000077"}], [{"closed": True, "folder": "Proc - 0000077"}])
    page = _Page()
    dados = {"cnj": "0001666-68.2012.5.03.0111", "outros_dados": {"data_arquivamento": "03/12/2026", **outros}}
    r = h.arquivar_processo_http(page, dados, _CadApi(cli), _sleep=lambda s: None)
    return r, page.filled["campos"]


def test_arquivamento_simples_grava_honorarios_a_favor_do_escritorio():
    r, campos = _arquiva_simples({"honorarios_favor_escritorio": "Sim",
                                  "valor_honorarios_favor_escritorio": "1500,00"})
    assert r["sucesso"] is True
    assert campos["ValorHonorarios.Value"] == "1500,00"


def test_arquivamento_simples_sem_honorarios_nao_grava_valor():
    _, campos = _arquiva_simples({"honorarios_favor_escritorio": "Nao",
                                  "valor_honorarios_favor_escritorio": "1500,00"})
    assert "ValorHonorarios.Value" not in campos
