"""Peticao em arquivo: so dados ficticios; Claude e Graph simulados."""
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from docx import Document

import peticao_arquivo as pa

ARQ = {"drive_id": "d", "item_id": "i", "nome": "2023.02.06 Peticao inicial.docx"}


def _docx(paragrafos):
    d = Document()
    for p in paragrafos:
        d.add_paragraph(p)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


class Brain:
    def __init__(self, resp):
        self.resp, self.visto = resp, None

    def ask(self, prompt, system=None):
        self.visto = (prompt, system)
        return self.resp


def test_docx_longo_acima_de_30k_e_lido_inteiro_e_informado_prevalece():
    longo = ["Processo 0000000-00.2026.5.03.0000. Contestacao de Empresa Ficticia Ltda."] + ["preenchimento ficticio " * 5] * 400
    assert sum(map(len, longo)) > 30_000
    brain = Brain('```json\n{"cnj": "0000000-00.2026.5.03.0000", "cliente": "Empresa Ficticia Ltda", "tipo_cadastro": "RECURSO", "contingencia": "Passiva"}\n```')
    dados = {"arquivo": ARQ, "tipo_cadastro": "CADASTRO INICIAL", "contrato_honorarios": "Hon - 0000080/001"}
    out = pa.preparar(dados, brain, "tok", baixar=lambda a, t: _docx(longo))
    assert out["cnj"] == "0000000-00.2026.5.03.0000" and out["cliente"] == "Empresa Ficticia Ltda"
    assert out["tipo_cadastro"] == "CADASTRO INICIAL" and out["contrato_honorarios"] == "Hon - 0000080/001"  # advogado manda
    assert out["arquivo"] == ARQ
    assert "preenchimento ficticio" in brain.visto[0] and "Contestacao" in brain.visto[0]
    assert "regra de polo" in brain.visto[1].lower() or "polo" in brain.visto[1].lower()


def test_erros_que_repetir_nao_resolve():
    with pytest.raises(pa.ErroArquivo, match="nao suportado"):
        pa.texto_do_arquivo(b"x", "peca.xyz")
    with pytest.raises(pa.ErroArquivo, match="sem texto|nao tem texto"):
        pa.texto_do_arquivo(_docx(["curto"]), "a.docx")
    with pytest.raises(pa.ErroArquivo, match="JSON"):
        pa.extrair_campos("t" * 300, {}, Brain("nao sei"))


def test_baixar_do_sharepoint_traduz_acesso_negado(monkeypatch):
    class R:
        status_code = 403
    monkeypatch.setattr(pa.requests, "get", lambda *a, **k: R())
    with pytest.raises(pa.ErroArquivo, match="HTTP 403"):
        pa.baixar_do_sharepoint(ARQ, "tok")


def test_fila_desligada_baixa_definitivo_e_ligada_traz_campos(monkeypatch):
    import extrator_fila_cliente as fc

    class Resp:
        def __init__(self, st, c=None):
            self.status_code, self._c, self.text = st, c, ""

        def json(self):
            return self._c

    dados = {"arquivo": ARQ, "tipo_cadastro": "CADASTRO INICIAL"}
    fila = iter([Resp(200, {"id": 7, "dados": dados}), Resp(204)])
    baixas = []

    def post(url, **k):
        if url.endswith("proximo"):
            return next(fila)
        baixas.append((url, k["json"]))
        return Resp(200)
    monkeypatch.setattr(fc.requests, "post", post)
    monkeypatch.delenv("EXTRATOR_ARQUIVO_ATIVO", raising=False)
    assert fc.FilaCliente("http://vm", "k").puxar() == []
    assert baixas[0][1]["ok"] is False and baixas[0][1]["definitivo"] is True and "desligada" in baixas[0][1]["erro"]
    monkeypatch.setenv("EXTRATOR_ARQUIVO_ATIVO", "1")
    monkeypatch.setattr(fc.FilaCliente, "_ler_arquivo", staticmethod(lambda d: ({**d, "cnj": "0000000-00.2026.5.03.0000"}, None, False)))
    fila2 = iter([Resp(200, {"id": 8, "dados": dados}), Resp(204)])
    fila = fila2
    itens = fc.FilaCliente("http://vm", "k").puxar()
    assert itens[0]["dados_diretos"]["cnj"] == "0000000-00.2026.5.03.0000"
    fc.FilaCliente("http://vm", "k").baixar({**itens[0], "_ok": {"id": 5}})
    assert baixas[-1][1]["cnj"] == "0000000-00.2026.5.03.0000"


