"""Cadastro inicial pelo form interno da tela (legalone_http_cadastro)."""
import copy

import pytest

import legalone_api_payload
import legalone_http_cadastro as h

ROW_BQI = {"Id": 7, "Value": "Hon - 0000001/001", "Pasta": "Hon - 0000001/001",
           "ContratanteId": 139, "ContratanteText": "BQI Imoveis LTDA"}
ROW_PRO_BONO = {"Id": 92, "Value": "Hon - 0000080/001", "Pasta": "Hon - 0000080/001",
                "ContratanteId": 1559, "ContratanteText": "Pro bono"}
ROW_OUTRO = {"Id": 93, "Value": "Hon - 0000080/001", "Pasta": "Hon - 0000080/001",
             "ContratanteId": 555, "ContratanteText": "Outro Cliente SA"}
PAYLOAD = {
    "identifierNumber": "0000123-95.2026.4.01.9999", "title": "[TESTE] x", "natureId": 7,
    "actionTypeId": 15, "statusId": 1, "responsibleOfficeId": 1, "originOfficeId": 1,
    "participants": [
        {"contactId": 139, "type": "Customer", "positionId": 21},
        {"contactId": 4426, "type": "OtherParty", "positionId": 20},
        {"contactId": 40, "type": "PersonInCharge", "positionId": 6}],
    "MonetaryAmountType": "Determined", "monetaryAmount": {"value": 10.0},
}
DADOS = {"cnj": PAYLOAD["identifierNumber"], "natureza": "Tributária", "cliente": "BQI Imoveis LTDA",
         "contrario": "União Federal", "contrato_honorarios": "Hon - 0000001/001"}


class Resp:
    def __init__(self, json=None, text="", status=200):
        self._json, self._text, self.status, self.ok = json, text, status, status < 400

    def json(self):
        return self._json

    def text(self):
        return self._text


class Request:
    def __init__(self, rows, html=""):
        self.rows, self.html, self.posts = rows, html, []

    def get(self, url, params=None, headers=None):
        return Resp({"Rows": self.rows})

    def post(self, url, data=None, headers=None):
        self.posts.append(data)
        return Resp(text=self.html)


class Page:
    def __init__(self, rows, html="", faltou=None):
        self.context = type("C", (), {})()
        self.context.request = Request(rows, html)
        self.faltou, self.preenchido = faltou or [], None

    def goto(self, *a, **k):
        pass

    def wait_for_selector(self, *a, **k):
        pass

    def evaluate(self, js, arg=None):
        if arg is not None:
            self.preenchido = arg
            return self.faltou
        return "NumeroCNJ=x"


class Client:
    def __init__(self, buscas, patch_status=200, lido=None):
        self.buscas, self.patch_status, self.patches = list(buscas), patch_status, []
        # Leitura do processo criado (conferencia da capa).
        self.lido = lido if lido is not None else {"id": 1, "title": PAYLOAD["title"],
                                                   "actionTypeId": PAYLOAD["actionTypeId"]}

    def get_json(self, path, params=None):
        if path.startswith("Lawsuits/"):
            return self.lido
        if path == "Contacts":
            self.buscas_contato = getattr(self, "buscas_contato", []) + [params]
            contatos = getattr(self, "contatos", [])
            if contatos is None:  # API fora do ar
                return {}
            f = (params or {}).get("$filter", "")
            if f.startswith("identificationNumber eq"):
                alvo = f.split("'")[1]
                return {"value": [c for c in contatos if c.get("identificationNumber") == alvo]}
            return {"value": list(contatos)}
        b = self.buscas.pop(0)
        return b if isinstance(b, dict) else {"value": b}

    def delete_json(self, path):
        self.deletes = getattr(self, "deletes", []) + [path]
        return getattr(self, "delete_status", 204)

    def patch_json(self, path, payload):
        self.patches.append((path, payload))
        status = self.patch_status(payload) if callable(self.patch_status) else self.patch_status
        return status, {}

    def post_json(self, path, payload):
        self.posts = getattr(self, "posts", []) + [(path, payload)]
        return getattr(self, "post_resp", (201, {"id": 777}))


