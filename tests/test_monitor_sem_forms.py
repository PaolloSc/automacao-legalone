"""O Forms foi extinto (03/12/2026): o monitor so le Copilot e correcao do Teams.

Antes, e-mail de resposta do Forms com a sessao Microsoft vencida ficava nao lido
e voltava a cada 5 min para sempre (02/12 11:33 em diante, 401 no formapi).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import outlook_monitor_graph as omg

FORMS = {
    "id": "F1", "internetMessageId": "<f1@x>",
    "subject": "Nova resposta de Cadastro de processos NOVOS LegalOne trabalhista",
    "from": {"emailAddress": {"address": "no-reply@forms.mail.microsoft"}},
    "receivedDateTime": "2026-12-03T09:00:00Z",
    "body": {"content": '<a href="https://forms.office.com/Pages/DesignPage.aspx#FormId=X">ver</a>'},
}
COPILOT = {
    "id": "C1", "internetMessageId": "<c1@x>",
    "subject": omg.OutlookMonitorGraph.COPILOT_ASSUNTO,
    "from": {"emailAddress": {"address": "robo@x"}},
    "receivedDateTime": "2026-12-03T09:00:00Z",
    "body": {"content": '{"cnj": "0010481-42.2025.5.03.0097", "cliente": "Teste"}'},
}


def _monitor(monkeypatch, mensagens):
    mon = object.__new__(omg.OutlookMonitorGraph)
    mon.user_email = "robo@x"
    mon.emails_processados = set()
    mon._headers = lambda: {}
    urls, patches = [], []

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"value": mensagens}

    monkeypatch.setattr(omg.requests, "get", lambda url, **k: urls.append(url) or Resp())
    monkeypatch.setattr(omg.requests, "patch", lambda *a, **k: patches.append(a))
    monkeypatch.setattr(omg, "_save_state", lambda ids: None)
    return mon, urls, patches


def test_email_do_forms_e_ignorado(monkeypatch):
    mon, urls, patches = _monitor(monkeypatch, [FORMS])
    assert mon.buscar_novos_emails() == []
    assert patches == [] and mon.emails_processados == set()
    assert "LegalOne trabalhista" not in urls[0]  # nem pede Forms na consulta


def test_copilot_continua_entrando(monkeypatch):
    mon, _, patches = _monitor(monkeypatch, [FORMS, COPILOT])
    achados = mon.buscar_novos_emails()
    assert [a["dados_diretos"]["cnj"] for a in achados] == ["0010481-42.2025.5.03.0097"]
    assert len(patches) == 1 and "<c1@x>" in mon.emails_processados


def test_resposta_do_financeiro_vira_dados_contrato(monkeypatch):
    ok = {**COPILOT, "id": "R1", "internetMessageId": "<r1@x>",
          "subject": omg.OutlookMonitorGraph.CONTRATO_ASSUNTO,
          "body": {"content": '{"cnj": "0010481-42.2025.5.03.0097", "contrato": "Hon - 0000060/001"}'}}
    sem_contrato = {**ok, "id": "R2", "internetMessageId": "<r2@x>",
                    "body": {"content": '{"cnj": "0010481-42.2025.5.03.0097"}'}}
    mon, urls, _ = _monitor(monkeypatch, [ok, sem_contrato])
    achados = mon.buscar_novos_emails()
    assert [a["dados_contrato"]["contrato"] for a in achados] == ["Hon - 0000060/001"]  # incompleta e' ignorada
    assert "Contrato Respondido" in urls[0]  # entra no filtro da consulta


def test_contrato_de_remetente_de_fora_e_ignorado(monkeypatch):
    corpo = {"content": '{"cnj": "0010481-42.2025.5.03.0097", "contrato": "Hon - 0000060/001"}'}
    de_fora = {**COPILOT, "id": "R3", "internetMessageId": "<r3@x>", "body": corpo,
               "subject": omg.OutlookMonitorGraph.CONTRATO_ASSUNTO,
               "from": {"emailAddress": {"address": "alguem@fora.com"}}}
    interno = {**de_fora, "id": "R4", "internetMessageId": "<r4@x>",
               "from": {"emailAddress": {"address": "ROBO@x"}}}
    mon, _, _ = _monitor(monkeypatch, [de_fora, interno])
    assert [a["entry_id"] for a in mon.buscar_novos_emails()] == ["R4"]