def test_cnj_nao_localizado_e_erro_definitivo_e_falha_de_rede_e_transitoria(monkeypatch):
    with pytest.raises(pa.ErroArquivo, match="CNJ"):
        pa.preparar({"arquivo": ARQ}, Brain('{"cnj": "NAO LOCALIZADO"}'), "t", baixar=lambda a, t: _docx(["x " * 200]))
    import extrator_fila_cliente as fc
    monkeypatch.setenv("EXTRATOR_ARQUIVO_ATIVO", "1")
    monkeypatch.delenv("AZURE_TENANT_ID", raising=False)  # KeyError = falha de ambiente, nao do arquivo
    _, erro, definitivo = fc.FilaCliente._ler_arquivo({"arquivo": ARQ})
    assert erro and definitivo is False


class BrainDeepSeek(Brain):
    """Cerebro com chave DeepSeek: aceita escolher o modelo."""
    _deepseek_key = "fake"

    def ask(self, prompt, system=None, model=None):
        self.modelo = model
        return super().ask(prompt, system=system)


def test_deepseek_usa_modelo_sem_thinking(monkeypatch):
    # deepseek-v4-pro (padrao) gasta os 4096 tokens de saida so' pensando e nao
    # escreve o JSON: 'a extracao nao devolveu JSON valido' (15/12/2026, ao vivo)
    monkeypatch.delenv("DEEPSEEK_MODEL_STRUCTURED", raising=False)
    b = BrainDeepSeek('{"cnj": "0000000-00.2026.5.03.0000"}')
    pa.extrair_campos("t" * 300, {}, b)
    assert b.modelo == "deepseek-chat"


