"""Exportacao da lista de contratos: cobertura por dezena, teto e envio so se configurado."""
import pytest

import contratos_export as ce


def linhas(*numeros, contratante="Zirtam", sit="Vigente"):
    return [{"Id": n, "Value": f"Hon - {n}", "ContratanteId": 7, "ContratanteText": contratante,
             "Descricao": "d", "SituacaoText": sit} for n in numeros]


def lookup(banco, por_pagina=2):
    """Lookup falso paginado: devolve {"Count", "Rows"} como o da tela."""
    return lambda pagina: {"Count": len(banco), "Rows": banco[(pagina - 1) * por_pagina:pagina * por_pagina]}


def test_coleta_todas_as_paginas_e_ignora_lixo():
    banco = linhas("0000001/001", "0000009/002", "0000010/001", "0000120/004") + [{"Id": 9, "Value": "Outro"}]
    got = ce.coletar(lookup(banco))
    assert sorted(c["numero"] for c in got) == ["Hon - 0000001/001", "Hon - 0000009/002",
                                                 "Hon - 0000010/001", "Hon - 0000120/004"]
    assert got[0]["contratante_id"] == "7" and got[0]["situacao"] == "Vigente"


def test_lista_que_nao_fecha_o_total_nao_e_enviada():
    banco = linhas("0000001/001", "0000002/001")
    with pytest.raises(RuntimeError, match="incompleta"):
        ce.coletar(lambda pagina: {"Count": 5, "Rows": banco if pagina == 1 else []})


def test_sem_nenhum_contrato_e_erro_e_nao_lista_vazia():
    with pytest.raises(RuntimeError, match="nenhum contrato"):
        ce.coletar(lambda pagina: {"Count": 0, "Rows": []})


def test_so_age_configurado_e_no_intervalo(monkeypatch):
    chamadas = []
    monkeypatch.setattr(ce, "_ultima", 0.0)
    monkeypatch.delenv("PETICAO_URL", raising=False)
    monkeypatch.delenv("PETICAO_API_KEY", raising=False)
    assert ce.exportar_se_vencido(lambda: chamadas.append(1)) is False and not chamadas  # nao configurado
    monkeypatch.setenv("PETICAO_URL", "https://x/peticao")
    monkeypatch.setenv("PETICAO_API_KEY", "k")
    # sessao indisponivel: nao levanta, nao envia, e o intervalo nao e gasto
    assert ce.exportar_se_vencido(lambda: chamadas.append(1)) is False and chamadas == [1]
    assert ce.exportar_se_vencido(lambda: chamadas.append(2)) is False and chamadas == [1, 2]
    # depois de uma tentativa real, dentro do intervalo nem pede a pagina (nao abre navegador a toa)
    ce._ultima = ce.time.time()
    assert ce.exportar_se_vencido(lambda: chamadas.append(3)) is False and chamadas == [1, 2]


def test_falha_no_lookup_nao_derruba_o_ciclo(monkeypatch):
    monkeypatch.setattr(ce, "_ultima", 0.0)
    monkeypatch.setenv("PETICAO_URL", "https://x/peticao")
    monkeypatch.setenv("PETICAO_API_KEY", "k")

    class Resp:
        ok, status, headers = False, 500, {}

    class Page:
        class context:
            class request:
                get = staticmethod(lambda *a, **k: Resp())

    assert ce.exportar_se_vencido(lambda: Page) is False


def test_sem_sessao_nao_gasta_o_intervalo(monkeypatch):
    import contratos_export as ce
    monkeypatch.setenv("PETICAO_URL", "http://x")
    monkeypatch.setenv("PETICAO_API_KEY", "k")
    monkeypatch.setattr(ce, "_ultima", 0.0)
    assert ce.exportar_se_vencido(lambda: None, agora=lambda: 1000.0) is False
    assert ce._ultima == 0.0  # sem pagina logada, a proxima tentativa nao espera 15 min