class Resolver:
    def __init__(self):
        self._lookup_cache = {}

    def resolve_posicao(self, nome):
        return {"Autor": 1, "Réu": 2}.get(nome)


class CadApi:
    resolver = default_status_id = default_office_id = None

    def __init__(self, client, resolver=None):
        self.client, self.resolver = client, resolver

    def _extrair_pedidos(self, dados):
        return []


@pytest.fixture(autouse=True)
def payload_fixo(monkeypatch):
    monkeypatch.setattr(legalone_api_payload, "build_lawsuit_payload",
                        lambda *a, **k: copy.deepcopy(PAYLOAD))


@pytest.fixture
def sem_contrario(monkeypatch):
    """Payload como o builder devolve quando o contrario nao tem cadastro."""
    p = copy.deepcopy(PAYLOAD)
    p["participants"] = [x for x in p["participants"] if x["type"] != "OtherParty"]
    monkeypatch.setattr(legalone_api_payload, "build_lawsuit_payload", lambda *a, **k: copy.deepcopy(p))


def test_contrato_de_outro_contratante_bloqueia():
    with pytest.raises(h.CadastroBloqueado, match="BQI Imoveis"):
        h.escolher_contrato([ROW_BQI], "Hon - 0000001/001", 999)


def test_contrato_pro_bono_e_coringa_vale_para_qualquer_cliente():
    assert h.escolher_contrato([ROW_PRO_BONO], "Hon - 0000080/001", 139)["Id"] == 92
    # contrato do proprio cliente continua preferido quando o numero e o mesmo
    assert h.escolher_contrato([ROW_PRO_BONO, {**ROW_BQI, "Value": "Hon - 0000080/001", "Pasta": "Hon - 0000080/001"}],
                               "Hon - 0000080/001", 139)["Id"] == 7


def test_contrato_inexistente_bloqueia():
    with pytest.raises(h.CadastroBloqueado, match="nao encontrado"):
        h.escolher_contrato([ROW_BQI], "Hon - 0000999/001", 139)


def test_contrato_do_cliente_casa_pelo_numero_exato():
    assert h.escolher_contrato([ROW_PRO_BONO, ROW_BQI], "hon - 0000001/001", 139) is ROW_BQI


def test_montar_campos_usa_ids_do_payload_e_area_da_natureza():
    campos, area = h.montar_campos(DADOS, PAYLOAD, ROW_BQI)
    assert area == 15
    assert campos["Cliente.EnvolvidoId"] == "139" and campos["Cliente.PosicaoEnvolvidoId"] == "21"
    assert campos["Contrario.EnvolvidoId"] == "4426"
    assert "Contrario.PosicaoEnvolvidoId" not in campos  # nao existe no form
    assert campos["Responsavel.EnvolvidoId"] == "40"
    assert campos["NegociacaoContratoHonorarioId"] == "7"  # id da tela, nao da API
    assert campos["NaturezaId"] == "7"


def test_form_leva_so_o_esqueleto_obrigatorio():
    # Titulo, tipo de acao e data de distribuicao vao pela API oficial, nao pela tela.
    campos, _ = h.montar_campos({**DADOS, "data_distribuicao": "01/02/2026"}, PAYLOAD, ROW_BQI)
    assert not {"Titulo", "TipoAcaoId", "DataDistribuicao"} & set(campos)


def test_natureza_sem_centro_de_custo_nao_adivinha():
    with pytest.raises(ValueError):
        h.montar_campos({**DADOS, "natureza": "Penal"}, PAYLOAD, ROW_BQI)


def test_erros_da_resposta():
    html = '<span class="field-validation-error" data-x>Campo &quot;Cliente&quot; obrigat&#243;rio</span>'
    assert h.erros_da_resposta(html) == ['Campo "Cliente" obrigatório']


