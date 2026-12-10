"""Modelos de DECISOES (respostas reais do Forms de 10/12/2026, anonimizadas) passam pelo pipeline."""
import pytest

import automacao_legalone_completa as alc
from fixtures.copilot_payloads import DECISAO_CIVEL_MODELO, DECISAO_TRABALHISTA_MODELO, email_data_copilot
from test_e2e_mock_pipeline import _montar_automacao_fake


@pytest.mark.parametrize("modelo", [DECISAO_TRABALHISTA_MODELO, DECISAO_CIVEL_MODELO], ids=["trabalhista", "civel"])
def test_modelo_de_decisao_vira_decisao_sem_contrato(monkeypatch, tmp_path, modelo):
    import contrato_pendente as cp
    monkeypatch.setattr(cp, "ARQ", tmp_path / "pend.json")
    bot = _montar_automacao_fake(monkeypatch)
    bot.processar_email(email_data_copilot(modelo))
    dados = bot.legalone.chamadas[0]
    assert dados["tipo_tarefa_identificada"] == "DECISAO"
    assert dados["cnj"] == modelo["cnj"] and dados["situacao_pedido"] == modelo["situacao_pedido"]
    assert not dados.get("contrato_honorarios") and cp.abertas() == []


def test_cnj_com_19_digitos_e_recusado_antes_de_cadastrar(monkeypatch, tmp_path):
    """O Forms real aceitou um CNJ com 19 digitos; o robo recusa em vez de cadastrar errado."""
    import contrato_pendente as cp
    monkeypatch.setattr(cp, "ARQ", tmp_path / "pend.json")
    bot = _montar_automacao_fake(monkeypatch)
    bot.processar_email(email_data_copilot({**DECISAO_CIVEL_MODELO, "cnj": "0001234562024813000"}))
    assert bot.legalone.chamadas == [] and bot.stats["erros"] == 1
