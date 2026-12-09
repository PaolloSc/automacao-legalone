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
