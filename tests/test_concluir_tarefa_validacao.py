"""Clique em 'Validei' no Teams -> e-mail 'LegalOne - Validacao Concluida' -> a tarefa
de quem validou vira Cumprido no Legal One (revisora -> Revisar cadastro; advogado -> Ciencia)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import legalone_api_tarefa as tapi
from legalone_cadastro import LegalOneCadastro

CNJ = "0012359-58.2026.5.03.0164"


class Client:
    configured = True

    def __init__(self, tarefas=None, patch=(200, {}), api_fora=False):
        self.tarefas = tarefas if tarefas is not None else {}  # descricao -> (id, statusId)
        self.patches, self._patch, self.api_fora = [], patch, api_fora

    def get_json(self, path, params=None):
        if self.api_fora:
            return {}
        if path == "tasks":
            d = params["$filter"].split("'", 1)[1].rsplit("'", 1)[0].replace("''", "'")
            return {"value": [{"id": self.tarefas[d][0]}] if d in self.tarefas else []}
        tid = int(path.split("/")[1])
        return {"id": tid, "statusId": next(s for i, s in self.tarefas.values() if i == tid)}

    def patch_json(self, path, payload):
        self.patches.append((path, payload))
        return self._patch


def test_conclui_a_tarefa_pendente():
    c = Client({tapi.descricao_revisao(CNJ): (91321, 0)})
    r = tapi.concluir_tarefa(c, tapi.descricao_revisao(CNJ))
    assert r["estado"] == "OK" and c.patches == [("tasks/91321", {"statusId": 1})]


def test_ja_concluida_nao_repete_o_patch():
    c = Client({tapi.descricao_ciencia(CNJ): (91322, 1)})
    assert tapi.concluir_tarefa(c, tapi.descricao_ciencia(CNJ))["estado"] == "JA_CONCLUIDA"
    assert c.patches == []


def test_sem_tarefa_ou_api_fora_ou_patch_recusado():
    assert tapi.concluir_tarefa(Client(), "x")["estado"] == "NAO_ENCONTRADA"
    assert tapi.concluir_tarefa(Client(api_fora=True), "x")["estado"] == "FALHOU"
    c = Client({"x": (1, 0)}, patch=(403, {"erro": "sem permissao"}))
    r = tapi.concluir_tarefa(c, "x")
    assert r["estado"] == "FALHOU" and "403" in r["erro"]


def _bot(monkeypatch, client):
    import legalone_api_client
    monkeypatch.setattr(legalone_api_client.LegalOneApiClient, "from_env", staticmethod(lambda: client))
    return object.__new__(LegalOneCadastro)


def test_revisora_conclui_revisar_e_advogado_conclui_ciencia(monkeypatch):
    c = Client({tapi.descricao_revisao(CNJ): (1, 0), tapi.descricao_ciencia(CNJ): (2, 0)})
    bot = _bot(monkeypatch, c)
    bot.concluir_tarefa_validacao({"cnj": CNJ, "quem": "revisora"})
    bot.concluir_tarefa_validacao({"cnj": CNJ, "quem": "advogado"})
    assert [p for p, _ in c.patches] == ["tasks/1", "tasks/2"]


def test_quem_invalido_ou_sem_cnj_e_ignorado(monkeypatch):
    c = Client({tapi.descricao_revisao(CNJ): (1, 0)})
    bot = _bot(monkeypatch, c)
    bot.concluir_tarefa_validacao({"cnj": CNJ, "quem": "maria"})
    bot.concluir_tarefa_validacao({"quem": "revisora"})
    assert c.patches == []
