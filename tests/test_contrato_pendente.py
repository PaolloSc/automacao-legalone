import json

import contrato_pendente as cp


def test_registrar_uma_pendencia_por_cnj(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "ARQ", tmp_path / "p.json")
    d = {"cnj": "0001234-56.2026.5.03.0001", "cliente": "Cliente Ficticio", "advogado": "Adv", "legalone_api_id": 77}
    cp.registrar(d)
    cp.registrar(d)  # reenvio nao duplica
    cp.registrar({"cliente": "sem cnj"})  # sem CNJ nao registra
    itens = json.loads((tmp_path / "p.json").read_text(encoding="utf8"))
    assert len(itens) == 1 and itens[0]["status"] == "pendente" and itens[0]["processo_id"] == 77
    assert [i["cnj"] for i in cp.abertas()] == [d["cnj"]]


def test_arquivo_ausente_ou_corrompido_nao_quebra(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "ARQ", tmp_path / "p.json")
    assert cp.abertas() == []
    (tmp_path / "p.json").write_text("{lixo", encoding="utf8")
    assert cp.abertas() == []


# ---- troca do contrato (Financeiro respondeu) ----
class _Resp:
    ok = True

    def __init__(self, rows):
        self._rows = rows

    def json(self):
        return {"Rows": self._rows}


class _Req:
    def __init__(self, rows):
        self.rows = rows

    def get(self, url, params=None, headers=None):
        return _Resp(self.rows)


class _Pagina:
    """Tela falsa: guarda o contrato; o 'envio' (JS_TROCAR) muda ele se pegar=True."""

    def __init__(self, rows, atual, pegar=True):
        self.context = type("C", (), {"request": _Req(rows)})()
        self.atual, self.pegar, self.trocas = atual, pegar, []

    def goto(self, *a, **k): pass
    def wait_for_selector(self, *a, **k): pass

    def evaluate(self, js, arg=None):
        if arg is None:
            return {"id": self.atual, "texto": ""}
        self.trocas.append(arg)
        if self.pegar:
            self.atual = arg["id"]
        return {"ok": self.pegar}


LINHAS = [{"Id": 67, "Value": "Hon - 0000060/001", "ContratanteId": 139, "ContratanteText": "BQI"},
          {"Id": 92, "Value": "Hon - 0000080/001", "ContratanteId": 1559, "ContratanteText": "Pro bono"}]


def test_troca_so_por_contrato_do_cliente_e_confere_a_tela():
    import legalone_http_cadastro as h
    ok = h.trocar_contrato_http(_Pagina(LINHAS, "92"), 9196, "Hon - 0000060/001", 139)
    assert ok["sucesso"] and ok["estado"] == "OK" and ok["depois"]["id"] == "67"
    de_outro = h.trocar_contrato_http(_Pagina(LINHAS, "92"), 9196, "Hon - 0000060/001", 555)
    assert not de_outro["sucesso"] and de_outro["estado"] == "BLOQUEADO"  # contrato de outro cliente
    ja = h.trocar_contrato_http(_Pagina(LINHAS, "67"), 9196, "Hon - 0000060/001", 139)
    assert ja["estado"] == "JA_ESTAVA"
    nao_pegou = h.trocar_contrato_http(_Pagina(LINHAS, "92", pegar=False), 9196, "Hon - 0000060/001", 139)
    assert not nao_pegou["sucesso"] and nao_pegou["estado"] == "FALHOU"  # a tela relida manda, nao o envio


class _Api:
    def get_json(self, path, params=None):
        if path.startswith("Lawsuits/"):
            return {"participants": [{"type": "Customer", "contactId": 139}]}
        return {"value": [{"id": 9196}]}


def test_corrigir_so_age_com_resposta_e_sessao(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "ARQ", tmp_path / "p.json")
    d = {"cnj": "0001234-56.2026.5.03.0001", "cliente": "BQI", "advogado": "A", "legalone_api_id": 9196}
    cp.registrar(d)
    pag = _Pagina(LINHAS, "92")
    assert cp.corrigir_respondidas(lambda: pag, _Api()) == 0 and pag.trocas == []  # ninguem respondeu
    assert cp.responder(d["cnj"], "Hon - 0000060/001")
    assert cp.corrigir_respondidas(lambda: None, _Api()) == 0  # sem sessao logada
    assert cp.respondidas()  # continua na fila
    assert cp.corrigir_respondidas(lambda: pag, _Api()) == 1
    assert [i["status"] for i in cp._ler()] == ["corrigido"] and pag.atual == "67"


def test_contrato_recusado_reabre_o_pedido_e_avisa_o_financeiro(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "ARQ", tmp_path / "p.json")
    cp.registrar({"cnj": "X-1", "legalone_api_id": 9196})
    cp.responder("X-1", "Hon - 0000099/001")  # nao existe no lookup
    pag = _Pagina(LINHAS, "92")
    avisos = []
    assert cp.corrigir_respondidas(lambda: pag, _Api(), avisar=lambda it, m: avisos.append((it["cnj"], m))) == 0
    it = cp._ler()[0]
    assert it["status"] == "pendente" and it["erro"] and pag.trocas == []  # reaberto, nada trocado
    assert avisos and avisos[0][0] == "X-1"                                # Financeiro foi avisado
    assert cp.respondidas() == []                                          # nao repete sozinho


