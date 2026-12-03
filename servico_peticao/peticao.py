"""Trechos da petição para o agente "Extrator de Dados de Petições" (Copilot Studio).

O Copilot Studio não lê PDF com mais de 40 páginas nem Word com mais de 30 mil
caracteres (descarta o arquivo inteiro e o agente pode "extrair" sem ter lido).
Uma inicial de 80 páginas cai nisso. O cadastro só precisa do começo (vara, CNJ,
qualificação das partes) e do fim (pedidos, valor da causa): este serviço devolve
só essas partes, em texto, e diz o que foi omitido.

Roda na VM atrás do Caddy (/peticao). O arquivo não é guardado.
  POST /v1/trechos   {nome_arquivo, arquivo_base64} -> {texto, paginas_total, cortado, aviso}
  GET  /health, /connector.json (Swagger 2.0 para o conector do Power Apps)
"""
from __future__ import annotations

import base64
import binascii
import hmac
import io
import os
import re
import zipfile
from urllib.parse import urlparse

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

LIMITE = 40_000      # texto devolvido ao agente (~10 mil tokens)
INICIO = 10_000      # cabecalho + qualificacao das partes
FINAL = 4_000        # fecho: valor da causa, local, data
BLOCO_DOCX = 3_000   # Word nao tem pagina: blocos deste tamanho
MAX_ARQUIVO = 20 * 1024 * 1024

# Titulo de secao no comeco da linha: "DOS PEDIDOS", "VII – DOS PEDIDOS", "7. DO PEDIDO".
_TITULO = r"^[ \t]*(?:[IVXLC]+|\d+(?:\.\d+)*)?[ \t]*[-–—.)]?[ \t]*D[OA]S?[ \t]+{}"
_PEDIDOS = re.compile(_TITULO.format(r"PEDIDOS?\b"), re.I | re.M)
_REQUERIMENTOS = re.compile(_TITULO.format(r"REQUERIMENTOS?\b"), re.I | re.M)
_FECHO = re.compile(r"\b(?:ante o exposto|diante do exposto|isto posto|posto isso|pelo exposto|"
                    r"em face do exposto|face ao exposto)\b", re.I)


def paginas_do_arquivo(conteudo: bytes) -> tuple[list[str], str]:
    """Texto por pagina (PDF) ou por bloco (Word). Devolve (partes, unidade)."""
    if conteudo[:5] == b"%PDF-":
        from pypdf import PdfReader
        leitor = PdfReader(io.BytesIO(conteudo))
        textos, primeiro = [], None
        for pag in leitor.pages:
            textos.append(pag.extract_text() or "")
            m = _DOC_PJE.search(textos[-1])
            if m and primeiro and m.group(1) != primeiro:
                # Processo inteiro do PJe: o resto nao e a inicial (359 pag. levavam 42 s na VM)
                return textos + [""] * (len(leitor.pages) - len(textos)), "páginas"
            primeiro = primeiro or (m and m.group(1))
        return textos, "páginas"
    if conteudo[:2] == b"PK":
        try:
            import docx
            d = docx.Document(io.BytesIO(conteudo))
        except (zipfile.BadZipFile, KeyError, ValueError) as e:
            raise ValueError("arquivo Word inválido") from e
        linhas = [p.text for p in d.paragraphs]
        for t in d.tables:
            linhas += [" | ".join(c.text for c in r.cells) for r in t.rows]
        texto = "\n".join(linhas)
        return [texto[i:i + BLOCO_DOCX] for i in range(0, len(texto), BLOCO_DOCX)] or [""], "blocos"
    raise ValueError("formato não suportado: envie PDF ou DOCX")


def _inicio_dos_pedidos(texto: str) -> int | None:
    """Ultimo titulo de pedidos (o sumario do comeco tambem tem um); sem ele,
    requerimentos; sem eles, o ultimo 'ante o exposto'."""
    for regex in (_PEDIDOS, _REQUERIMENTOS, _FECHO):
        achados = list(regex.finditer(texto))
        if achados:
            return achados[-1].start()
    return None


# Rodape do PJe em cada pagina: "... em 23/09/2026, às 10:46:10 - 6585c8e" (codigo do documento).
_DOC_PJE = re.compile(r"Documento assinado eletronicamente por .+?[àa]s \d{2}:\d{2}:\d{2} - ([0-9a-f]{7})\b")


def so_a_inicial(partes: list[str]) -> tuple[list[str], int | None]:
    """Processo inteiro baixado do PJe: a inicial e o 1o documento assinado.
    Corta logo depois da ultima pagina dele (a capa antes fica)."""
    cods = [(m.group(1) if (m := _DOC_PJE.search(p)) else None) for p in partes]
    if len({c for c in cods if c}) < 2:
        return partes, None
    j = next(i for i, c in enumerate(cods) if c)
    while j + 1 < len(cods) and cods[j + 1] == cods[j]:
        j += 1
    return partes[:j + 1], j + 1


def trechos(partes: list[str], unidade: str = "páginas") -> dict:
    inicial, ate = so_a_inicial(partes)
    r = _cortar(inicial, unidade)
    if ate:
        r["aviso"] = (f"O arquivo é o processo inteiro do PJe ({len(partes)} páginas): usei só a petição "
                      f"inicial (páginas 1 a {ate}). " + r["aviso"]).strip()
        r["paginas_total"] = len(partes)
    return r


