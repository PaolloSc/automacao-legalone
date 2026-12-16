"""Peticao em arquivo (SharePoint) -> campos do cadastro, no robo (sem limite de 30k e sem Copilot Credits).

preparar(dados) recebe o pedido da fila com "arquivo" {drive_id,item_id,nome}, baixa via Graph, tira o
texto (docx/pdf com texto), pede ao claude_brain os campos (mesmas regras do agente, prompts/extracao_peticao.md)
e devolve os dados prontos. O que o advogado informou (tipo_cadastro, contrato_honorarios, advogado, ...) prevalece.
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path

import requests

logger = logging.getLogger(__name__)
PROMPT = Path(__file__).with_name("prompts") / "extracao_peticao.md"
MAX_CHARS = 600_000      # ~150k tokens; peticao maior que isso e cortada (aviso no log)
MIN_CHARS = 200          # abaixo disso o PDF e imagem (escaneado): fica para depois (OCR)
GRAPH = "https://graph.microsoft.com/v1.0"
INFORMADOS = ("tipo_cadastro", "contrato_honorarios", "advogado", "incluir_relatorio", "revisao")


class ErroArquivo(Exception):
    """Erro que repetir nao resolve (arquivo ruim): baixa definitiva e aviso ao advogado."""


def baixar_do_sharepoint(arquivo: dict, token: str) -> bytes:
    url = f"{GRAPH}/drives/{arquivo['drive_id']}/items/{arquivo['item_id']}/content"
    r = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=60)
    if r.status_code in (401, 403, 404):
        raise ErroArquivo(f"nao consegui ler o arquivo no SharePoint (HTTP {r.status_code})")
    r.raise_for_status()
    return r.content


# Docling roda LOCAL (o texto nao sai da maquina) e e' pesado (torch): fica num python ISOLADO, nunca no venv principal;
# DOCLING_PYTHON aponta para ele. Sem a variavel, tudo segue so' com pypdf. Argumento 2 do script: 1 = com OCR, 0 = sem.
_DOCLING = ("import sys; from docling.document_converter import DocumentConverter, PdfFormatOption; "
            "from docling.datamodel.base_models import InputFormat; "
            "from docling.datamodel.pipeline_options import PdfPipelineOptions; "
            "o = PdfPipelineOptions(); o.do_ocr = sys.argv[2] == '1'; "
            "c = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=o)}); "
            "print(c.convert(sys.argv[1]).document.export_to_markdown())")


def _docling(conteudo: bytes, ocr: bool, timeout: int) -> str:
    py = os.getenv("DOCLING_PYTHON")
    if not py:
        return ""
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "peca.pdf"
        f.write_bytes(conteudo)
        try:
            r = subprocess.run([py, "-c", _DOCLING, str(f), "1" if ocr else "0"], capture_output=True, text=True,
                               encoding="utf-8", timeout=timeout, env={**os.environ, "PYTHONUTF8": "1"})
        except (subprocess.TimeoutExpired, OSError):
            logger.warning("[ARQUIVO] docling falhou (timeout/execucao)")
            return ""
    return r.stdout if r.returncode == 0 else ""


def texto_do_arquivo(conteudo: bytes, nome: str) -> str:
    ext = (nome or "").lower().rsplit(".", 1)[-1]
    if ext == "docx":
        from docx import Document
        d = Document(io.BytesIO(conteudo))
        partes = [p.text for p in d.paragraphs]
        for t in d.tables:
            partes += [c.text for row in t.rows for c in row.cells]
        texto = "\n".join(partes)
    elif ext == "pdf":
        from pypdf import PdfReader
        texto = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(conteudo)).pages)
        if len(texto.strip()) < MIN_CHARS:  # escaneado: OCR local (~100 s na 1a vez, entao 280 s de limite)
            texto = _docling(conteudo, ocr=True, timeout=280) or texto
        else:  # com texto: o Docling tira cabecalho/rodape repetido (timbre, carimbo) e separa palavras coladas, ~2 s/pagina
            limpo = _docling(conteudo, ocr=False, timeout=60)
            if len(limpo.strip()) >= max(MIN_CHARS, len(texto.strip()) // 2):  # bem menor que o pypdf = algo se perdeu
                texto = limpo
    else:
        raise ErroArquivo(f"formato .{ext} nao suportado (mande PDF ou DOCX)")
    if len(texto.strip()) < MIN_CHARS:
        raise ErroArquivo("o arquivo nao tem texto legivel (PDF escaneado?). Mande um arquivo com texto")
    return texto


def _modelo_sem_thinking(brain) -> dict:
    """DeepSeek: o modelo padrao (v4-pro) roda em 'thinking mode' e gasta os 4096 tokens de
    saida so' pensando, sem escrever o JSON ('a extracao nao devolveu JSON valido', ao vivo
    em 15/12/2026). deepseek-chat nao pensa. So' vale com chave DeepSeek: com Anthropic o
    nome nao existe la'."""
    if getattr(brain, "_deepseek_key", ""):
        return {"model": os.getenv("DEEPSEEK_MODEL_STRUCTURED", "deepseek-chat")}
    return {}


def extrair_campos(texto: str, informados: dict, brain) -> dict:
    if len(texto) > MAX_CHARS:
        logger.warning("[ARQUIVO] texto com %d caracteres; cortado em %d", len(texto), MAX_CHARS)
        texto = texto[:MAX_CHARS]
    dica = {k: v for k, v in informados.items() if k in INFORMADOS + ("escritorio_representa",) and v}
    polo = dica.get("escritorio_representa")
    regra = (f"REGRA DE POLO (vale no lugar da regra de polo do sistema): o escritorio representa o {polo}. "
             f"cliente = essa parte; contrario = a parte oposta; posicao = {polo}.\n\n") if polo else ""
    if polo and not dica.get("advogado"):  # so' a pagina de conferencia (o robo da fila nao manda escritorio_representa)
        regra += ("ADVOGADO nao informado: esta peca e' do NOSSO escritorio, entao `advogado` = o advogado do escritorio "
                  "que ASSINA a peca (no final); se varios assinarem, o primeiro. Nunca o da parte contraria. "
                  "A regra 'nunca o advogado que assina' e a tabela de areas do sistema nao vale aqui: "
                  "nao escolha nome por area; so' um nome que aparece na peca.\n\n")
    prompt = f"INFORMADO PELO ADVOGADO: {json.dumps(dica, ensure_ascii=False)}\n\n{regra}TEXTO DA PECA:\n{texto}"
    bruto = brain.ask(prompt, system=PROMPT.read_text(encoding="utf-8"), **_modelo_sem_thinking(brain))
    i, j = bruto.find("{"), bruto.rfind("}")
    try:
        campos = json.loads(bruto[i:j + 1])
    except ValueError:
        raise ErroArquivo("a extracao nao devolveu JSON valido")
    if not isinstance(campos, dict):
        raise ErroArquivo("a extracao nao devolveu um objeto")
    return campos


def preparar(dados: dict, brain, token: str, baixar=baixar_do_sharepoint) -> dict:
    arq = dados["arquivo"]
    conteudo = baixar(arq, token)
    texto = texto_do_arquivo(conteudo, arq.get("nome", ""))
    campos = extrair_campos(texto, dados, brain)
    campos.update({k: v for k, v in dados.items() if k in INFORMADOS and v})  # o advogado manda
    if len(re.sub(r"\D", "", str(campos.get("cnj") or ""))) != 20:
        raise ErroArquivo("nao achei o numero CNJ na peticao; informe o CNJ ou mande outro arquivo")
    campos["arquivo"] = arq
    return campos