def test_processo_ja_existente_nao_posta_e_cai_no_robo():
    page = Page([ROW_BQI])
    r = h.cadastrar_processo_http(page, DADOS, CadApi(Client([[{"id": 1}]])))
    assert not r["sucesso"] and not r.get("bloqueado") and page.context.request.posts == []


def test_contrato_de_outro_cliente_bloqueia_sem_postar():
    page = Page([ROW_OUTRO])
    r = h.cadastrar_processo_http(page, {**DADOS, "contrato_honorarios": "Hon - 0000080/001"},
                                  CadApi(Client([[]])))
    assert r["bloqueado"] and "Outro Cliente" in r["erro"] and page.context.request.posts == []


def test_cria_confirma_pela_api_e_completa_com_patch():
    page, client = Page([ROW_BQI]), Client([[], [{"id": 9141, "folder": "Proc - 0007438"}]])
    r = h.cadastrar_processo_http(page, DADOS, CadApi(client))
    assert r == {"sucesso": True, "estado": "OK", "id": 9141, "erro": None, "pasta": "Proc - 0007438"}
    assert client.patches == [
        ("Lawsuits/9141", {"title": "[TESTE] x", "actionTypeId": 15}),
        ("Lawsuits/9141", {"MonetaryAmountType": "Determined", "monetaryAmount": {"value": 10.0}}),
    ]
    assert page.preenchido["area"] == "15"


def test_extras_ruins_nao_derrubam_a_capa():
    # PATCH e atomico: se fosse um so, um pedido invalido levaria o titulo junto.
    client = Client([[], [{"id": 5, "folder": "P"}]],
                    patch_status=lambda p: 400 if "monetaryAmount" in p else 204)
    r = h.cadastrar_processo_http(Page([ROW_BQI]), DADOS, CadApi(client))
    assert r["sucesso"] and "PATCH extras" in r["aviso"] and "PATCH capa" not in r["aviso"]


def test_conferencia_avisa_capa_divergente():
    client = Client([[], [{"id": 5, "folder": "P"}]], lido={"id": 5, "title": "outro", "actionTypeId": 15})
    r = h.cadastrar_processo_http(Page([ROW_BQI]), DADOS, CadApi(client))
    assert r["sucesso"] and "title gravado 'outro'" in r["aviso"]


def test_sem_leitura_pela_api_avisa_que_nao_conferiu():
    client = Client([[], [{"id": 5, "folder": "P"}]], lido={})
    r = h.cadastrar_processo_http(Page([ROW_BQI]), DADOS, CadApi(client))
    assert r["sucesso"] and "nao deu para conferir" in r["aviso"]


def test_resposta_200_sem_processo_criado_e_falha():
    html = '<div class="validation-summary-errors"><ul><li>Pasta duplicada</li></ul></div>'
    r = h.cadastrar_processo_http(Page([ROW_BQI], html), DADOS, CadApi(Client([[], []])))
    assert not r["sucesso"] and r["estado"] == "FALHOU_ANTES" and "Pasta duplicada" in r["erro"]


def test_atraso_indexacao_pos_post_encontra_no_retry():
    client = Client([[], [], [{"id": 9200, "folder": "Proc - 9200"}]])
    r = h.cadastrar_processo_http(
        Page([ROW_BQI]), DADOS, CadApi(client),
        _atrasos_pos_post=(0.0, 0.0), _sleep=lambda _: None,
    )
    assert r["sucesso"] and r["estado"] == "OK" and r["id"] == 9200


def test_api_fora_pos_post_devolve_incerto_com_payload():
    client = Client([[], {}])  # pre-check vazio; pos-POST API fora (sem 'value')
    r = h.cadastrar_processo_http(
        Page([ROW_BQI]), DADOS, CadApi(client),
        _atrasos_pos_post=(0.0,), _sleep=lambda _: None,
    )
    assert not r["sucesso"] and r["estado"] == "INCERTO" and r.get("payload") is not None


