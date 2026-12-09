"""Testes unitarios para registrar_decisao_http (form HTTP interno + lookups ao vivo)."""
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
        self.posts = []

    def get(self, url, params=None, headers=None):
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
        return "ResultadoId=2&MotivoResultadoId=14"


class _Client:
    def __init__(self, busca_rows, pos_post_resps):
        self.busca_rows = list(busca_rows)
        self.pos_post = list(pos_post_resps)

    def get_json(self, path, params=None):
        if path == "Lawsuits":
            return {"value": self.busca_rows}
        return self.pos_post.pop(0) if self.pos_post else {}


class _Resolver:
    def resolve_result_type(self, nome):
        return 4 if "senten" in h._norm(nome) else None

    def resolve_result(self, nome):
        return 2 if "exito" in h._norm(nome) else None

    def resolve_risk(self, nome):
        return 2 if "baix" in h._norm(nome) else None

    def resolve_phase(self, nome):
        return 5 if "decis" in h._norm(nome) else None


class _CadApi:
    def __init__(self, client):
        self.client = client
        self.resolver = _Resolver()


DADOS_DEC = {
    "cnj": "0001666-68.2012.5.03.0111",
    "outros_dados": {
        "tipo_resultado": "Sentença",
        "resultado": "Êxito Total",
        "motivo_resultado": "Ausência de prova",
        "data_resultado": "03/12/2026",
        "data_sentenca": "01/12/2026",
        "valor_acordo_condenacao": "12.500,00",
        "justificativa_nao_cobranca_honorarios_sucumbenciais": "Justica gratuita deferida",
    },
}


def test_registra_decisao_com_motivo_e_justificativa_e_confirma_pela_api():
    page = _Page(lookups={"LookupReasonForResult": [{"Id": 14, "Value": "Ausência de prova"}]})
    client = _Client(
        [{"id": 9006, "folder": "Proc - 9006"}],
        [{
            "id": 9006, "folder": "Proc - 9006",
            "resultType": {"id": 4}, "result": {"id": 2}, "resultReason": {"id": 14},
            "resultDate": "2026-12-03T00:00:00Z", "decisionDate": "2026-12-01T00:00:00Z",
        }],
    )
    r = h.registrar_decisao_http(page, DADOS_DEC, _CadApi(client), _atrasos_pos_post=(0.0,), _sleep=lambda _: None)

    assert r == {"sucesso": True, "estado": "OK", "id": 9006, "pasta": "Proc - 9006", "erro": None}
    assert page.goto_urls == [f"{h.EDIT_URL}/9006"]
    assert page.filled is not None
    assert page.filled["encerrado"] is False
    campos = page.filled["campos"]
    assert campos["TipoResultadoId"] == "4"
    assert campos["ResultadoId"] == "2"
    assert campos["MotivoResultadoId"] == "14"
    assert campos["DataResultado"] == "03/12/2026"
    assert campos["DataSentenca"] == "01/12/2026"
    assert campos["ValorAcordoCondenacao.Value"] == "12.500,00"
    assert campos["JustifiqueANaoCobrancaDeHonorariosSucumbenciais_ProcessoEntitySchema_p3665_o9006"] == "Justica gratuita deferida"


def test_decisao_com_campo_grade_pedidos_devolve_nao_se_aplica():
    page = _Page()
    client = _Client([{"id": 9006}], [])
    outros = dict(DADOS_DEC["outros_dados"])
    outros["situacao_pedido"] = "Improcedente"
    r = h.registrar_decisao_http(page, {**DADOS_DEC, "outros_dados": outros}, _CadApi(client))

    assert not r["sucesso"] and r["estado"] == "NAO_SE_APLICA"
    assert page.context.request.posts == []


def test_decisao_sem_nenhum_campo_devolve_nao_se_aplica():
    page = _Page()
    client = _Client([{"id": 9006}], [])
    r = h.registrar_decisao_http(page, {"cnj": "0001666-68.2012.5.03.0111"}, _CadApi(client))

    assert not r["sucesso"] and r["estado"] == "NAO_SE_APLICA"
    assert page.context.request.posts == []


def test_decisao_erro_html_devolve_falhou_antes_e_sem_confirmacao_devolve_incerto():
    html = '<div class="validation-summary-errors"><ul><li>Data invalida</li></ul></div>'
    p_err = _Page(lookups={"LookupReasonForResult": [{"Id": 14, "Value": "Ausência de prova"}]},
                  post_resp=_Resp(200, html))
    c_err = _Client([{"id": 9006}], [{"id": 9006, "result": None}])
    r_err = h.registrar_decisao_http(p_err, DADOS_DEC, _CadApi(c_err), _atrasos_pos_post=(0.0,), _sleep=lambda _: None)
    assert not r_err["sucesso"] and r_err["estado"] == "FALHOU_ANTES" and "Data invalida" in r_err["erro"]

    p_inc = _Page(lookups={"LookupReasonForResult": [{"Id": 14, "Value": "Ausência de prova"}]},
                  post_resp=_Resp(200, "<html>ok</html>"))
    c_inc = _Client([{"id": 9006}], [{"id": 9006, "result": None}])
    r_inc = h.registrar_decisao_http(p_inc, DADOS_DEC, _CadApi(c_inc), _atrasos_pos_post=(0.0,), _sleep=lambda _: None)
    assert not r_inc["sucesso"] and r_inc["estado"] == "INCERTO"
