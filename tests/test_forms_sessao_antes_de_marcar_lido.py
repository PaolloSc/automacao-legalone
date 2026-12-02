"""Sessao do Forms expirada nao pode custar o e-mail.

Incidente 29/10/2026: o monitor marcava o e-mail como lido e gravava no estado
antes do extrator descobrir que a sessao tinha caido; 63 pedidos ficaram
parados. E o Forms passou a redirecionar para forms.cloud.microsoft, que o
loop de login manual nao reconhecia.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import forms_api_cliente
import outlook_monitor_graph as omg
from forms_extractor import url_forms_logada

LINK = "https://forms.office.com/Pages/DesignPage.aspx#FormId=Aosws2AxO0aLjM_abc"


def _monitor(monkeypatch, sessao_ok):
    msg = {
        "id": "M1",
        "internetMessageId": "<m1@x>",
        "subject": "Nova resposta de Cadastro de processos NOVOS LegalOne trabalhista",
        "from": {"emailAddress": {"address": "no-reply@forms.mail.microsoft"}},
        "receivedDateTime": "2026-10-29T15:00:00Z",
        "body": {"content": f'<a href="{LINK}">ver</a>'},
    }
    mon = object.__new__(omg.OutlookMonitorGraph)
    mon.user_email = "robo@x"
    mon.assunto_filtro = ["Cadastro de processos NOVOS LegalOne trabalhista"]
    mon.remetente_filtro = "microsoft"
    mon.emails_processados = set()
    mon._headers = lambda: {}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"value": [msg]}

    patches = []
    chamadas = []
    monkeypatch.setattr(omg.requests, "get", lambda *a, **k: Resp())
    monkeypatch.setattr(omg.requests, "patch", lambda *a, **k: patches.append(a))
    monkeypatch.setattr(omg, "_save_state", lambda ids: None)

    def _valida(state, form_id, tenant, user):
        chamadas.append(form_id)
        return sessao_ok

    monkeypatch.setattr(forms_api_cliente, "sessao_forms_valida", _valida)
    return mon, patches, chamadas


def test_sessao_expirada_nao_marca_lido_nem_grava_estado(monkeypatch):
    mon, patches, chamadas = _monitor(monkeypatch, sessao_ok=False)
    assert mon.buscar_novos_emails() == []
    assert patches == []
    assert mon.emails_processados == set()
    assert chamadas == ["Aosws2AxO0aLjM_abc"]


def test_sessao_valida_segue_o_fluxo(monkeypatch):
    mon, patches, _ = _monitor(monkeypatch, sessao_ok=True)
    assert len(mon.buscar_novos_emails()) == 1
    assert len(patches) == 1
    assert "<m1@x>" in mon.emails_processados


def test_state_json_ausente_conta_como_sessao_ruim(tmp_path):
    assert not forms_api_cliente.sessao_forms_valida(
        str(tmp_path / "nao_existe.json"), "F", "T", "U")


def test_login_reconhece_dominio_novo():
    assert url_forms_logada("https://forms.cloud.microsoft/pages/designpagev2.aspx?id=X")
    assert url_forms_logada("https://forms.office.com/Pages/DesignPage.aspx")
    assert not url_forms_logada("https://login.microsoftonline.com/common/oauth2")
    assert not url_forms_logada("https://forms.cloud.microsoft/login?x=1")


def test_link_no_dominio_novo_e_reconhecido():
    mon = object.__new__(omg.OutlookMonitorGraph)
    assert mon.extrair_link_forms('href="https://forms.cloud.microsoft/r/abc"') == "https://forms.cloud.microsoft/r/abc"


def test_email_do_copilot_nao_depende_da_sessao_do_forms(monkeypatch):
    """Com a sessao do Forms ruim, e-mail do Copilot segue (e nem confere a sessao)."""
    mon, patches, chamadas = _monitor(monkeypatch, sessao_ok=False)
    msg = {
        "id": "C1", "internetMessageId": "<c1@x>",
        "subject": omg.OutlookMonitorGraph.COPILOT_ASSUNTO,
        "from": {"emailAddress": {"address": "robo@x"}},
        "receivedDateTime": "2026-12-02T10:00:00Z",
        "body": {"content": '{"cnj": "0010481-42.2025.5.03.0097", "cliente": "Teste"}'},
    }

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"value": [msg]}

    monkeypatch.setattr(omg.requests, "get", lambda *a, **k: Resp())
    achados = mon.buscar_novos_emails()
    assert len(achados) == 1 and achados[0]["dados_diretos"]["cnj"].startswith("0010481")
    assert chamadas == [] and "<c1@x>" in mon.emails_processados
