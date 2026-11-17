"""Fixtures globais dos testes."""
import pytest


@pytest.fixture(autouse=True)
def _flags_de_roteamento_neutras(monkeypatch):
    """O .env real e carregado no import (load_dotenv) e liga flags de producao
    como LEGALONE_CADASTRO_HTTP=1. Teste nao pode depender do .env da maquina:
    quem precisa da flag liga com monkeypatch.setenv."""
    monkeypatch.delenv("LEGALONE_CADASTRO_HTTP", raising=False)
