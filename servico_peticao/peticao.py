"""Trechos da petição para o agente "Extrator de Dados de Petições" (Copilot Studio).

O Copilot Studio não lê PDF com mais de 40 páginas nem Word com mais de 30 mil
caracteres (descarta o arquivo inteiro e o agente pode "extrair" sem ter lido).
Uma inicial de 80 páginas cai nisso. O cadastro só precisa do começo (vara, CNJ,
qualificação das partes) e do fim (pedidos, valor da causa): este serviço devolve
só essas partes, em texto, e diz o que foi omitido.

Roda na VM atrás do Caddy (/peticao). O arquivo não é guardado; o texto fica 2 h na memória.
  GET/POST /enviar          página do advogado (sem senha, com travas de uso) -> código de 6 caracteres
  GET /v1/trechos/{codigo}  ferramenta do Copilot (X-API-Key) -> {texto, paginas_total, cortado, aviso}
  GET /health, /connector.json (Swagger 2.0 para o conector do Power Apps)
"""
from __future__ import annotations

import hmac
import io
import json
import os
import re
import secrets
import threading
import time
import unicodedata
import zipfile
from urllib.parse import unquote, urlparse

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse

LIMITE = 40_000      # texto devolvido ao agente (~10 mil tokens)
INICIO = 10_000      # cabecalho + qualificacao das partes
FINAL = 4_000        # fecho: valor da causa, local, data
BLOCO_DOCX = 3_000   # Word nao tem pagina: blocos deste tamanho
MAX_ARQUIVO = 60 * 1024 * 1024  # inicial de 80 paginas do PJe com imagens

# Titulo de secao no comeco da linha: "DOS PEDIDOS", "VII – DOS PEDIDOS", "7. DO PEDIDO".
_TITULO = r"^[ \t]*(?:[IVXLC]+|\d+(?:\.\d+)*)?[ \t]*[-–—.)]?[ \t]*D[OA]S?[ \t]+{}"
# Em maiusculas o titulo pode vir colado no texto ("18DOS PEDIDOSDiante de todo o exposto");
# so em minusculas ("Dos pedidos relacionados a...") seria subtitulo dentro dos pedidos.
_PEDIDOS = re.compile(_TITULO.format("PEDIDOS?"), re.M)
_PEDIDOS_I = re.compile(_TITULO.format(r"PEDIDOS?\b"), re.I | re.M)
_REQUERIMENTOS = re.compile(_TITULO.format(r"REQUERIMENTOS?\b"), re.I | re.M)
_FECHO = re.compile(r"\b(?:ante|diante|por|pelo|em face|face)\b[^.\n]{0,15}\bexposto\b|"
                    r"\bisto posto\b|\bposto isso\b", re.I)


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
    for regex in (_PEDIDOS, _PEDIDOS_I, _REQUERIMENTOS, _FECHO):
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
# Inicial de 80 paginas do PJe passa de 15 MB: o Copilot nao aceita o anexo e o
# conector so leva ~3,7 MB. Entao o advogado envia o arquivo nesta pagina (aberta, com
# travas contra abuso), recebe um codigo e digita no Copilot; a ferramenta busca o texto pelo codigo.
app = FastAPI(title="Trechos da petição", docs_url=None, redoc_url=None, openapi_url=None)
BASE = os.environ.get("PETICAO_BASE_URL", "").rstrip("/")
GUARDA = 2 * 3600  # o texto fica so na memoria, 2 horas
_LETRAS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sem 0/O, 1/I
_textos: dict[str, tuple[float, dict]] = {}
MAX_GUARDADOS = 20      # petições na memoria ao mesmo tempo
MAX_ENVIOS_POR_MIN = 5  # no total, nao por pessoa (escritorio pequeno)
_envios: list[float] = []
_ocupado = threading.Lock()


