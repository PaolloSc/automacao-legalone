"""Testes de legalone_canais: estados por canal, reconciliacao de INCERTO e conferencia pos-escrita."""
import legalone_canais as c
from legalone_canais import EstadoCanal, ResultadoCanal


class ClientFake:
    def __init__(self, lawsuits=None, appeals=None, detalhe=None, patch_status=204):
        self.lawsuits = list(lawsuits or [])
        self.appeals = list(appeals or [])
        self.detalhe = detalhe or {}
        self.patch_status = patch_status
        self.patches = []
        self.gets = []

    def get_json(self, path, params=None):
        self.gets.append((path, params))
        if path == "Lawsuits":
            if not self.lawsuits:
                return {"value": []}
            nxt = self.lawsuits.pop(0)
            return nxt if isinstance(nxt, dict) else {"value": nxt}
        if path.startswith("Lawsuits/"):
            return dict(self.detalhe)
        if path == "Appeals":
            if not self.appeals:
                return {"value": []}
            nxt = self.appeals.pop(0)
            return nxt if isinstance(nxt, dict) else {"value": nxt}
        return {}

    def patch_json(self, path, payload):
        self.patches.append((path, payload))
        return self.patch_status, {}


def test_executar_operacao_ok_no_primeiro_canal_nao_chama_segundo():
    chamados = []

    def c1(dados):
        chamados.append("http")
        return ResultadoCanal(estado=EstadoCanal.OK, canal="http", id=10, pasta="Proc - 1")

    def c2(dados):
        chamados.append("navegador")
        return ResultadoCanal(estado=EstadoCanal.OK, canal="navegador")

    r = c.executar_operacao("CADASTRO_INICIAL", {"cnj": "X"}, canais=[("http", c1), ("navegador", c2)])
    assert r.estado == EstadoCanal.OK and r.canal == "http" and r.id == 10
    assert chamados == ["http"]


def test_executar_operacao_falhou_antes_e_nao_se_aplica_caem_no_proximo():
    chamados = []

    def c1(dados):
        chamados.append("api")
        return ResultadoCanal(estado=EstadoCanal.NAO_SE_APLICA, canal="api", erro="campo sem catalogo")

    def c2(dados):
        chamados.append("http")
        return ResultadoCanal(estado=EstadoCanal.FALHOU_ANTES, canal="http", erro="form mudou")

    def c3(dados):
        chamados.append("navegador")
        return ResultadoCanal(estado=EstadoCanal.OK, canal="navegador", id=99)

    r = c.executar_operacao("CADASTRO_INICIAL", {"cnj": "X"}, canais=[("api", c1), ("http", c2), ("navegador", c3)])
    assert r.estado == EstadoCanal.OK and r.canal == "navegador"
    assert chamados == ["api", "http", "navegador"]


def test_executar_operacao_bloqueado_para_sem_chamar_navegador():
    chamados = []

    def c1(dados):
        chamados.append("http")
        return ResultadoCanal(estado=EstadoCanal.BLOQUEADO, canal="http", erro="contrato de outro cliente")

    def c2(dados):
        chamados.append("navegador")
        return ResultadoCanal(estado=EstadoCanal.OK, canal="navegador")

    r = c.executar_operacao("CADASTRO_INICIAL", {"cnj": "X"}, canais=[("http", c1), ("navegador", c2)])
    assert r.estado == EstadoCanal.BLOQUEADO and "outro cliente" in (r.erro or "")
    assert chamados == ["http"]


def test_executar_operacao_incerto_reconcilia_e_completa_sem_chamar_navegador():
    chamados = []
    payload = {"title": "Acao X", "actionTypeId": 15, "MonetaryAmountType": "Determined",
               "monetaryAmount": {"value": 100.0}}
    client = ClientFake(
        lawsuits=[[], [{"id": 9500, "folder": "Proc - 0009500"}]],
        detalhe={"id": 9500, "title": "Acao X", "actionTypeId": 15},
    )

    def c1(dados):
        chamados.append("http")
        return ResultadoCanal(estado=EstadoCanal.INCERTO, canal="http", erro="timeout pos-POST", payload=payload)

    def c2(dados):
        chamados.append("navegador")
        return ResultadoCanal(estado=EstadoCanal.OK, canal="navegador")

    r = c.executar_operacao(
        "CADASTRO_INICIAL", {"cnj": "0000123-95.2026.4.01.9999"},
        canais=[("http", c1), ("navegador", c2)],
        client=client,
        sleep=lambda _: None,
    )
    assert r.estado == EstadoCanal.OK and r.reconciliado and r.conferido_api
    assert r.id == 9500 and r.pasta == "Proc - 0009500"
    assert chamados == ["http"]  # NUNCA chamou navegador
    assert len(client.patches) == 2  # completou capa + extras pela API


def test_executar_operacao_incerto_com_api_fora_nao_chama_navegador():
    chamados = []
    client = ClientFake(lawsuits=[{}, {}, {}])  # API fora (sem chave 'value')

    def c1(dados):
        chamados.append("http")
        return ResultadoCanal(estado=EstadoCanal.INCERTO, canal="http", erro="HTTP 500 pos-POST")

    def c2(dados):
        chamados.append("navegador")
        return ResultadoCanal(estado=EstadoCanal.OK, canal="navegador")

    r = c.executar_operacao(
        "CADASTRO_INICIAL", {"cnj": "0000123-95.2026.4.01.9999"},
        canais=[("http", c1), ("navegador", c2)],
        client=client,
        sleep=lambda _: None,
    )
    assert r.estado == EstadoCanal.INCERTO
    assert "reconciliacao" in (r.erro or "").lower() or "indisponivel" in (r.erro or "").lower()
    assert chamados == ["http"]


