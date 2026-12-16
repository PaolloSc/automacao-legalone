"""Passo 3: a pagina de conferencia poe o pedido na fila REAL (extrator_fila.api, banco temporario) e mostra o estado."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
import requests
from fastapi.testclient import TestClient

import conferencia_peticao as cf

def _cnj(n7="0099010", ano="2026", tr="03", orig="0001"):
    return f"{n7}-{98 - (int(f'{n7}{ano}5{tr}{orig}00') % 97):02d}.{ano}.5.{tr}.{orig}"


CNJ = _cnj()

PROD, ROBO = {"X-Api-Key": "chave-produtor"}, {"X-Api-Key": "chave-robo"}
CAMPOS = {"tipo_cadastro": "CADASTRO INICIAL", "cnj": CNJ, "cliente": "Empresa Ficticia Ltda", "contrario": "Fulano de Tal",
          "posicao": "Reclamado", "contingencia": "Passiva", "risco": "Médio", "justificativa_risco": "13769 Horas Extras: Medio",
          "probabilidade": "", "grau_probabilidade": "", "valor_causa": "R$ 10.000,00", "advogado": "Marcello Silva Nunes Leite",
          "contrato_honorarios": "Hon - 0000080/001", "instancia": "1a", "fase": "Conhecimento"}


@pytest.fixture
def s(monkeypatch, tmp_path):
    from extrator_fila import api
    monkeypatch.setenv("EXTRATOR_DB", str(tmp_path / "fila.db"))
    monkeypatch.setenv("EXTRATOR_KEY_PRODUTOR", "chave-produtor")
    monkeypatch.setenv("EXTRATOR_KEY_ROBO", "chave-robo")
    fila = TestClient(api.app)
    monkeypatch.setattr(cf, "_fila", lambda metodo, caminho, **kw: fila.request(metodo, caminho, headers=PROD, **kw))
    cf.app.dependency_overrides[cf.lg.exigir_usuario] = lambda: {"email": "ana@carvalhofurtadoadv.com.br", "nome": "Ana"}
    cli = TestClient(cf.app)
    cli.fila = fila
    yield cli
    cf.app.dependency_overrides.clear()


def test_confirmar_poe_o_pedido_na_fila_e_o_robo_o_recebe(s):
    r = s.post("/confirmar", json={"campos": CAMPOS})
    assert r.status_code == 200, r.text
    assert r.json()["fila_id"] and r.json()["status"] == "pendente" and r.json()["duplicado"] is False
    p = s.fila.post("/v1/fila/proximo", headers=ROBO).json()
    d = p["dados"]
    assert p["id"] == r.json()["fila_id"]
    assert d["cnj"] == CNJ and d["cliente"] == "Empresa Ficticia Ltda" and d["posicao"] == "Reclamado"
    assert d["advogado"] == "Marcello Silva Nunes Leite" and d["justificativa_risco"] == "13769 Horas Extras: Medio"
    assert d["solicitante"] == "ana@carvalhofurtadoadv.com.br" and d["tipo_cadastro"] == "CADASTRO INICIAL"
    assert "arquivo" not in d                 # a peticao nunca vai para a fila: so' os campos conferidos


def test_o_mesmo_processo_enviado_duas_vezes_nao_duplica(s):
    a = s.post("/confirmar", json={"campos": CAMPOS}).json()
    b = s.post("/confirmar", json={"campos": CAMPOS}).json()
    assert b["duplicado"] is True and b["fila_id"] == a["fila_id"]
    assert s.fila.post("/v1/fila/proximo", headers=ROBO).status_code == 200
    assert s.fila.post("/v1/fila/proximo", headers=ROBO).status_code == 204   # so' um pedido


def test_pedido_invalido_nem_chega_na_fila(s):
    assert s.post("/confirmar", json={"campos": {**CAMPOS, "cliente": "NAO LOCALIZADO"}}).status_code == 422
    assert s.fila.post("/v1/fila/proximo", headers=ROBO).status_code == 204


def test_advogado_fora_da_equipe_e_recusado_na_confirmacao(s):
    r = s.post("/confirmar", json={"campos": {**CAMPOS, "advogado": "Marcelo"}})   # Marcela, Marcello ou Marcelo?
    assert r.status_code == 422 and "advogado" in r.json()["detail"]


def test_fila_sem_configuracao_recusa_sem_fingir_que_enviou(monkeypatch):
    monkeypatch.delenv("CONFERENCIA_FILA_URL", raising=False)
    monkeypatch.delenv("CONFERENCIA_FILA_KEY", raising=False)
    cf.app.dependency_overrides[cf.lg.exigir_usuario] = lambda: {"email": "a@b", "nome": "A"}
    try:
        r = TestClient(cf.app).post("/confirmar", json={"campos": CAMPOS})
    finally:
        cf.app.dependency_overrides.clear()
    assert r.status_code == 503 and "nada foi enviado" in r.json()["detail"]


def test_fila_fora_do_ar_responde_502_sem_derrubar(monkeypatch):
    monkeypatch.setenv("CONFERENCIA_FILA_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("CONFERENCIA_FILA_KEY", "x")
    def cai(*a, **k):
        raise requests.ConnectionError("sem rede")
    monkeypatch.setattr(cf.requests, "request", cai)
    cf.app.dependency_overrides[cf.lg.exigir_usuario] = lambda: {"email": "a@b", "nome": "A"}
    try:
        r = TestClient(cf.app).post("/confirmar", json={"campos": CAMPOS})
    finally:
        cf.app.dependency_overrides.clear()
    assert r.status_code == 502 and "nada foi enviado" in r.json()["detail"]


def test_estado_do_pedido_acompanha_a_fila_ate_cadastrado(s):
    pid = s.post("/confirmar", json={"campos": CAMPOS}).json()["fila_id"]
    assert s.get(f"/status/{pid}").json()["estado"] == "na fila"
    s.fila.post("/v1/fila/proximo", headers=ROBO)
    assert s.get(f"/status/{pid}").json()["estado"] == "cadastrando"
    s.fila.post(f"/v1/fila/{pid}/baixa", headers=ROBO, json={"ok": True, "processo_id": 4321})
    st = s.get(f"/status/{pid}").json()
    assert st["estado"] == "cadastrado" and str(st["processo_id"]) == "4321"   # a fila guarda como texto


def test_estado_erro_mostra_o_motivo_e_nao_vaza_o_pedido(s):
    pid = s.post("/confirmar", json={"campos": CAMPOS}).json()["fila_id"]
    s.fila.post("/v1/fila/proximo", headers=ROBO)
    s.fila.post(f"/v1/fila/{pid}/baixa", headers=ROBO, json={"ok": False, "erro": "Vara nao encontrada", "definitivo": True})
    st = s.get(f"/status/{pid}").json()
    assert st["estado"] == "erro" and "Vara nao encontrada" in st["erro"]
    assert "Empresa Ficticia" not in s.get(f"/status/{pid}").text    # nome de cliente nao volta pelo status


def test_estado_de_pedido_inexistente_e_404_e_exige_login(s):
    assert s.get("/status/9999").status_code == 404
    cf.app.dependency_overrides.clear()
    assert TestClient(cf.app, follow_redirects=False).get("/status/1").status_code in (401, 503)


def test_o_robo_real_puxa_o_pedido_da_pagina_no_formato_de_um_email_do_copilot(s, monkeypatch):
    import extrator_fila_cliente as efc
    pid = s.post("/confirmar", json={"campos": CAMPOS}).json()["fila_id"]
    monkeypatch.setattr(efc.requests, "post", lambda url, headers=None, **kw: s.fila.post("/v1" + url.split("/v1")[1], headers=ROBO, **kw))
    itens = efc.FilaCliente("http://fila", "k").puxar()
    assert len(itens) == 1 and itens[0]["fila_id"] == pid
    d = itens[0]["dados_diretos"]
    assert d["cnj"] == CNJ and d["cliente"] == "Empresa Ficticia Ltda" and d["advogado"] == "Marcello Silva Nunes Leite"


def test_assunto_dos_itens_da_fila_cai_em_trabalhista():
    """O robo escolhe o mapeamento pelo ASSUNTO; o item da fila tem '[FILA] pedido N CNJ ...'. So' funciona porque
    o padrao e' trabalhista: ao ligar o civel pela fila, isto precisa mudar (rotear por tipo_cadastro/natureza)."""
    from automacao_legalone_completa import detectar_tipo_forms_pelo_assunto
    cfg = detectar_tipo_forms_pelo_assunto(f"[FILA] pedido 7 CNJ {CNJ}")
    assert cfg["natureza_default"] == "Trabalhista" and cfg["modulo_mapeamento"] == "forms_mapping"


