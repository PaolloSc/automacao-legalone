"""Inicial de 80 paginas: o agente recebe so o comeco e os pedidos (dados ficticios)."""
import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import peticao  # noqa: E402

canvas = pytest.importorskip("reportlab.pdfgen.canvas")


def pdf(paginas: list[list[str]]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for linhas in paginas:
        y = 800
        for linha in linhas:
            c.drawString(40, y, linha)
            y -= 14
        c.showPage()
    c.save()
    return buf.getvalue()


def inicial_80_paginas() -> bytes:
    capa = ["EXMO. JUIZ DA 5a VARA DO TRABALHO DE BELO HORIZONTE",
            "FULANA DE TAL, CPF 111.444.777-35, residente na Rua Exemplo, 100",
            "em face de EXEMPLO COMERCIO LTDA, CNPJ 11.222.333/0001-81",
            "SUMARIO", "I - DOS FATOS ..... 2", "VII - DOS PEDIDOS ..... 76"]
    meio = [[f"Fundamento da pagina {n}: " + "texto juridico longo " * 6] * 40 for n in range(2, 76)]
    pedidos = [["VII - DOS PEDIDOS", "a) horas extras com adicional de 50%;", "b) adicional de insalubridade;"]]
    resto = [["c) multa do artigo 477 da CLT;"] * 30 for _ in range(77, 80)]
    fecho = [["Da-se a causa o valor de R$ 50.000,00.", "Belo Horizonte, 1 de dezembro de 2026."]]
    return pdf([capa] + meio + pedidos + resto + fecho)


def test_inicial_longa_vai_so_com_comeco_e_pedidos():
    partes, unidade = peticao.paginas_do_arquivo(inicial_80_paginas())
    assert len(partes) == 80
    r = peticao.trechos(partes, unidade)
    t = r["texto"]
    assert r["cortado"] and r["paginas_total"] == 80 and not r["aviso"]
    assert "111.444.777-35" in t and "11.222.333/0001-81" in t       # qualificacao
    assert "VII - DOS PEDIDOS\na) horas extras" in t                  # a secao, nao o sumario
    assert "R$ 50.000,00" in t                                        # valor da causa
    assert "Fundamento da pagina 40" not in t                         # o meio fica de fora
    assert "omitidas (fatos e fundamentos)" in t and "[Páginas 76 a 80]" in t
    assert len(t) <= peticao.LIMITE + 300


def test_peticao_curta_vai_inteira():
    r = peticao.trechos(*peticao.paginas_do_arquivo(pdf([["Reclamacao trabalhista " * 8] * 20] * 3)))
    assert not r["cortado"] and r["texto"].count("Reclamacao") == 3 * 20 * 8


def test_pdf_escaneado_nao_finge_que_leu():
    r = peticao.trechos(*peticao.paginas_do_arquivo(pdf([[]] * 5)))
    assert r["texto"] == "" and "escaneado" in r["aviso"]


def test_sem_secao_de_pedidos_manda_o_fim_e_avisa():
    paginas = [["Pagina %d " % n + "texto " * 70] * 40 for n in range(1, 31)]
    r = peticao.trechos(*peticao.paginas_do_arquivo(pdf(paginas)))
    assert r["cortado"] and "Pagina 30" in r["texto"] and "Não achei a seção de pedidos" in r["aviso"]


def test_word_longo_em_blocos():
    import docx
    d = docx.Document()
    d.add_paragraph("FULANA DE TAL, CPF 111.444.777-35")
    for n in range(400):
        d.add_paragraph(f"Fundamento {n}: " + "texto juridico " * 20)
    d.add_paragraph("DOS PEDIDOS")
    d.add_paragraph("a) horas extras. Valor da causa R$ 10.000,00")
    buf = io.BytesIO()
    d.save(buf)
    partes, unidade = peticao.paginas_do_arquivo(buf.getvalue())
    r = peticao.trechos(partes, unidade)
    assert unidade == "blocos" and r["cortado"]
    assert "111.444.777-35" in r["texto"] and "DOS PEDIDOS\na) horas extras" in r["texto"]
    assert "Fundamento 200:" not in r["texto"]


def test_pagina_devolve_codigo_e_copilot_busca_o_texto(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("PETICAO_API_KEY", "k" * 48)
    cli = TestClient(peticao.app)
    assert "Enviar" in cli.get("/enviar").text
    r = cli.post("/enviar", content=inicial_80_paginas(), headers={"X-Nome-Arquivo": "inicial%20longa.pdf"})
    codigo = r.json()["codigo"]
    assert r.status_code == 200 and len(codigo) == 6 and r.json()["paginas_total"] == 80
    assert cli.get(f"/v1/trechos/{codigo}").status_code == 401
    t = cli.get(f"/v1/trechos/ {codigo.lower()} ", headers={"X-API-Key": "k" * 48}).json()
    assert t["cortado"] and "R$ 50.000,00" in t["texto"]
    nada = cli.get("/v1/trechos/ZZZZZZ", headers={"X-API-Key": "k" * 48})
    assert nada.status_code == 404 and "/enviar" in nada.json()["detail"]
    assert cli.post("/enviar", content=b"oi").status_code == 400
    assert cli.post("/enviar", content=pdf([[]] * 3)).json()["codigo"] is None  # escaneado: so o aviso
    op = cli.get("/connector.json").json()["paths"]["/v1/trechos/{codigo}"]["get"]["operationId"]
    assert op == "LerPeticaoPorCodigo"


def test_processo_integral_do_pje_usa_so_a_inicial():
    """'PJE INTEGRAL' (359 pag., 03/12/2026): a inicial e o 1o documento; o rodape
    de cada pagina traz o codigo do documento ('... as 10:46:10 - 6585c8e')."""
    def rodape(cod):
        return f"Documento assinado eletronicamente por FULANO, em 23/09/2026, as 10:46:10 - {cod}"
    capa = ["PAGINA_CAPA_PROCESSO_PJE", "Processo 0010999-11.2026.5.03.0005"]
    inicial = [["FULANA DE TAL, CPF 111.444.777-35", "texto " * 60, rodape("6585c8e")]]
    inicial += [["Fundamento " + "texto " * 70] * 30 + [rodape("6585c8e")] for _ in range(20)]
    inicial += [["VI - DOS PEDIDOS", "a) horas extras;", "Da-se a causa o valor de R$ 50.000,00.", rodape("6585c8e")]]
    outros = [["Procuracao e documentos " + "texto " * 70] * 30 + [rodape("80cb5ef")] for _ in range(60)]
    partes, unidade = peticao.paginas_do_arquivo(pdf([capa] + inicial + outros))
    r = peticao.trechos(partes, unidade)
    assert "Procuracao e documentos" not in r["texto"]
    assert "VI - DOS PEDIDOS\na) horas extras" in r["texto"] and "R$ 50.000,00" in r["texto"]
    assert "[Páginas 23 a 23]" in r["texto"]  # a inicial acaba na pagina 23 das 83
    assert "processo inteiro do PJe" in r["aviso"] and "1 a 23" in r["aviso"]


def test_pje_inteiro_para_de_ler_quando_acaba_a_inicial(monkeypatch):
    lidas = []
    from pypdf import PageObject
    original = PageObject.extract_text
    monkeypatch.setattr(PageObject, "extract_text", lambda self, *a, **k: lidas.append(1) or original(self, *a, **k))
    rod = "Documento assinado eletronicamente por FULANO, em 23/09/2026, as 10:46:10 - {}"
    paginas = [["DOS PEDIDOS a) horas extras " + "texto " * 40, rod.format("6585c8e")]] * 3
    paginas += [["anexo " + "texto " * 40, rod.format("80cb5ef")]] * 50
    partes, _ = peticao.paginas_do_arquivo(pdf(paginas))
    assert len(partes) == 53 and len(lidas) == 4  # 3 da inicial + a 1a do documento seguinte
    assert peticao.trechos(partes)["paginas_total"] == 53


def test_titulo_dos_pedidos_colado_no_texto():
    """'2. PETICAO INICIAL E DOCS' (66 pag., 03/12/2026): o PDF extrai o titulo colado,
    '18DOS PEDIDOSDiante de todo o exposto', e depois vem o subtitulo 'Dos pedidos relacionados...'."""
    meio = [["Fundamento " + "texto " * 70] * 40 for _ in range(30)]
    pedidos = [["18DOS PEDIDOSDiante de todo o exposto, requer a Autora:",
                "Dos pedidos relacionados a jornada de trabalho", "a) horas extras;",
                "Da-se a causa o valor de R$ 203.000,00."]]
    r = peticao.trechos(*peticao.paginas_do_arquivo(pdf([["FULANA DE TAL, CPF 111.444.777-35"]] + meio + pedidos)))
    assert not r["aviso"] and "18DOS PEDIDOSDiante" in r["texto"] and "R$ 203.000,00" in r["texto"]
    assert peticao._inicio_dos_pedidos("Por todo o exposto, requer") == 0


def test_travas_da_pagina_aberta(monkeypatch):
    from fastapi.testclient import TestClient
    cli = TestClient(peticao.app)
    pequeno = pdf([["Reclamacao trabalhista " * 8] * 20] * 2)
    monkeypatch.setattr(peticao, "_envios", [])
    monkeypatch.setattr(peticao, "_textos", {})
    monkeypatch.setattr(peticao, "MAX_ENVIOS_POR_MIN", 3)
    assert [cli.post("/enviar", content=pequeno).status_code for _ in range(4)] == [200, 200, 200, 429]
    monkeypatch.setattr(peticao, "_envios", [])
    monkeypatch.setattr(peticao, "MAX_GUARDADOS", 3)  # ja ha 3 guardadas
    assert cli.post("/enviar", content=pequeno).status_code == 429
    monkeypatch.setattr(peticao, "_textos", {})
    peticao._ocupado.acquire()  # outra leitura em andamento
    try:
        assert cli.post("/enviar", content=pequeno).status_code == 429
    finally:
        peticao._ocupado.release()
    assert cli.post("/enviar", content=pequeno, headers={"Content-Length": str(10**9)}).status_code in (413, 400)


def test_contratos_robo_envia_e_agente_consulta_por_cliente(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("PETICAO_API_KEY", "k" * 48)
    monkeypatch.setattr(peticao, "CONTRATOS_ARQ", str(tmp_path / "c.json"))
    monkeypatch.setattr(peticao, "_contratos", {"em": 0.0, "lista": []})
    cli, h = TestClient(peticao.app), {"X-API-Key": "k" * 48}
    assert cli.get("/v1/contratos?cliente=Zirtam").status_code == 401
    assert "ainda não foi enviada" in cli.get("/v1/contratos?cliente=Zirtam", headers=h).json()["aviso"]
    lista = [
        {"numero": "Hon - 0000030/001", "contratante_id": "7", "contratante": "Zirtam Industrial Ltda.",
         "descricao": "Contencioso", "situacao": "Vigente"},
        {"numero": "Hon - 0000030/002", "contratante_id": "7", "contratante": "Zirtam Industrial Ltda.",
         "descricao": "Esporádico", "situacao": "Vigente"},
        {"numero": "Hon - 0000030/003", "contratante_id": "7", "contratante": "Zirtam Industrial Ltda.",
         "descricao": "Antigo", "situacao": "Encerrado"},
        {"numero": "Hon - 0000031/001", "contratante_id": "8", "contratante": "Construtora Você Ltda.",
         "descricao": "x", "situacao": "Vigente"}]
    assert cli.post("/v1/contratos", json={"contratos": lista}).status_code == 401
    assert cli.post("/v1/contratos", json={"contratos": lista}, headers=h).json() == {"recebidos": 4}
    r = cli.get("/v1/contratos", params={"cliente": "zirtam industrial"}, headers=h).json()
    assert [c["numero"] for c in r["contratos"]] == ["Hon - 0000030/001", "Hon - 0000030/002"]  # so vigentes
    assert not r["aviso"] and r["contratantes"] == ["Zirtam Industrial Ltda."]
    assert cli.get("/v1/contratos", params={"cliente": "voce"}, headers=h).json()["contratos"][0]["numero"] == "Hon - 0000031/001"
    # pontuacao do nome na petição nao pode impedir o achado ("Ltda" x "Ltda.")
    r = cli.get("/v1/contratos", params={"cliente": "ZIRTAM Industrial LTDA"}, headers=h).json()
    assert len(r["contratos"]) == 2
    assert len(cli.get("/v1/contratos", params={"cliente": "Zirtam", "todos": "true"}, headers=h).json()["contratos"]) == 3
    assert cli.get("/v1/contratos", params={"cliente": "inexistente"}, headers=h).json()["contratos"] == []
    # lista vazia ou lixo nao apaga a lista boa
    assert cli.post("/v1/contratos", json={"contratos": []}, headers=h).status_code == 400
    assert cli.post("/v1/contratos", content=b"nao e json", headers=h).status_code == 400
    assert len(peticao._contratos["lista"]) == 4
    # robo parado ha mais de 30 min: o agente e avisado
    peticao._contratos["em"] -= 3600
    assert "desatualizada" in cli.get("/v1/contratos?cliente=Zirtam", headers=h).json()["aviso"]
    # sobrevive a reinicio: le do arquivo
    monkeypatch.setattr(peticao, "_contratos", {"em": 0.0, "lista": []})
    peticao._carregar_contratos()
    assert len(peticao._contratos["lista"]) == 4
    op = cli.get("/connector.json").json()["paths"]["/v1/contratos"]["get"]["operationId"]
    assert op == "ListarContratosDoCliente"