def test_form_mudou_nao_posta():
    page = Page([ROW_BQI], faltou=["NegociacaoContratoHonorarioId"])
    r = h.cadastrar_processo_http(page, DADOS, CadApi(Client([[]])))
    assert not r["sucesso"] and "NegociacaoContratoHonorarioId" in r["erro"]
    assert page.context.request.posts == []


def test_patch_falho_vira_aviso_sem_desfazer_cadastro():
    client = Client([[], [{"id": 5, "folder": "P"}]], patch_status=400)
    r = h.cadastrar_processo_http(Page([ROW_BQI]), DADOS, CadApi(client))
    assert r["sucesso"] and "PATCH" in r["aviso"]


def test_escolher_cadastro_http_pela_flag(monkeypatch):
    from automacao_legalone_completa import escolher_cadastro
    monkeypatch.setenv("LEGALONE_CADASTRO_HTTP", "1")
    assert escolher_cadastro() == "http"
    monkeypatch.delenv("LEGALONE_CADASTRO_HTTP")
    assert escolher_cadastro() in ("api", "browser")


@pytest.mark.parametrize("natureza,area", [("Tributário", 15), ("Reclamacao Trabalhista", 12), ("Civel", 6), ("Ação Ordinária", 6), ("Procedimento Comum", 6)])
def test_natureza_texto_livre_do_copilot(natureza, area):
    assert h.montar_campos({**DADOS, "natureza": natureza}, PAYLOAD, ROW_BQI)[1] == area


def test_api_fora_do_ar_nao_posta_as_cegas():
    page = Page([ROW_BQI])
    r = h.cadastrar_processo_http(page, DADOS, CadApi(Client([{}])))
    assert not r["sucesso"] and "indisponivel" in r["erro"] and page.context.request.posts == []


# --- Contrario sem cadastro: criado pela API oficial, nao pelo robo ---

def test_contrario_sem_cadastro_e_criado_pela_api(sem_contrario):
    client, resolver = Client([[], [{"id": 9, "folder": "P"}]]), Resolver()
    page = Page([ROW_BQI])
    dados = {**DADOS, "contrario": "Bruno Drumond Martins (Autor)", "posicao": "Réu"}
    r = h.cadastrar_processo_http(page, dados, CadApi(client, resolver))
    assert r["sucesso"]
    assert client.posts == [("Individuals", {"name": "Bruno Drumond Martins", "reason": h.MOTIVO_SEM_DOCUMENTO})]
    assert page.preenchido["campos"]["Contrario.EnvolvidoId"] == "777"
    # o proximo processo com o mesmo contrario reaproveita, nao cria outro
    assert resolver._lookup_cache["name:bruno drumond martins"] == 777


def test_contrario_com_cnpj_vira_empresa_com_documento_formatado(sem_contrario):
    client = Client([[], [{"id": 9, "folder": "P"}]])
    dados = {**DADOS, "contrario": "Fulano", "cnpj_contrario": "33000167000101"}
    r = h.cadastrar_processo_http(Page([ROW_BQI]), dados, CadApi(client, Resolver()))
    assert r["sucesso"]
    assert client.posts == [("Companies", {"name": "Fulano", "identificationNumber": "33.000.167/0001-01"})]


def test_api_nao_cria_contrario_cai_no_robo_sem_postar_form(sem_contrario):
    client = Client([[]])
    client.post_resp = (403, {"error": {"message": "scopes"}})
    page = Page([ROW_BQI])
    r = h.cadastrar_processo_http(page, DADOS, CadApi(client, Resolver()))
    assert not r["sucesso"] and not r.get("bloqueado") and "nao criou o contrario" in r["erro"]
    assert page.context.request.posts == []


def test_contrato_bloqueado_nao_cria_contato_orfao(sem_contrario):
    client = Client([[]])
    r = h.cadastrar_processo_http(Page([ROW_OUTRO]), {**DADOS, "contrato_honorarios": "Hon - 0000080/001"},
                                  CadApi(client, Resolver()))
    assert r["bloqueado"] and getattr(client, "posts", []) == []


