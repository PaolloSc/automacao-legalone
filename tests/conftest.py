"""Fixtures globais dos testes."""
import pytest


@pytest.fixture(autouse=True)
def _flags_de_roteamento_neutras(monkeypatch):
    """O .env real e carregado no import (load_dotenv) e liga flags de producao
    como LEGALONE_CADASTRO_HTTP=1. Teste nao pode depender do .env da maquina:
    quem precisa da flag liga com monkeypatch.setenv."""
    monkeypatch.delenv("LEGALONE_CADASTRO_HTTP", raising=False)


@pytest.fixture(autouse=True)
def _teste_nao_toca_a_producao(monkeypatch, tmp_path):
    """O .env real traz as URLs dos fluxos do Power Automate: um teste que chegasse em
    _pedir_contrato_ao_financeiro (etc.) postaria um card de verdade no Teams. E a fila de
    pendencias de contrato e' um arquivo real. 10/12/2026: a suite criou uma pendencia falsa
    (Livia Milena / NAO LOCALIZADO) e disparou card. Quem precisa de URL usa monkeypatch.setenv."""
    for var in ("FLUXO_PEDIR_CONTRATO_URL", "TEAMS_VALIDACAO_FLOW_URL", "TEAMS_AVISO_FLOW_URL"):
        monkeypatch.delenv(var, raising=False)
    try:
        import contrato_pendente
        monkeypatch.setattr(contrato_pendente, "ARQ", tmp_path / "pendencias_contrato.json")
    except ImportError:
        pass