# ---- reenvio depois de erro: a propria fila reabre o pedido (extrator_fila/api.py); aqui so' se prova que a pagina usa isso
def _termina_em_erro(s, pid, motivo="Vara nao encontrada"):
    s.fila.post("/v1/fila/proximo", headers=ROBO)
    s.fila.post(f"/v1/fila/{pid}/baixa", headers=ROBO, json={"ok": False, "erro": motivo, "definitivo": True})


def test_reenviar_depois_de_erro_reabre_o_mesmo_pedido_com_os_dados_corrigidos(s):
    pid = s.post("/confirmar", json={"campos": CAMPOS}).json()["fila_id"]
    _termina_em_erro(s, pid)
    r = s.post("/confirmar", json={"campos": {**CAMPOS, "procedimento": "Rito Ordinario"}})
    assert r.status_code == 200 and r.json()["fila_id"] == pid and r.json()["reaberto"] is True and r.json()["duplicado"] is False
    assert s.get(f"/status/{pid}").json()["estado"] == "na fila"            # voltou para a fila, sem o erro antigo
    p = s.fila.post("/v1/fila/proximo", headers=ROBO).json()
    assert p["id"] == pid and p["dados"]["procedimento"] == "Rito Ordinario"   # o robo recebe o dado CORRIGIDO


@pytest.mark.parametrize("fase", ["na fila", "cadastrando", "cadastrado"])
def test_reenviar_nunca_recadastra_o_que_esta_na_fila_em_andamento_ou_ja_cadastrado(s, fase):
    pid = s.post("/confirmar", json={"campos": CAMPOS}).json()["fila_id"]
    if fase != "na fila":
        s.fila.post("/v1/fila/proximo", headers=ROBO)
    if fase == "cadastrado":
        s.fila.post(f"/v1/fila/{pid}/baixa", headers=ROBO, json={"ok": True, "processo_id": 1})
    r = s.post("/confirmar", json={"campos": {**CAMPOS, "procedimento": "outro"}})
    assert r.status_code == 200 and r.json()["duplicado"] is True and r.json()["fila_id"] == pid and not r.json()["reaberto"]