def _cortar(partes: list[str], unidade: str) -> dict:
    total = len(partes)
    texto = "\n".join(partes)
    if sum(len(p.strip()) for p in partes) < 100 * total:
        return {"texto": "", "paginas_total": total, "cortado": False,
                "aviso": "O arquivo não tem texto (PDF escaneado ou imagem): não dá para ler. "
                         "Peça ao advogado o PDF digital (exportado do Word ou baixado do PJe) ou o texto."}
    if len(texto) <= LIMITE:
        return {"texto": texto, "paginas_total": total, "cortado": False, "aviso": ""}

    comeco = [0]
    for p in partes[:-1]:
        comeco.append(comeco[-1] + len(p) + 1)

    def pagina(pos: int) -> int:
        return max(i for i, c in enumerate(comeco) if c <= pos) + 1

    pedidos = _inicio_dos_pedidos(texto)
    ini = texto[:INICIO]
    orcamento = LIMITE - INICIO
    inicio_fim = pedidos if pedidos is not None and pedidos >= INICIO else max(INICIO, len(texto) - orcamento)
    fim = texto[inicio_fim:]
    aviso = "" if pedidos is not None else ("Não achei a seção de pedidos: mandei o fim da petição. "
                                            "Confira com o advogado se os pedidos estão completos.")
    if len(fim) > orcamento:  # pedidos longos: o comeco deles + o fecho (valor da causa)
        fim = fim[:orcamento - FINAL] + "\n\n[... parte dos pedidos cortada por tamanho ...]\n\n" + fim[-FINAL:]
        aviso = (aviso + " " if aviso else "") + ("A lista de pedidos é longa e foi cortada no meio: "
                                                   "confira com o advogado se faltou algum pedido.")
    p_ini, p_fim = pagina(INICIO - 1), pagina(inicio_fim)
    omitidas = (f"\n\n[... {unidade} {p_ini + 1} a {p_fim - 1} omitidas (fatos e fundamentos) ...]\n\n"
                if p_fim - 1 > p_ini else "\n\n[...]\n\n")
    saida = f"[{unidade.capitalize()} 1 a {p_ini} de {total}]\n{ini}{omitidas}[{unidade.capitalize()} {p_fim} a {total}]\n{fim}"
    return {"texto": saida, "paginas_total": total, "cortado": True, "aviso": aviso}


# ----------------------------------------------------------------- API
app = FastAPI(title="Trechos da petição", docs_url=None, redoc_url=None, openapi_url=None)
BASE = os.environ.get("PETICAO_BASE_URL", "").rstrip("/")


def exigir_chave(k):
    chave = os.environ.get("PETICAO_API_KEY", "")
    k = (k or "").strip()  # chave colada com espaco no Power Apps
    if not chave or not hmac.compare_digest(k, chave):
        raise HTTPException(401, "chave de API ausente ou inválida")


class Pedido(BaseModel):
    arquivo_base64: str
    nome_arquivo: str = ""


@app.post("/v1/trechos")
def extrair(p: Pedido, x_api_key: str | None = Header(None)):
    exigir_chave(x_api_key)
    try:
        conteudo = base64.b64decode(p.arquivo_base64, validate=False)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "arquivo_base64 inválido")
    if not conteudo:
        raise HTTPException(400, "arquivo vazio: o anexo não chegou")
    if len(conteudo) > MAX_ARQUIVO:
        raise HTTPException(413, "arquivo maior que 20 MB")
    try:
        partes, unidade = paginas_do_arquivo(conteudo)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # PDF corrompido/protegido: diz o que houve em vez de 500 mudo
        raise HTTPException(400, f"não consegui ler o arquivo: {type(e).__name__}")
    r = trechos(partes, unidade)
    print(f"trechos: {p.nome_arquivo!r} {len(conteudo)} bytes, {r['paginas_total']} {unidade}, "
          f"cortado={r['cortado']}, {len(r['texto'])} chars", flush=True)  # sem conteudo no log
    return {**r, "nome_arquivo": p.nome_arquivo}


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/connector.json")
def conector():
    return swagger(BASE)


def swagger(base_url: str) -> dict:
    u = urlparse(base_url or "https://exemplo/peticao")
    saida = {"type": "object", "properties": {
        "texto": {"type": "string"}, "paginas_total": {"type": "integer"}, "cortado": {"type": "boolean"},
        "aviso": {"type": "string"}, "nome_arquivo": {"type": "string"}}}
    return {
        "swagger": "2.0",
        "info": {"title": "Trechos da Peticao CF", "version": "1.0",
                 "description": "Le a petição anexada e devolve só o que o cadastro usa (começo e pedidos)."},
        "host": u.netloc, "basePath": u.path or "/", "schemes": ["https"],
        "consumes": ["application/json"], "produces": ["application/json"],
        "securityDefinitions": {"api_key": {"type": "apiKey", "in": "header", "name": "X-API-Key"}},
        "security": [{"api_key": []}],
        "paths": {"/v1/trechos": {"post": {
            "operationId": "LerTrechosPeticao", "summary": "Ler petição anexada",
            "description": "SEMPRE que o advogado anexar a petição (PDF ou Word), chame esta ferramenta ANTES de "
                           "extrair e extraia SÓ do texto devolvido. Petições longas voltam com o começo "
                           "(vara, CNJ, qualificação das partes) e a seção de pedidos até o fim (valor da causa); "
                           "o meio vem marcado como omitido. Se 'aviso' vier preenchido, mostre ao advogado. "
                           "Se 'texto' vier vazio, não extraia nada: diga o aviso.",
            "parameters": [{"in": "body", "name": "body", "required": True, "schema": {
                "type": "object", "required": ["arquivo_base64"], "properties": {
                    "arquivo_base64": {"type": "string", "format": "byte",
                                       "description": "Conteúdo do arquivo anexado no chat"},
                    "nome_arquivo": {"type": "string", "description": "Nome do arquivo"}}}}],
            "responses": {"200": {"description": "Trechos", "schema": saida}}}}}}