def test_modelo_sem_thinking_configuravel_por_env(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_MODEL_STRUCTURED", "outro-modelo")
    b = BrainDeepSeek('{"a": 1}')
    pa.extrair_campos("t" * 300, {}, b)
    assert b.modelo == "outro-modelo"


def test_sem_chave_deepseek_nao_forca_modelo():
    # cerebro Anthropic: mandar 'deepseek-chat' para la' quebraria — nao passa model
    b = Brain('{"a": 1}')       # ask() sem o argumento model: TypeError se passasse
    assert pa.extrair_campos("t" * 300, {}, b) == {"a": 1}


def test_pdf_sem_texto_e_lido_pelo_pypdf_e_recusado():
    # pypdf precisa estar instalado (faltava no requirements.txt): sem ele isto da' ModuleNotFoundError
    from pypdf import PdfWriter
    w, buf = PdfWriter(), io.BytesIO()
    w.add_blank_page(width=200, height=200)
    w.write(buf)
    with pytest.raises(pa.ErroArquivo, match="nao tem texto"):
        pa.texto_do_arquivo(buf.getvalue(), "escaneado.pdf")


# ---- Docling (OCR local, ambiente isolado) como alternativa quando o PDF nao tem texto
def _pdf_sem_texto():
    from pypdf import PdfWriter
    w = PdfWriter(); w.add_blank_page(width=200, height=200)
    import io
    b = io.BytesIO(); w.write(b); return b.getvalue()


def test_pdf_sem_texto_sem_docling_configurado_continua_recusado(monkeypatch):
    monkeypatch.delenv("DOCLING_PYTHON", raising=False)
    with pytest.raises(pa.ErroArquivo, match="nao tem texto legivel"):
        pa.texto_do_arquivo(_pdf_sem_texto(), "a.pdf")


def test_pdf_sem_texto_usa_docling_quando_configurado(monkeypatch):
    import subprocess
    visto = {}

    def fake_run(cmd, **kw):
        visto["cmd"], visto["kw"] = cmd, kw
        class R: returncode = 0; stdout = "## PETICAO\n" + "texto lido por ocr " * 20
        return R()

    monkeypatch.setenv("DOCLING_PYTHON", "python-do-docling")
    monkeypatch.setattr(subprocess, "run", fake_run)
    texto = pa.texto_do_arquivo(_pdf_sem_texto(), "a.pdf")
    assert "texto lido por ocr" in texto and visto["cmd"][0] == "python-do-docling" and visto["cmd"][-1] == "1"
    assert visto["kw"]["timeout"] <= 300 and visto["kw"]["env"]["PYTHONUTF8"] == "1"


@pytest.mark.parametrize("falha", ["timeout", "erro", "vazio"])
def test_docling_que_falha_cai_na_mensagem_de_pdf_sem_texto(monkeypatch, falha):
    import subprocess

    def fake_run(cmd, **kw):
        if falha == "timeout":
            raise subprocess.TimeoutExpired(cmd, 1)
        class R: returncode = 1 if falha == "erro" else 0; stdout = "" if falha == "vazio" else "x"
        return R()

    monkeypatch.setenv("DOCLING_PYTHON", "python-do-docling")
    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(pa.ErroArquivo, match="nao tem texto legivel"):
        pa.texto_do_arquivo(_pdf_sem_texto(), "a.pdf")


def _pdf_com_texto_pypdf(monkeypatch, texto="texto do pypdf " * 40):
    from unittest import mock
    p = mock.patch("pypdf.PdfReader"); R = p.start()
    R.return_value.pages = [mock.Mock(extract_text=lambda: texto)]
    return p


def test_pdf_com_texto_usa_docling_sem_ocr_quando_configurado(monkeypatch):
    import subprocess
    visto = {}

    def fake_run(cmd, **kw):
        visto["cmd"], visto["kw"] = cmd, kw
        class R: returncode = 0; stdout = "## Peticao\n\n" + "texto limpo do docling " * 25
        return R()

    monkeypatch.setenv("DOCLING_PYTHON", "python-do-docling")
    monkeypatch.setattr(subprocess, "run", fake_run)
    p = _pdf_com_texto_pypdf(monkeypatch)
    try:
        texto = pa.texto_do_arquivo(b"%PDF", "a.pdf")
    finally:
        p.stop()
    assert "texto limpo do docling" in texto and visto["cmd"][-1] == "0"   # 0 = sem OCR
    assert visto["kw"]["timeout"] <= 60                                    # PDF com texto: pouco tempo, senao volta ao pypdf


@pytest.mark.parametrize("falha", ["timeout", "erro", "vazio", "muito_curto"])
def test_docling_que_falha_ou_encurta_demais_volta_ao_texto_do_pypdf(monkeypatch, falha):
    import subprocess

    def fake_run(cmd, **kw):
        if falha == "timeout":
            raise subprocess.TimeoutExpired(cmd, 1)
        class R:
            returncode = 1 if falha == "erro" else 0
            stdout = {"erro": "x", "vazio": "", "muito_curto": "so isto " * 5}.get(falha, "")
        return R()

    monkeypatch.setenv("DOCLING_PYTHON", "python-do-docling")
    monkeypatch.setattr(subprocess, "run", fake_run)
    p = _pdf_com_texto_pypdf(monkeypatch)
    try:
        assert "texto do pypdf" in pa.texto_do_arquivo(b"%PDF", "a.pdf")
    finally:
        p.stop()


def test_pdf_com_texto_sem_docling_configurado_nao_chama_nada(monkeypatch):
    import subprocess
    monkeypatch.delenv("DOCLING_PYTHON", raising=False)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("nao deveria chamar")))
    p = _pdf_com_texto_pypdf(monkeypatch)
    try:
        assert "texto do pypdf" in pa.texto_do_arquivo(b"%PDF", "a.pdf")
    finally:
        p.stop()


def test_docx_nunca_passa_pelo_docling(monkeypatch):
    import subprocess
    monkeypatch.setenv("DOCLING_PYTHON", "python-do-docling")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("nao deveria chamar")))
    assert "preenchimento" in pa.texto_do_arquivo(_docx(["preenchimento ficticio " * 5] * 60), "a.docx")