def test_resposta_digitada_sem_prefixo_vira_nome_do_contrato(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "ARQ", tmp_path / "p.json")
    for digitado in ("0000080/001", "hon 0000080 / 001", " Hon - 0000080/001 ",
                     "000080001", "0000080001", "80001", "80/1", "Hon-80/001"):
        assert cp.normalizar_contrato(digitado) == "Hon - 0000080/001"
    assert cp.normalizar_contrato("nao sei") == "nao sei"  # sem numero: nao inventa, o robo recusa
    assert cp.normalizar_contrato("123") == "123" and cp.normalizar_contrato("11999998888777") == "11999998888777"
    cp.registrar({"cnj": "X-9", "legalone_api_id": 1})
    cp.responder("X-9", "0000080/001")
    assert cp._ler()[0]["contrato_correto"] == "Hon - 0000080/001"


def test_processo_inexistente_tenta_algumas_vezes_antes_de_virar_erro(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "ARQ", tmp_path / "p.json")
    cp.registrar({"cnj": "X-7"})  # sem processo_id: a busca pelo CNJ nao acha
    cp.responder("X-7", "Hon - 0000060/001")

    class SemProcesso(_Api):
        def get_json(self, path, params=None):
            return {"value": []}
    pag = _Pagina(LINHAS, "92")
    for _ in range(cp.MAX_TENTATIVAS_SEM_PROCESSO - 1):  # indexacao tardia: continua na fila
        assert cp.corrigir_respondidas(lambda: pag, SemProcesso()) == 0
        assert cp._ler()[0]["status"] == "respondido"
    assert cp.corrigir_respondidas(lambda: pag, SemProcesso()) == 0
    assert cp._ler()[0]["status"] == "erro" and pag.trocas == []
    assert cp.respondidas() == []  # agora sim nao volta na fila


def test_resposta_repetida_de_processo_ja_corrigido_nao_refaz_a_troca(tmp_path, monkeypatch):
    """Cada troca recalcula as horas no Legal One: e-mail repetido/atrasado nao pode reabrir."""
    monkeypatch.setattr(cp, "ARQ", tmp_path / "p.json")
    cp.registrar({"cnj": "X-2", "legalone_api_id": 9196})
    cp.responder("X-2", "Hon - 0000060/001")
    pag = _Pagina(LINHAS, "92")
    assert cp.corrigir_respondidas(lambda: pag, _Api()) == 1
    assert cp.responder("X-2", "Hon - 0000060/001") is False  # ja corrigido: ignorada
    assert cp._ler()[0]["status"] == "corrigido"
    assert cp.corrigir_respondidas(lambda: pag, _Api()) == 0 and len(pag.trocas) == 1


def test_cliente_nao_lido_pela_api_nao_vira_recusa(tmp_path, monkeypatch):
    """API fora do ar => get_json {} => nao pode virar 'contrato de outro cliente'."""
    monkeypatch.setattr(cp, "ARQ", tmp_path / "p.json")
    cp.registrar({"cnj": "X-3", "legalone_api_id": 9196})
    cp.responder("X-3", "Hon - 0000060/001")

    class ApiFora(_Api):
        def get_json(self, path, params=None):
            return {}
    pag = _Pagina(LINHAS, "92")
    assert cp.corrigir_respondidas(lambda: pag, ApiFora()) == 0
    assert cp._ler()[0]["status"] == "respondido" and pag.trocas == []  # tenta no proximo ciclo


def test_obter_pagina_que_levanta_nao_derruba(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "ARQ", tmp_path / "p.json")
    cp.registrar({"cnj": "X-4", "legalone_api_id": 1})
    cp.responder("X-4", "Hon - 0000060/001")

    def quebra():
        raise RuntimeError("login falhou")
    assert cp.corrigir_respondidas(quebra, _Api()) == 0
    assert cp._ler()[0]["status"] == "respondido"


def test_arquivo_corrompido_nao_e_sobrescrito_em_silencio(tmp_path, monkeypatch):
    arq = tmp_path / "p.json"
    monkeypatch.setattr(cp, "ARQ", arq)
    arq.write_text('[{"cnj": "A-1", "status": "pendente"', encoding="utf8")  # JSON cortado
    cp.registrar({"cnj": "B-2"})
    assert [i["cnj"] for i in cp._ler()] == ["B-2"]
    assert any(f.name.startswith("p.corrompido") for f in tmp_path.iterdir())  # a copia ficou guardada


def test_cnj_recadastrado_depois_de_corrigido_ganha_pendencia_nova(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "ARQ", tmp_path / "p.json")
    d = {"cnj": "X-5", "legalone_api_id": 100}
    cp.registrar(d)
    cp.registrar(d)  # reenvio com a pendencia aberta: nao duplica
    assert len(cp._ler()) == 1
    cp.responder("X-5", "Hon - 0000060/001")
    assert cp.corrigir_respondidas(lambda: _Pagina(LINHAS, "92"), _Api()) == 1  # corrigido
    cp.registrar({**d, "legalone_api_id": 200})  # processo apagado e recriado como provisorio
    itens = cp._ler()
    assert len(itens) == 1 and itens[0]["status"] == "pendente" and itens[0]["processo_id"] == 200
    assert cp.responder("X-5", "Hon - 0000060/001") is True  # e a nova resposta vale