def exigir_chave(k):
    chave = os.environ.get("PETICAO_API_KEY", "")
    k = (k or "").strip()  # chave colada com espaco no Power Apps
    if not chave or not hmac.compare_digest(k, chave):
        raise HTTPException(401, "chave de API ausente ou inválida")


def _guardar(r: dict) -> str:
    agora = time.time()
    for c in [c for c, (ate, _) in _textos.items() if ate < agora]:
        del _textos[c]
    codigo = "".join(secrets.choice(_LETRAS) for _ in range(6))
    _textos[codigo] = (agora + GUARDA, r)
    return codigo


def _ler(conteudo: bytes, nome: str) -> dict:
    if not conteudo:
        raise HTTPException(400, "arquivo vazio")
    if len(conteudo) > MAX_ARQUIVO:
        raise HTTPException(413, f"arquivo maior que {MAX_ARQUIVO // 2**20} MB")
    try:
        partes, unidade = paginas_do_arquivo(conteudo)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # PDF corrompido/protegido: diz o que houve em vez de 500 mudo
        raise HTTPException(400, f"não consegui ler o arquivo: {type(e).__name__}")
    r = trechos(partes, unidade)
    print(f"trechos: {nome!r} {len(conteudo)} bytes, {r['paginas_total']} {unidade}, "
          f"cortado={r['cortado']}, {len(r['texto'])} chars", flush=True)  # sem conteudo no log
    return r


@app.post("/enviar")
async def enviar(request: Request, x_nome_arquivo: str = Header("")):
    # Pagina aberta (sem senha): as travas protegem a VM, que divide memoria com outros servicos.
    agora = time.time()
    _envios[:] = [t for t in _envios if t > agora - 60]
    if len(_envios) >= MAX_ENVIOS_POR_MIN:
        raise HTTPException(429, "muitos envios agora: espere 1 minuto e tente de novo")
    if sum(1 for ate, _ in _textos.values() if ate > agora) >= MAX_GUARDADOS:
        raise HTTPException(429, "servico cheio: espere alguns minutos e tente de novo")
    if int(request.headers.get("content-length") or 0) > MAX_ARQUIVO:
        raise HTTPException(413, f"arquivo maior que {MAX_ARQUIVO // 2**20} MB")
    if not _ocupado.acquire(blocking=False):  # um arquivo por vez: 43 MB usam ~150 MB de memoria
        raise HTTPException(429, "outra petição está sendo lida: tente de novo em alguns segundos")
    try:
        _envios.append(agora)
        r = await run_in_threadpool(_ler, await request.body(), unquote(x_nome_arquivo))
    finally:
        _ocupado.release()
    codigo = _guardar(r) if r["texto"] else None
    return {"codigo": codigo, "paginas_total": r["paginas_total"], "aviso": r["aviso"]}


@app.get("/v1/trechos/{codigo}")
def buscar(codigo: str, x_api_key: str | None = Header(None)):
    exigir_chave(x_api_key)
    achado = _textos.get(codigo.strip().upper())
    if not achado or achado[0] < time.time():
        raise HTTPException(404, f"código não encontrado ou vencido (vale 2 horas). Envie a petição "
                                 f"de novo em {BASE}/enviar e use o código novo.")
    return achado[1]


# --- contratos de honorario: o robo (que tem a sessao do Legal One) envia a lista a cada ciclo
# e o agente consulta por cliente, para o advogado ESCOLHER numa lista em vez de lembrar o numero.
CONTRATOS_ARQ = os.environ.get("PETICAO_CONTRATOS_ARQ", "/opt/peticao/contratos.json")
CONTRATOS_VELHOS = 30 * 60  # sem atualizar ha 30 min = robo parado, avisar
MAX_CONTRATOS = 5000
_CAMPOS = ("numero", "contratante_id", "contratante", "descricao", "situacao")
_contratos: dict = {"em": 0.0, "lista": []}