@pytest.mark.parametrize("nome,doc,pj", [
    ("Claro S.A.", "", True), ("Banco do Brasil S/A", "", True), ("Construtora X Ltda.", "", True),
    ("União Federal", "", True), ("Fazenda Pública do Município de Montes Claros", "", True),
    ("Bruno Drumond Martins", "", False), ("João de Sá", "", False), ("Maria Sá Lima", "", False),
    ("Qualquer Nome", "123.456.789-09", False), ("Qualquer Nome", "33.000.167/0001-01", True),
])
def test_eh_pessoa_juridica(nome, doc, pj):
    assert h.eh_pessoa_juridica(nome, doc) is pj


# --- Antes de criar, confere se o contrario ja existe ---

def _rodar(contatos, dados_extra=None):
    client = Client([[], [{"id": 9, "folder": "P"}]])
    client.contatos = contatos
    page = Page([ROW_BQI])
    r = h.cadastrar_processo_http(page, {**DADOS, **(dados_extra or {})}, CadApi(client, Resolver()))
    return r, client, page


def test_contrario_ja_existe_com_outra_pontuacao_e_reaproveitado(sem_contrario):
    r, client, page = _rodar([{"id": 89, "name": "Claro S.A.", "identificationNumber": "40.432.544/0001-47"},
                              {"id": 676, "name": "Fazenda Pública do Município de Montes Claros"}],
                             {"contrario": "CLARO S/A"})
    assert r["sucesso"] and getattr(client, "posts", []) == []
    assert page.preenchido["campos"]["Contrario.EnvolvidoId"] == "89"


def test_contrario_achado_pelo_documento_mesmo_com_nome_diferente(sem_contrario):
    r, client, page = _rodar([{"id": 1761, "name": "Petróleo Brasileiro S.A. Petrobrás",
                               "identificationNumber": "33.000.167/0001-01"}],
                             {"contrario": "Petrobras", "cnpj_contrario": "33000167000101"})
    assert r["sucesso"] and getattr(client, "posts", []) == []
    assert page.preenchido["campos"]["Contrario.EnvolvidoId"] == "1761"


def test_contrario_parecido_bloqueia_sem_criar_nem_postar(sem_contrario):
    r, client, page = _rodar([{"id": 3390, "name": "Bruno Batista Martins"},
                              {"id": 32121, "name": "Bruno Drumond Martins"}],
                             {"contrario": "Bruno Martins"})
    assert r["bloqueado"] and "Bruno Drumond Martins" in r["erro"] and "CPF/CNPJ" in r["erro"]
    assert getattr(client, "posts", []) == [] and page.context.request.posts == []


def test_homonimo_com_outro_cpf_nao_e_o_mesmo_contato(sem_contrario):
    r, client, _ = _rodar([{"id": 5, "name": "José da Silva", "identificationNumber": "111.444.777-35"}],
                          {"contrario": "José da Silva", "cpf_contrario": "529.982.247-25"})
    assert r["sucesso"]
    assert client.posts == [("Individuals", {"name": "José da Silva", "identificationNumber": "529.982.247-25"})]


def test_api_fora_ao_conferir_contato_cai_no_robo_sem_criar(sem_contrario):
    r, client, page = _rodar(None)
    assert not r["sucesso"] and not r.get("bloqueado") and "indisponivel" in r["erro"]
    assert getattr(client, "posts", []) == [] and page.context.request.posts == []


def test_busca_por_palavras_porque_a_api_nao_ignora_pontuacao(sem_contrario):
    _, client, _ = _rodar([], {"contrario": "Claro S/A"})
    filtros = [p["$filter"] for p in client.buscas_contato]
    assert filtros == ["contains(name,'claro')"]


def test_montar_campos_sem_natureza_resolvida_nao_posta():
    import pytest
    sem_natureza = {k: v for k, v in PAYLOAD.items() if k != "natureId"}
    with pytest.raises(ValueError, match="Natureza"):
        h.montar_campos(DADOS, sem_natureza, ROW_BQI)


# --- Cliente sem cadastro: criado pela API (nao cai no navegador), so' se o contrato permitir ---

