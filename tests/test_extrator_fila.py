"""Fila do Extrator: so dados de teste (CNJ e cliente ficticios)."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from extrator_fila import alerta, api

CNJ = "0000000-00.2026.5.03.0000"
P = {"X-Api-Key": "chave-produtor-teste"}
R = {"X-Api-Key": "chave-robo-teste"}


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("EXTRATOR_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("EXTRATOR_KEY_PRODUTOR", P["X-Api-Key"])
    monkeypatch.setenv("EXTRATOR_KEY_ROBO", R["X-Api-Key"])
    return TestClient(api.app)


def _post(c, **extra):
    return c.post("/v1/pedidos", headers=P, json={"cnj": CNJ, "cliente": "Cliente Ficticio", **extra})


def test_chave_errada_ou_ausente_e_recusada(c):
    assert c.post("/v1/pedidos", json={"cnj": CNJ}).status_code == 401
    assert c.post("/v1/pedidos", headers=R, json={"cnj": CNJ}).status_code == 401  # chave do robo nao cria
    assert c.post("/v1/fila/proximo", headers=P).status_code == 401  # chave do produtor nao puxa


def test_cria_202_e_dedup_por_cnj(c):
    a = _post(c)
    assert a.status_code == 202 and a.json()["status"] == "pendente"
    b = c.post("/v1/pedidos", headers=P, json={"cnj": "00000000020265030000", "cliente": "outro"})
    assert b.status_code == 200 and b.json()["id"] == a.json()["id"] and b.json()["duplicado"]
    assert _post(c, revisao=1).status_code == 202  # reenvio intencional


def test_cnj_invalido_e_corpo_ruim(c):
    assert c.post("/v1/pedidos", headers=P, json={"cnj": "123"}).status_code == 422
    assert c.post("/v1/pedidos", headers=P, content=b"nao e json").status_code == 422
    assert c.post("/v1/pedidos", headers=P, content=b" " * 70000).status_code == 413


def test_robo_puxa_baixa_e_nao_puxa_de_novo(c):
    pid = _post(c).json()["id"]
    p = c.post("/v1/fila/proximo", headers=R).json()
    assert p["id"] == pid and p["dados"]["cliente"] == "Cliente Ficticio"
    assert c.post("/v1/fila/proximo", headers=R).status_code == 204  # esta processando
    assert c.post(f"/v1/fila/{pid}/baixa", headers=R, json={"ok": True, "processo_id": 77}).status_code == 200
    v = c.get(f"/v1/pedidos/{pid}", headers=P).json()
    assert v["status"] == "feito" and v["processo_id"] == "77"


def test_erro_volta_para_a_fila_marcado_e_nao_some(c, monkeypatch):
    pid = _post(c).json()["id"]
    c.post("/v1/fila/proximo", headers=R)
    c.post(f"/v1/fila/{pid}/baixa", headers=R, json={"ok": False, "erro": "API fora"})
    v = c.get(f"/v1/pedidos/{pid}", headers=P).json()
    assert v["status"] == "erro" and v["tentativas"] == 1 and v["erro"] == "API fora"
    assert c.post("/v1/fila/proximo", headers=R).status_code == 204  # ainda na espera
    monkeypatch.setattr(api, "ESPERA_ERRO_S", -1)
    for _ in range(api.MAX_TENTATIVAS - 1):  # volta ate esgotar as tentativas
        assert c.post("/v1/fila/proximo", headers=R).json()["id"] == pid
        c.post(f"/v1/fila/{pid}/baixa", headers=R, json={"ok": False, "erro": "API fora"})
    assert c.post("/v1/fila/proximo", headers=R).status_code == 204
    v = c.get(f"/v1/pedidos/{pid}", headers=P).json()  # nao some: fica visivel como erro
    assert v["status"] == "erro" and v["tentativas"] == api.MAX_TENTATIVAS


def test_processando_esquecido_volta(c, monkeypatch):
    pid = _post(c).json()["id"]
    c.post("/v1/fila/proximo", headers=R)
    monkeypatch.setattr(api, "PROCESSANDO_VENCE_S", -1)  # robo caiu no meio
    assert c.post("/v1/fila/proximo", headers=R).status_code == 204  # virou erro (1 tentativa), espera
    assert c.get(f"/v1/pedidos/{pid}", headers=P).json()["tentativas"] == 1
    monkeypatch.setattr(api, "ESPERA_ERRO_S", -1)
    assert c.post("/v1/fila/proximo", headers=R).json()["id"] == pid


def test_baixa_tardia_nao_desfaz_pedido_feito(c):
    pid = _post(c).json()["id"]
    c.post("/v1/fila/proximo", headers=R)
    assert c.post(f"/v1/fila/{pid}/baixa", headers=R, json={"ok": True}).status_code == 200
    assert c.post(f"/v1/fila/{pid}/baixa", headers=R, json={"ok": False, "erro": "tardio"}).status_code == 409
    assert c.get(f"/v1/pedidos/{pid}", headers=P).json()["status"] == "feito"
    assert c.post("/v1/fila/999/baixa", headers=R, json={"ok": True}).status_code == 404
    assert c.post(f"/v1/fila/{pid}/baixa", headers=R, content=b"xx").status_code == 422


def test_ultima_tentativa_e_sinalizada(c, monkeypatch):
    monkeypatch.setattr(api, "ESPERA_ERRO_S", -1)
    pid = _post(c).json()["id"]
    finais = []
    for _ in range(api.MAX_TENTATIVAS):
        finais.append(c.post("/v1/fila/proximo", headers=R).json()["final"])
        c.post(f"/v1/fila/{pid}/baixa", headers=R, json={"ok": False, "erro": "x"})
    assert finais == [False, False, True]


def test_alerta_so_para_pedido_parado_e_uma_vez(c, monkeypatch):
    _post(c)
    con = api._db()
    assert alerta.parados(con) == []  # recem criado
    agora = int(time.time()) + 31 * 60
    assert len(alerta.parados(con, agora)) == 1
    con.execute("UPDATE pedidos SET alertado_em=1")
    con.commit()
    assert alerta.parados(con, agora) == []


def test_erro_definitivo_nao_volta_para_a_fila(c, monkeypatch):
    pid = _post(c).json()["id"]
    c.post("/v1/fila/proximo", headers=R)
    c.post(f"/v1/fila/{pid}/baixa", headers=R, json={"ok": False, "erro": "dado errado", "definitivo": True})
    monkeypatch.setattr(api, "ESPERA_ERRO_S", -1)
    assert c.post("/v1/fila/proximo", headers=R).status_code == 204
    assert c.get(f"/v1/pedidos/{pid}", headers=P).json()["tentativas"] == api.MAX_TENTATIVAS


def test_cliente_da_fila_monta_pedido_e_baixa(monkeypatch):
    import extrator_fila_cliente as fc

    class Resp:
        def __init__(self, status, corpo=None):
            self.status_code, self._c, self.text = status, corpo, ""

        def json(self):
            return self._c

    enviados = []
    fila = iter([Resp(200, {"id": 5, "dados": {"cnj": CNJ}}), Resp(204)])
    monkeypatch.setattr(fc.requests, "post", lambda url, **k: (
        enviados.append((url, k.get("json"))) or (next(fila) if url.endswith("proximo") else Resp(200))))
    cli = fc.FilaCliente("http://vm/extrator", "k")
    itens = cli.puxar()
    assert len(itens) == 1 and itens[0]["dados_diretos"]["cnj"] == CNJ and itens[0]["fila_id"] == 5
    cli.baixar({"fila_id": 5, "_ok": {"id": 9}})
    cli.baixar({"fila_id": 5, "_erro": "x"})
    assert enviados[-2][1] == {"ok": True, "processo_id": 9}
    assert enviados[-1][1]["ok"] is False and enviados[-1][1]["erro"] == "x"


def test_aviso_do_canal_so_com_url_e_monta_link(monkeypatch):
    from automacao_legalone_completa import AutomacaoLegalOne
    bot = object.__new__(AutomacaoLegalOne)
    bot.legalone = type("L", (), {"_resolver_advogado_responsavel": lambda s, d: ("Dra. Teste", "t@x.br")})()
    enviados = []
    import automacao_legalone_completa as m
    monkeypatch.setattr(m.requests, "post", lambda url, json, timeout: (enviados.append((url, json)) or type("R", (), {"status_code": 200})()))
    dados = {"cnj": CNJ, "cliente": "Cliente Ficticio", "legalone_api_id": 77}
    monkeypatch.delenv("TEAMS_AVISO_FLOW_URL", raising=False)
    bot._avisar_canal_cadastro(dados)
    assert enviados == []
    monkeypatch.setenv("TEAMS_AVISO_FLOW_URL", "http://flow.teste/x")
    monkeypatch.setenv("LEGALONE_PROCESSO_URL", "http://l1.teste/p/{id}")
    bot._avisar_canal_cadastro(dados)
    assert enviados[0][1]["link"] == "http://l1.teste/p/77" and enviados[0][1]["advogado_nome"] == "Dra. Teste"


def test_reenvio_apos_erro_reabre_com_corpo_novo_e_o_resto_segue_duplicado(c):
    pid = _post(c).json()["id"]
    assert _post(c, x=1).json()["duplicado"]  # pendente
    c.post("/v1/fila/proximo", headers=R)
    assert _post(c, x=1).json()["duplicado"]  # processando
    c.post(f"/v1/fila/{pid}/baixa", headers=R, json={"ok": False, "definitivo": True, "erro": "dado"})
    r = _post(c, contrato_honorarios="Hon - 0000080/001")  # erro: reabre
    assert r.status_code == 202 and r.json()["id"] == pid and r.json()["reaberto"]
    v = c.get(f"/v1/pedidos/{pid}", headers=P).json()
    assert v["status"] == "pendente" and v["tentativas"] == 0 and v["erro"] is None
    p = c.post("/v1/fila/proximo", headers=R).json()
    assert p["dados"]["contrato_honorarios"] == "Hon - 0000080/001" and not p["final"]
    c.post(f"/v1/fila/{pid}/baixa", headers=R, json={"ok": True, "processo_id": 5})
    d = _post(c, contrato_honorarios="outro")  # feito: duplicado, nao reabre
    assert d.status_code == 200 and d.json()["duplicado"] and d.json()["status"] == "feito"


def test_contrato_ausente_aciona_fluxo_do_financeiro_so_com_url(monkeypatch):
    from automacao_legalone_completa import AutomacaoLegalOne
    chamadas = []
    monkeypatch.setattr("automacao_legalone_completa.requests.post",
                        lambda url, json, timeout: chamadas.append((url, json)) or type("R", (), {"status_code": 202})())
    bot = object.__new__(AutomacaoLegalOne)
    dados = {"cnj": CNJ, "cliente": "Cliente Ficticio", "advogado": "Advogado Ficticio", "x": "nao vai"}
    monkeypatch.delenv("FLUXO_PEDIR_CONTRATO_URL", raising=False)
    bot._pedir_contrato_ao_financeiro(dados)
    assert chamadas == []
    monkeypatch.setenv("FLUXO_PEDIR_CONTRATO_URL", "http://flow.teste/contrato")
    bot._pedir_contrato_ao_financeiro(dados)
    assert [u for u, _ in chamadas] == ["http://flow.teste/contrato"]
    corpo = chamadas[0][1]
    assert list(corpo) == ["texto", "cnj", "cliente", "advogado"]  # cnj p/ o card devolver "Contrato Respondido"
    assert corpo["cnj"] == CNJ and "nao vai" not in str(corpo)
    assert CNJ in corpo["texto"] and "Cliente Ficticio" in corpo["texto"] and "Advogado Ficticio" in corpo["texto"]
    assert "Hon - 0000080/001" in corpo["texto"] and "nao vai" not in corpo["texto"]
    monkeypatch.setattr("automacao_legalone_completa.requests.post", lambda *a, **k: 1 / 0)
    bot._pedir_contrato_ao_financeiro(dados)  # falha do fluxo nao derruba


def test_pedido_com_arquivo_do_sharepoint_nao_exige_cnj_e_dedup_pelo_item(c):
    arq = {"drive_id": "d1", "item_id": "i1", "nome": "2023.02.06 Peticao inicial.docx"}
    a = c.post("/v1/pedidos", headers=P, json={"arquivo": arq, "tipo_cadastro": "CADASTRO INICIAL"})
    assert a.status_code == 202
    assert c.post("/v1/pedidos", headers=P, json={"arquivo": arq, "tipo_cadastro": "CADASTRO INICIAL"}).json()["duplicado"]
    outro = c.post("/v1/pedidos", headers=P, json={"arquivo": {**arq, "item_id": "i2"}, "tipo_cadastro": "CADASTRO INICIAL"})
    assert outro.status_code == 202 and outro.json()["id"] != a.json()["id"]
    p = c.post("/v1/fila/proximo", headers=R).json()
    assert p["dados"]["arquivo"]["item_id"] == "i1"
    assert c.post("/v1/pedidos", headers=P, json={"arquivo": {"drive_id": "d"}}).status_code == 422
    assert c.post("/v1/pedidos", headers=P, json={"arquivo": arq, "cnj": "123"}).status_code == 422
    assert c.post("/v1/pedidos", headers=P, json={"tipo_cadastro": "x"}).status_code == 422  # sem cnj e sem arquivo


def test_baixa_grava_o_cnj_extraido_do_arquivo(c):
    pid = c.post("/v1/pedidos", headers=P, json={"arquivo": {"drive_id": "d", "item_id": "i"}}).json()["id"]
    c.post("/v1/fila/proximo", headers=R)
    c.post(f"/v1/fila/{pid}/baixa", headers=R, json={"ok": True, "processo_id": 5, "cnj": CNJ})
    assert c.get(f"/v1/pedidos/{pid}", headers=P).json()["cnj"] == "00000000020265030000"


def test_contrato_dentro_de_outros_dados_conta_como_informado():
    from automacao_legalone_completa import AutomacaoLegalOne as A
    assert A._falta_contrato_honorarios({"outros_dados": {"contrato_honorarios": "Hon - 0000080/001"}}, "CADASTRO_INICIAL") is False
    assert A._falta_contrato_honorarios({"contrato_honorarios": "Hon - 1"}, "CADASTRO_INICIAL") is False
    assert A._falta_contrato_honorarios({"outros_dados": {"contrato_honorarios": " "}}, "CADASTRO_INICIAL") is True
    assert A._falta_contrato_honorarios({}, "CADASTRO_INICIAL") is True
    assert A._obter_outro_dado({"outros_dados": {"contrato_honorarios": "Hon - 1"}}, "contrato_honorarios") == "Hon - 1"