def _sem_acento(t) -> str:
    t = unicodedata.normalize("NFKD", str(t or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()  # "Ltda." == "Ltda", "S/A" == "S A"


def _carregar_contratos():
    try:
        with open(CONTRATOS_ARQ, encoding="utf8") as f:
            _contratos.update(json.load(f))
    except (OSError, ValueError):
        pass  # primeira subida: ainda nao ha lista


_carregar_contratos()


@app.post("/v1/contratos")
async def receber_contratos(request: Request, x_api_key: str | None = Header(None)):
    exigir_chave(x_api_key)
    try:
        corpo = json.loads(await request.body())
        lista = [{c: str(l.get(c) or "") for c in _CAMPOS} for l in corpo["contratos"] if l.get("numero")]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(400, "corpo esperado: {\"contratos\": [{numero, contratante_id, contratante, descricao, situacao}]}")
    if not lista or len(lista) > MAX_CONTRATOS:
        raise HTTPException(400, "lista vazia ou grande demais (nao substituo a lista boa por uma vazia)")
    novo = {"em": time.time(), "lista": lista}
    tmp = CONTRATOS_ARQ + ".tmp"
    try:
        with open(tmp, "w", encoding="utf8") as f:
            json.dump(novo, f, ensure_ascii=False)
        os.replace(tmp, CONTRATOS_ARQ)
    except OSError:
        pass  # sem disco o servico continua com a copia da memoria
    _contratos.update(novo)
    return {"recebidos": len(lista)}


@app.get("/v1/contratos")
def contratos_do_cliente(cliente: str = "", contratante_id: str = "", todos: bool = False,
                         x_api_key: str | None = Header(None)):
    exigir_chave(x_api_key)
    nome = set(_sem_acento(cliente).split())
    if not nome and not contratante_id:
        raise HTTPException(400, "informe o nome do cliente")
    achados = [c for c in _contratos["lista"]
               if (todos or _sem_acento(c["situacao"]) == "vigente")
               and ((contratante_id and c["contratante_id"] == contratante_id)
                    or (nome and nome <= set(_sem_acento(c["contratante"]).split())))]
    idade = time.time() - _contratos["em"] if _contratos["em"] else None
    aviso = ""
    if idade is None:
        aviso = "A lista de contratos ainda não foi enviada pelo robô. Peça o número do contrato ao advogado."
    elif idade > CONTRATOS_VELHOS:
        aviso = f"Lista de contratos desatualizada (última atualização há {int(idade // 60)} min)."
    return {"contratos": achados, "atualizada_ha_s": None if idade is None else int(idade), "aviso": aviso,
            "contratantes": sorted({c["contratante"] for c in achados})}


@app.get("/enviar", response_class=HTMLResponse)
def pagina():
    return PAGINA


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/connector.json")
def conector():
    # "Importar OpenAPI da URL" do Power Apps baixa pelo navegador: precisa de CORS
    return JSONResponse(swagger(BASE), headers={"Access-Control-Allow-Origin": "*"})


def swagger(base_url: str) -> dict:
    u = urlparse(base_url or "https://exemplo/peticao")
    saida = {"type": "object", "properties": {
        "texto": {"type": "string"}, "paginas_total": {"type": "integer"}, "cortado": {"type": "boolean"},
        "aviso": {"type": "string"}}}
    return {
        "swagger": "2.0",
        "info": {"title": "Trechos da Peticao CF", "version": "2.0",
                 "description": "Texto da petição enviada na página da VM (começo e pedidos)."},
        "host": u.netloc, "basePath": u.path or "/", "schemes": ["https"],
        "produces": ["application/json"],
        "securityDefinitions": {"api_key": {"type": "apiKey", "in": "header", "name": "X-API-Key"}},
        "security": [{"api_key": []}],
        "paths": {"/v1/trechos/{codigo}": {"get": {
            "operationId": "LerPeticaoPorCodigo", "summary": "Ler petição pelo código",
            "description": "Use quando o advogado informar o código de 6 letras/números que recebeu ao enviar "
                           "a petição na página de envio. Extraia SÓ do texto devolvido: petições longas vêm "
                           "com o começo (vara, CNJ, qualificação das partes) e a seção de pedidos até o fim "
                           "(valor da causa); o meio vem marcado como omitido. Se 'aviso' vier preenchido, "
                           "mostre ao advogado.",
            "parameters": [{"in": "path", "name": "codigo", "required": True, "type": "string",
                            "description": "Código de 6 caracteres informado pelo advogado"}],
            "responses": {"200": {"description": "Trechos", "schema": saida},
                          "404": {"description": "Código não encontrado ou vencido"}}}},
        "/v1/contratos": {"get": {
            "operationId": "ListarContratosDoCliente", "summary": "Listar contratos de honorário do cliente",
            "description": "Use depois de extrair o cliente da petição. Mostre ao advogado os contratos vigentes "
                           "(número e descrição) para ele ESCOLHER; nunca escolha sozinho. Ofereça também "
                           "'outro' e 'não sei'. Se 'aviso' vier preenchido, mostre ao advogado.",
            "parameters": [{"in": "query", "name": "cliente", "required": True, "type": "string",
                            "description": "Nome do cliente como está na petição"}],
            "responses": {"200": {"description": "Contratos vigentes do cliente", "schema": {
                "type": "object", "properties": {
                    "contratos": {"type": "array", "items": {"type": "object", "properties": {
                        "numero": {"type": "string"}, "contratante": {"type": "string"},
                        "descricao": {"type": "string"}, "situacao": {"type": "string"}}}},
                    "aviso": {"type": "string"}}}}}}}}}


PAGINA = """<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Enviar petição</title>
<style>body{font-family:Segoe UI,Arial,sans-serif;background:#d6d1c9;color:#1a3b34;margin:0;padding:40px 16px}
main{max-width:520px;margin:auto;background:#fff;border-radius:10px;padding:28px}
h1{font-size:22px;margin-top:0}button{background:#1a3b34;color:#fff;border:0;border-radius:6px;padding:10px 18px;
font-size:15px;cursor:pointer}button:disabled{opacity:.5}#codigo{font-size:40px;font-weight:700;letter-spacing:6px;
margin:12px 0}.aviso{background:#fff6dd;padding:10px;border-radius:6px}</style></head><body><main>
<h1>Petição longa para o Copilot</h1>
<p>Envie a petição inicial (PDF ou Word, qualquer tamanho). Pode ser o processo inteiro baixado do PJe:
só a inicial é usada.</p>
<p><input type="file" id="arq" accept=".pdf,.docx"></p><p><button id="ir" disabled>Enviar</button></p>
<div id="saida" aria-live="polite"></div></main><script>
const arq=document.getElementById('arq'),ir=document.getElementById('ir'),saida=document.getElementById('saida');
arq.onchange=()=>{ir.disabled=!arq.files.length};
ir.onclick=async()=>{ir.disabled=true;saida.textContent='Lendo a petição...';
 try{const r=await fetch('enviar',{method:'POST',body:arq.files[0],
   headers:{'X-Nome-Arquivo':encodeURIComponent(arq.files[0].name)}});
  const j=await r.json();saida.innerHTML='';
  if(!r.ok){saida.textContent='Erro: '+(j.detail||r.status);return}
  if(j.codigo){saida.innerHTML='<p>Digite no Copilot:</p><div id="codigo"></div><p>Vale por 2 horas.</p>';
   document.getElementById('codigo').textContent='Petição '+j.codigo}
  if(j.aviso){const a=document.createElement('p');a.className='aviso';a.textContent=j.aviso;saida.appendChild(a)}
 }catch(e){saida.textContent='Erro ao enviar: '+e}finally{ir.disabled=false}};
</script></body></html>"""