@pytest.fixture
def sem_cliente(monkeypatch):
    """Payload como o builder devolve quando o cliente nao esta nos contatos (contrario ja existe)."""
    p = copy.deepcopy(PAYLOAD)
    p["participants"] = [x for x in p["participants"] if x["type"] != "Customer"]
    monkeypatch.setattr(legalone_api_payload, "build_lawsuit_payload", lambda *a, **k: copy.deepcopy(p))


DADOS_NOVO = {**DADOS, "cliente": "Condomínio Edifício Exemplo", "posicao": "Reclamante",
              "contrato_honorarios": "Hon - 0000080/001"}


def test_cliente_novo_com_contrato_pro_bono_e_criado_pela_api_e_cadastra_sem_navegador(sem_cliente):
    client, resolver = Client([[], [{"id": 9, "folder": "P"}]]), Resolver()
    page = Page([ROW_PRO_BONO])
    r = h.cadastrar_processo_http(page, DADOS_NOVO, CadApi(client, resolver))
    assert r["sucesso"] and r["estado"] == "OK"
    assert client.posts == [("Companies", {"name": "Condomínio Edifício Exemplo", "reason": h.MOTIVO_SEM_DOCUMENTO})]
    assert page.preenchido["campos"]["Cliente.EnvolvidoId"] == "777"
    assert resolver._lookup_cache["name:condominio edificio exemplo"] == 777   # o proximo processo reaproveita


def test_cliente_novo_pessoa_fisica_com_cpf_leva_o_documento(sem_cliente):
    client = Client([[], [{"id": 9, "folder": "P"}]])
    dados = {**DADOS_NOVO, "cliente": "Maria Souza", "cpf_cliente": "12345678909"}
    r = h.cadastrar_processo_http(Page([ROW_PRO_BONO]), dados, CadApi(client, Resolver()))
    assert r["sucesso"] and client.posts == [("Individuals", {"name": "Maria Souza", "identificationNumber": "123.456.789-09"})]


def test_cliente_novo_com_contrato_de_outro_cliente_bloqueia_sem_criar_contato_orfao(sem_cliente):
    client = Client([[]])
    page = Page([ROW_OUTRO])
    r = h.cadastrar_processo_http(page, DADOS_NOVO, CadApi(client, Resolver()))
    assert r["bloqueado"] and "Outro Cliente" in r["erro"]
    assert getattr(client, "posts", []) == [] and page.context.request.posts == []


def test_cliente_parecido_ja_cadastrado_bloqueia_sem_criar(sem_cliente):
    client = Client([[]]); client.contatos = [{"id": 30804, "name": "Condomínio Edifício Chrysler"},
                                              {"id": 5, "name": "Condomínio Edifício Exemplo II"}]
    page = Page([ROW_PRO_BONO])
    r = h.cadastrar_processo_http(page, DADOS_NOVO, CadApi(client, Resolver()))
    assert r["bloqueado"] and "Exemplo" in r["erro"] and getattr(client, "posts", []) == []
    assert page.context.request.posts == []


def test_api_nao_cria_cliente_cai_no_robo_sem_postar_form(sem_cliente):
    client = Client([[]]); client.post_resp = (403, {"error": {"message": "scopes"}})
    page = Page([ROW_PRO_BONO])
    r = h.cadastrar_processo_http(page, DADOS_NOVO, CadApi(client, Resolver()))
    assert not r["sucesso"] and not r.get("bloqueado") and "nao criou o cliente" in r["erro"]
    assert page.context.request.posts == []


def test_cliente_e_contrario_novos_sao_criados_nesta_ordem_e_o_processo_sai(monkeypatch):
    p = copy.deepcopy(PAYLOAD); p["participants"] = [x for x in p["participants"] if x["type"] == "PersonInCharge"]
    monkeypatch.setattr(legalone_api_payload, "build_lawsuit_payload", lambda *a, **k: copy.deepcopy(p))
    client = Client([[], [{"id": 9, "folder": "P"}]])
    r = h.cadastrar_processo_http(Page([ROW_PRO_BONO]), {**DADOS_NOVO, "contrario": "Fulano de Tal Exemplo"}, CadApi(client, Resolver()))
    assert r["sucesso"] and [x[0] for x in client.posts] == ["Companies", "Individuals"]