def test_conferir_pos_escrita_cadastro_inicial_confirma_id_e_pasta():
    client = ClientFake(lawsuits=[[], [{"id": 77, "folder": "Proc - 77"}]])
    conf = c.conferir_pos_escrita_api(
        client, "CADASTRO_INICIAL", {"cnj": "0000123-95.2026.4.01.9999"},
        atrasos=(0.0, 0.0), sleep=lambda _: None,
    )
    assert conf["conferido"] and conf["id"] == 77 and conf["pasta"] == "Proc - 77"
    assert conf["avisos"] == []


def test_conferir_pos_escrita_cadastro_nao_encontrado_avisa():
    client = ClientFake(lawsuits=[[], []])
    conf = c.conferir_pos_escrita_api(
        client, "CADASTRO_INICIAL", {"cnj": "0000123-95.2026.4.01.9999"},
        atrasos=(0.0, 0.0), sleep=lambda _: None,
    )
    assert not conf["conferido"]
    assert any("nao encontrado" in a.lower() for a in conf["avisos"])


def test_conferir_pos_escrita_arquivamento_verifica_encerrado():
    client = ClientFake(
        lawsuits=[[{"id": 50, "folder": "Proc - 50"}]],
        detalhe={"id": 50, "closed": False, "closingDate": None, "statusId": 1},
    )
    conf = c.conferir_pos_escrita_api(
        client, "ARQUIVAMENTO", {"cnj": "0000123-95.2026.4.01.9999"},
        atrasos=(0.0,), sleep=lambda _: None,
    )
    assert conf["conferido"] and conf["id"] == 50
    assert any("encerrado" in a.lower() or "arquiv" in a.lower() for a in conf["avisos"])


def test_conferir_pos_escrita_recurso_civel_verifica_appeals():
    client = ClientFake(
        lawsuits=[[{"id": 60, "folder": "Proc - 60"}]],
        appeals=[[{"id": 601, "relatedLitigationId": 60}]],
    )
    conf = c.conferir_pos_escrita_api(
        client, "RECURSO_CIVEL", {"cnj": "0000123-95.2026.4.01.9999"},
        atrasos=(0.0,), sleep=lambda _: None,
    )
    assert conf["conferido"] and conf["id"] == 60 and conf["avisos"] == []


def test_conferir_pos_escrita_api_fora_gera_aviso_nao_bloqueante():
    client = ClientFake(lawsuits=[{}])
    conf = c.conferir_pos_escrita_api(
        client, "DECISAO", {"cnj": "0000123-95.2026.4.01.9999"},
        atrasos=(0.0,), sleep=lambda _: None,
    )
    assert not conf["conferido"]
    assert any("indisponivel" in a.lower() for a in conf["avisos"])


def test_recurso_incerto_nao_confunde_origem_com_recurso():
    """Trabalhista: o recurso tem o MESMO CNJ da origem. Reconciliar por Lawsuits acharia a
    origem e daria OK sem recurso nenhum; tem que olhar Appeals."""
    cnj = "0000204-83.2010.5.03.0002"
    client = ClientFake(lawsuits=[[{"id": 407}]] * 3, appeals=[[], [], []])  # origem existe, recurso nao
    incerto = ResultadoCanal(estado=EstadoCanal.INCERTO, canal="http", erro="sem confirmacao")
    r = c.executar_operacao("RECURSO", {"cnj": cnj}, canais=[("http", lambda d: incerto)],
                            client=client, atrasos_reconciliacao=(0.0,), sleep=lambda _: None)
    assert r.estado == EstadoCanal.INCERTO and "Appeals" in r.erro


def test_recurso_incerto_reconcilia_quando_o_recurso_aparece_em_appeals():
    cnj = "0000204-83.2010.5.03.0002"
    client = ClientFake(lawsuits=[[{"id": 407}]],
                        appeals=[[{"id": 7183, "folder": "Proc - 0000403/001", "relatedLitigationId": 407}]])
    incerto = ResultadoCanal(estado=EstadoCanal.INCERTO, canal="http", erro="sem confirmacao")
    r = c.executar_operacao("RECURSO", {"cnj": cnj}, canais=[("http", lambda d: incerto)],
                            client=client, atrasos_reconciliacao=(0.0,), sleep=lambda _: None)
    assert r.estado == EstadoCanal.OK and r.id == 7183 and r.reconciliado
    assert r.pasta == "Proc - 0000403/001"


DEC = {"cnj": "0000123-95.2026.4.01.9999", "resultado": "Êxito total", "data_julgamento": "17/12/2026"}


def test_decisao_nao_gravada_pelo_navegador_vira_erro():
    """Navegador diz 'salvou' mas o Legal One recusou: processo segue sem resultado."""
    client = ClientFake(lawsuits=[[{"id": 70}]], detalhe={"id": 70})
    erro = c.erro_decisao_nao_gravada(client, DEC)
    assert erro and "NAO gravada" in erro and "distribuicao" in erro


def test_decisao_gravada_nao_gera_erro():
    client = ClientFake(lawsuits=[[{"id": 70}]], detalhe={"id": 70, "result": "TotalSuccess"})
    assert c.erro_decisao_nao_gravada(client, DEC) is None


def test_decisao_sem_como_conferir_nao_inventa_erro():
    """API fora do ar nao pode reprovar uma decisao que talvez tenha gravado."""
    client = ClientFake(lawsuits=[{}, {}, {}])
    assert c.erro_decisao_nao_gravada(client, {**DEC, "cnj": ""}) is None
