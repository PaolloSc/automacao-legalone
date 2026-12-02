"""Tarefas pos-cadastro pela API oficial: duas tarefas (Revisar / Ciencia),
envolvido = usuario ativo achado por e-mail, vinculo ao processo."""
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import legalone_api_tarefa as tapi
from legalone_cadastro import LegalOneCadastro

AGORA = datetime(2026, 12, 2, 10, 0)
CNJ = "0010481-42.2025.5.03.0097"
USUARIOS = {"maria@x.br": (16575, True), "monica@x.br": (43, True), "victor@x.br": (29009, False)}


class FakeClient:
    configured = True

    def __init__(self, tarefas_existentes=(), falha_post=None, falha_vinculo=False, api_fora=False):
        self.existentes = set(tarefas_existentes)
        self.falha_post, self.falha_vinculo, self.api_fora = falha_post, falha_vinculo, api_fora
        self.posts = []
        self._id = 90000

    def get_json(self, path, params=None):
        if self.api_fora:
            return {}
        filtro = params["$filter"]
        valor = filtro.split("'", 1)[1].rsplit("'", 1)[0].replace("''", "'")
        if path == "users":
            u = USUARIOS.get(valor)
            return {"value": [{"id": u[0], "isActive": u[1]}] if u else []}
        if path == "tasks":
            return {"value": [{"id": 1}] if valor in self.existentes else []}
        if path == "Lawsuits":
            return {"value": [{"id": 9006, "folder": "x"}]}
        raise AssertionError(path)

    def post_json(self, path, payload):
        self.posts.append((path, payload))
        if path == "tasks":
            if self.falha_post:
                return self.falha_post
            self._id += 1
            return 201, {"id": self._id}
        if self.falha_vinculo:
            return 400, {"error": "x"}
        return 201, {"id": 1}


def _tarefa(desc, email):
    return {"descricao": desc, "envolvido_email": email,
            "inicio": AGORA, "conclusao": AGORA + timedelta(days=2)}


def test_cria_duas_tarefas_com_envolvido_e_vinculo():
    c = FakeClient()
    rs = tapi.criar_tarefas_pos_cadastro(c, 9006, [
        _tarefa(f"Revisar cadastro do processo {CNJ}", "maria@x.br"),
        _tarefa(f"Processo {CNJ} cadastrado — ciência", "monica@x.br")])
    assert [r["estado"] for r in rs] == ["OK", "OK"]
    tasks = [p for path, p in c.posts if path == "tasks"]
    assert [t["participants"][0]["contact"]["id"] for t in tasks] == [16575, 43]
    assert all(t["typeId"] == 4 and t["status"] == {"id": 0} for t in tasks)
    assert tasks[0]["endDateTime"] == "2026-12-04T10:00:00"
    vinculos = [(path, p) for path, p in c.posts if path.endswith("/relationships")]
    assert vinculos == [("tasks/90001/relationships", {"linkId": 9006, "linkType": "Litigation"}),
                        ("tasks/90002/relationships", {"linkId": 9006, "linkType": "Litigation"})]


def test_usuario_inativo_ou_desconhecido_nao_cria():
    c = FakeClient()
    assert tapi.criar_tarefa(c, _tarefa("a", "victor@x.br"), 1)["estado"] == "FALHOU"
    assert tapi.criar_tarefa(c, _tarefa("b", "ninguem@x.br"), 1)["estado"] == "FALHOU"
    assert c.posts == []


def test_nao_duplica_tarefa_com_mesma_descricao():
    c = FakeClient(tarefas_existentes={"Revisar cadastro do processo X"})
    r = tapi.criar_tarefa(c, _tarefa("Revisar cadastro do processo X", "maria@x.br"), 1)
    assert r["estado"] == "JA_EXISTE" and c.posts == []


def test_api_fora_nao_posta():
    c = FakeClient(api_fora=True)
    assert tapi.criar_tarefa(c, _tarefa("a", "maria@x.br"), 1)["estado"] == "FALHOU"
    assert c.posts == []


def test_sem_resposta_no_post_e_incerto_e_recusa_e_falhou():
    assert tapi.criar_tarefa(FakeClient(falha_post=(0, {})), _tarefa("a", "maria@x.br"), 1)["estado"] == "INCERTO"
    assert tapi.criar_tarefa(FakeClient(falha_post=(403, {})), _tarefa("a", "maria@x.br"), 1)["estado"] == "FALHOU"


def test_vinculo_falhou_e_incerto_com_id():
    r = tapi.criar_tarefa(FakeClient(falha_vinculo=True), _tarefa("a", "maria@x.br"), 1)
    assert r["estado"] == "INCERTO" and r["id"] == 90001


def test_aspas_no_filtro_odata():
    c = FakeClient(tarefas_existentes={"d'Avila"})
    assert tapi.criar_tarefa(c, _tarefa("d'Avila", "maria@x.br"), 1)["estado"] == "JA_EXISTE"


def test_flag_ligada_usa_api_e_nao_abre_navegador(monkeypatch):
    monkeypatch.setenv("LEGALONE_TAREFA_API", "1")
    bot = object.__new__(LegalOneCadastro)
    bot.page = None
    chamado = {}
    bot.garantir_sessao_ativa = lambda: (_ for _ in ()).throw(AssertionError("abriu navegador"))
    bot._criar_tarefas_pela_api = lambda cnj, tarefas: chamado.update(cnj=cnj, n=len(tarefas))
    bot.criar_tarefas_pos_cadastro({"cnj": CNJ, "advogado": "Monica Pinheiro"})
    assert chamado == {"cnj": CNJ, "n": 2}


def test_flag_desligada_mantem_caminho_antigo(monkeypatch):
    monkeypatch.delenv("LEGALONE_TAREFA_API", raising=False)
    assert tapi.ligada() is False