# --- Atomico: contato criado nesta execucao some se o processo nao sai ---

def _sem_cliente_nem_contrario(monkeypatch):
    p = copy.deepcopy(PAYLOAD); p["participants"] = [x for x in p["participants"] if x["type"] == "PersonInCharge"]
    monkeypatch.setattr(legalone_api_payload, "build_lawsuit_payload", lambda *a, **k: copy.deepcopy(p))


def test_form_que_mudou_apaga_os_contatos_criados_e_limpa_o_cache(monkeypatch):
    _sem_cliente_nem_contrario(monkeypatch)
    client, resolver = Client([[]]), Resolver()
    page = Page([ROW_PRO_BONO]); page.faltou = ["Campo"]
    r = h.cadastrar_processo_http(page, {**DADOS_NOVO, "contrario": "Fulano de Tal Exemplo"}, CadApi(client, resolver))
    assert not r["sucesso"] and r["estado"] == "FALHOU_ANTES"
    assert client.deletes == ["Individuals/777", "Companies/777"]   # desfaz na ordem inversa
    assert not any(v == 777 for v in resolver._lookup_cache.values())


def test_falha_ao_criar_o_contrario_apaga_o_cliente_ja_criado(monkeypatch):
    _sem_cliente_nem_contrario(monkeypatch)
    client = Client([[]])
    respostas = [(201, {"id": 777}), (403, {"error": "scopes"})]
    client.post_json = lambda path, payload: (client.__dict__.setdefault("posts", []).append((path, payload)) or respostas.pop(0))
    page = Page([ROW_PRO_BONO])
    r = h.cadastrar_processo_http(page, {**DADOS_NOVO, "contrario": "Fulano de Tal Exemplo"}, CadApi(client, Resolver()))
    assert r["estado"] == "FALHOU_ANTES" and client.deletes == ["Companies/777"] and page.context.request.posts == []


def test_processo_criado_nao_apaga_contato(sem_cliente):
    client = Client([[], [{"id": 9, "folder": "P"}]])
    r = h.cadastrar_processo_http(Page([ROW_PRO_BONO]), DADOS_NOVO, CadApi(client, Resolver()))
    assert r["sucesso"] and not getattr(client, "deletes", [])


def test_estado_incerto_nao_apaga_contato(sem_cliente):
    client = Client([[], []])   # form enviado, processo nao apareceu: pode existir
    r = h.cadastrar_processo_http(Page([ROW_PRO_BONO]), DADOS_NOVO, CadApi(client, Resolver()), _atrasos_pos_post=(0.0,))
    assert r["estado"] == "INCERTO" and not getattr(client, "deletes", [])


def test_contato_que_ja_existia_nunca_e_apagado(monkeypatch):
    client = Client([[]]); page = Page([ROW_PRO_BONO]); page.faltou = ["Campo"]
    r = h.cadastrar_processo_http(page, DADOS, CadApi(client, Resolver()))
    assert not r["sucesso"] and not getattr(client, "deletes", [])


def test_se_nao_conseguir_apagar_avisa_qual_contato_ficou(sem_cliente):
    client = Client([[]]); client.delete_status = 500
    page = Page([ROW_PRO_BONO]); page.faltou = ["Campo"]
    r = h.cadastrar_processo_http(page, DADOS_NOVO, CadApi(client, Resolver()))
    assert not r["sucesso"] and "Companies/777" in r["erro"]


def test_natureza_empresarial_tem_centro_de_custo():
    _, area = h.montar_campos({**DADOS, "natureza": "Empresarial"}, PAYLOAD, ROW_BQI)
    assert area == 21
    _, area = h.montar_campos({**DADOS, "natureza": "Cível"}, PAYLOAD, ROW_BQI)
    assert area == 6
