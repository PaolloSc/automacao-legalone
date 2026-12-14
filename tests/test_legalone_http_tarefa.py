"""Tarefa com etapas pelo form interno (legalone_http_cadastro.criar_tarefa_http)."""
from urllib.parse import parse_qsl, urlencode

import legalone_http_cadastro as h
import pytest


@pytest.fixture(autouse=True)
def _sem_flag_da_api(monkeypatch):
    # O .env do robo liga LEGALONE_TAREFA_API=1; aqui se testa o caminho do form interno.
    monkeypatch.setenv("LEGALONE_TAREFA_API", "0")

# Form serializado como a tela entrega: solicitante (28576, logado) + responsavel
# do processo (43) + 1 linha vazia, e um lembrete para cada um.
FORM = urlencode([
    ("Descricao", ""), ("DtInicial", ""), ("DtFinal", ""), ("RecoverySteps", "False"),
    ("Envolvidos.Index", "s"), ("Envolvidos[s].EnvolvidoId", "28576"),
    ("Envolvidos[s].EnvolvidoText", "Paollo Sanchez"), ("Envolvidos[s].IsSolicitante", "true"),
    ("Envolvidos.Index", "r"), ("Envolvidos[r].EnvolvidoId", "43"), ("Envolvidos[r].EnvolvidoEfetivoId", "43"),
    ("Envolvidos[r].EnvolvidoText", "Monica"), ("Envolvidos[r].IsSolicitante", "false"),
    ("Envolvidos.Index", "v"), ("Envolvidos[v].EnvolvidoId", ""),
    ("Lembretes.Index", "ls"), ("Lembretes[ls].EnvolvidoId", "28576"),
    ("Lembretes.Index", "lr"), ("Lembretes[lr].EnvolvidoId", "43"),
    ("Lembretes[lr].ConfiguracoesDeLembretes[x].Id", ""),
])
USUARIOS = {"Maria Karolyne Moraes Malard": 16575, "Lídia de Souza Rodrigues Fonseca": 16580, "Paollo Sanchez": 28576}
ETAPAS = [{"nome": "Revisar cadastro", "responsavel": "Maria Karolyne Moraes Malard"},
          {"nome": "Ciência", "responsavel": "Paollo Sanchez"}]


class Resp:
    def __init__(self, text="", json=None, status=200):
        self._t, self._j, self.status, self.ok = text, json, status, status < 400

    def text(self):
        return self._t

    def json(self):
        return self._j


class Request:
    def __init__(self, post_status=302, salva=True):
        self.posts, self.post_status, self.salva = [], post_status, salva

    def get(self, url, params=None):
        if url == h.BUSCA_PROCESSO_URL:
            return Resp("navigation.create('[{\"Id\":9006,\"Label\":\"x\"}]', 'lawsuits')")
        if url == h.LOOKUP_USUARIO:
            rows = [{"Id": i, "Value": n} for n, i in USUARIOS.items() if params["term"].lower() in n.lower()]
            return Resp(json={"Rows": rows})
        return Resp("Cadastro do processo X" if self.posts and self.salva else "")

    def post(self, url, data=None, headers=None, max_redirects=None):
        self.posts.append(dict(parse_qsl(data, keep_blank_values=True)) | {"_raw": data})
        return Resp(status=self.post_status)


class Page:
    def __init__(self, request):
        self.context = type("C", (), {"request": request})()

    def goto(self, *a, **k):
        pass

    def wait_for_function(self, *a, **k):
        pass

    def evaluate(self, js):
        return FORM


def _criar(req, etapas=ETAPAS):
    return h.criar_tarefa_http(Page(req), "X", "Cadastro do processo X", "26/11/2026", "28/11/2026", etapas)


def test_cria_tarefa_com_etapas_so_com_solicitante_e_maria():
    req = Request()
    assert _criar(req)["estado"] == "OK"
    pares = parse_qsl(req.posts[0]["_raw"], keep_blank_values=True)
    corpo = dict(pares)
    assert corpo["Descricao"] == "Cadastro do processo X" and corpo["RecoverySteps"] == "True"
    passos = [v for k, v in pares if k.endswith(".Description")]
    assert passos == ["Revisar cadastro", "Ciência"]
    assert [v for k, v in pares if k.endswith(".ResponsableId")] == ["16575", "28576"]
    assert [v for k, v in pares if k.endswith(".DeadlineCount")] == ["0", "0"]
    # tipo das etapas: Publicacao / Verificacao (escolha do usuario em 14/12/2026)
    assert [v for k, v in pares if k.endswith(".TypeId")] == ["subtipo_334"] * 2
    assert [v for k, v in pares if k.endswith(".TypeText")] == ["Publicação / Verificação"] * 2
    # responsavel do processo (43) virou a Maria; linha vazia saiu; ninguem mais.
    assert {v for k, v in pares if k.endswith("EnvolvidoId")} == {"28576", "16575"}
    assert corpo["Envolvidos[r].EnvolvidoText"] == "Maria Karolyne Moraes Malard"
    assert [v for k, v in pares if k == "Envolvidos.Index"] == ["s", "r"]
    assert "Lembretes[lr].ConfiguracoesDeLembretes[x].Id" in corpo


def test_usuario_ambiguo_falha_antes_sem_postar():
    req = Request()
    r = _criar(req, [{"nome": "Revisar cadastro", "responsavel": "Maria"}])
    assert r["estado"] == "FALHOU_ANTES" and not req.posts


def test_post_sem_confirmacao_e_incerto():
    req = Request(post_status=500, salva=False)
    assert _criar(req)["estado"] == "INCERTO"


def test_http_200_com_lista_ainda_vazia_nao_autoriza_reenvio():
    req = Request(post_status=200, salva=False)
    assert _criar(req)["estado"] == "INCERTO"
    assert len(req.posts) == 1


def test_envio_200_confirmado_na_lista_e_sucesso():
    req = Request(post_status=200, salva=True)
    assert _criar(req)["estado"] == "OK"
    assert len(req.posts) == 1


def test_erro_de_validacao_apos_envio_fica_no_diagnostico_sem_reenviar():
    class FormRecusado(Request):
        def post(self, *args, **kwargs):
            super().post(*args, **kwargs)
            return Resp('<span class="field-validation-error">Informe a data</span>', status=200)

    req = FormRecusado(salva=False)
    resultado = _criar(req)
    assert resultado["estado"] == "INCERTO"
    assert "Informe a data" in resultado["erro"]
    assert len(req.posts) == 1


def test_cadastro_nao_abre_navegador_antigo_apos_200_sem_confirmacao(monkeypatch):
    from legalone_cadastro import LegalOneCadastro

    req = Request(post_status=200, salva=False)
    bot = object.__new__(LegalOneCadastro)
    bot.page = Page(req)
    monkeypatch.setattr(bot, "garantir_sessao_ativa", lambda: True)

    def proibir_fallback(*args):
        raise AssertionError("Nao pode iniciar outra criacao apos um POST incerto")

    monkeypatch.setattr(bot, "_garantir_pagina_processo_edicao", proibir_fallback)
    bot.criar_tarefas_pos_cadastro({"cnj": "X", "advogado": "Paollo Sanchez"})
    assert len(req.posts) == 1
