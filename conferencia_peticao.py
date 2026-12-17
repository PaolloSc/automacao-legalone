"""Conferencia da peticao trabalhista: o advogado manda o arquivo, a IA extrai, ele corrige e confirma.

PASSO 1 (so' local, dados ficticios): sem login (passo 2) e sem ligar na fila (passo 3).
/confirmar so' devolve o pedido pronto; quem o poe na fila e' o passo 3. Suba so' em 127.0.0.1:
    uvicorn conferencia_peticao:app --host 127.0.0.1 --port 8770
  POST /extrair?cnj=&polo=&advogado=&contrato=  corpo = arquivo (PDF/DOCX), X-Nome-Arquivo
  POST /confirmar {"campos": {...}}             valida o que o advogado conferiu
O arquivo nao e' guardado: vive so' durante a requisicao.
"""
from __future__ import annotations

import html
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import json
import logging
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import unquote

import requests
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse

import conferencia_login as lg
import equipe
import evidencia_campos as evc
import jurisprudencia as jp
import jurisprudencia_stj as jstj
import pedidos_catalogo as pcat
import peticao_arquivo as pa

logger = logging.getLogger(__name__)
MAX_ARQUIVO = 60 * 1024 * 1024  # a inicial de 43 MB do PJe cabe (decisao Q12)
TIPO = "CADASTRO INICIAL"        # v1: so' o cadastro inicial trabalhista (decisao Q6)
NATUREZAS = ("Trabalhista", "Cível", "Empresarial")   # a mesma tela; o robo precisa saber qual (centro de custo, catalogo, polo)
_POLOS_CIVEL = ("Autor", "Réu", "Requerente", "Requerido", "Exequente", "Executado")
POLOS_POR_NATUREZA = {"Trabalhista": ("Reclamante", "Reclamado"), "Cível": _POLOS_CIVEL, "Empresarial": _POLOS_CIVEL}
POLOS = POLOS_POR_NATUREZA["Trabalhista"]
ATIVOS = {"Reclamante", "Autor", "Requerente", "Exequente"}   # polo ativo: contingencia Ativa
TRABALHISTA = ("vinculo_trabalhista", "responsabilidade", "redirecionamento", "tipo_vinculo", "vinculo", "funcao_rcte")


def _natureza(txt) -> str | None:
    return next((n for n in NATUREZAS if _sem_acento(n) == _sem_acento(str(txt or "").strip())), None)


_TODOS_POLOS = {p.lower() for ps in POLOS_POR_NATUREZA.values() for p in ps} | {"ativo", "passivo"}
_CNJ_RE = re.compile(r"\d{7}-\d{2}\.\d{4}\.(\d)\.\d{2}\.\d{4}")
SYSTEM_NATUREZA = ("CLASSIFIQUE A NATUREZA da peca juridica. Devolva SOMENTE JSON: "
                   '{"natureza": "Trabalhista" | "Cível" | "Empresarial" | "Outra"}. '
                   "Trabalhista = relacao de trabalho/emprego (reclamante, reclamada, Justica do Trabalho). "
                   "Empresarial = direito societario (dissolucao, quotas, socios), recuperacao judicial/falencia, titulos de credito, "
                   "contratos entre empresas, propriedade industrial. Civel = o demais direito privado (consumidor, "
                   "responsabilidade civil, contratos, familia nao, posse/propriedade, cobranca). "
                   "Outra = tributario, penal, previdenciario, familia, administrativo e o que nao for as tres acima.")


def _polo_da_natureza(polo: str, nat: str) -> str:
    """'ativo'/'passivo' (ou qualquer polo conhecido) -> o polo desta natureza: Reclamante/Reclamado ou Autor/Reu."""
    if polo in POLOS_POR_NATUREZA[nat]:
        return polo   # ja e' o polo certo (inclusive Exequente/Executado etc.)
    ativo = polo in ATIVOS or polo.lower() == "ativo"
    return POLOS_POR_NATUREZA[nat][0 if ativo else 1]


def _detectar_natureza(texto: str, cnj: str, brain) -> str | None:
    """CNJ da Justica do Trabalho (J=5) decide sozinho; senao o modelo classifica o inicio da peca. None = nao deu."""
    m = _CNJ_RE.search(cnj or "") or _CNJ_RE.search(texto[:6000])
    if m and m.group(1) == "5":
        return "Trabalhista"
    try:
        bruto = brain.ask(f"PECA (inicio):\n{texto[:6000]}", system=SYSTEM_NATUREZA, **pa._modelo_sem_thinking(brain))
        return _natureza(json.loads(bruto[bruto.find("{"):bruto.rfind("}") + 1]).get("natureza"))
    except Exception as e:  # noqa: BLE001 - sem deteccao o advogado escolhe na tela
        logger.warning("[NATUREZA] deteccao indisponivel (%s)", type(e).__name__)
        return None
TIPO_RECURSO = "RECURSO"
TIPO_DECISAO = "DECISOES"
TIPOS = {"inicial": TIPO, "recurso": TIPO_RECURSO, "decisao": TIPO_DECISAO}   # o que a tela aceita em ?tipo= (vazio = a IA identifica)
SYSTEM_TIPO = ("CLASSIFIQUE O TIPO DA PECA juridica. Devolva SOMENTE JSON: "
               '{"tipo": "inicial" | "recurso" | "decisao" | "outra"}. '
               "inicial = peticao inicial que abre o processo (reclamacao trabalhista, acao, embargos de terceiro...). "
               "recurso = peca que recorre de uma decisao (apelacao, recurso ordinario, agravo, recurso especial/revista, "
               "embargos de declaracao, contrarrazoes). decisao = sentenca, acordao ou decisao do juiz/tribunal. "
               "outra = o que nao for nenhuma dessas.")
# Campos do RECURSO (prompts/extracao_peticao.md, forms_mapping.RECURSO_FIELDS): o robo herda cliente/contrario do processo de origem
RECURSO_CAMPOS = ("tipo_cadastro", "natureza", "cnj", "vinculo", "cliente", "contrario", "posicao", "advogado", "instancia",
                  "data_distribuicao", "tipo_classe_recurso", "orgao", "uf", "cidade", "comarca", "numero_turma",
                  "objetos_recurso", "valor_causa", "classificacao_pedidos_recurso", "observacoes")


# Decisao: so' o que o cadastro HTTP do robo grava sem navegador (legalone_http_cadastro.registrar_decisao_http).
# Situacao/valor deferido por pedido, terceirizacao, cobranca de honorarios e interposicao de recurso exigem a tela: ficam de fora.
DECISAO_CAMPOS = ("tipo_cadastro", "natureza", "cnj", "cliente", "contrario", "posicao", "advogado", "fase", "tipo_resultado",
                  "resultado", "motivo_resultado", "data_sentenca", "data_resultado", "valor_acordo_condenacao",
                  "valor_honorarios", "valor_custas", "justificativa_nao_cobranca_honorarios_sucumbenciais",
                  "justificativa_nao_cobranca_honorarios_contratuais")
PROMPT_RECURSO = Path(__file__).with_name("prompts") / "extracao_recurso.md"
PROMPT_DECISAO = Path(__file__).with_name("prompts") / "extracao_decisao.md"
OPCOES_DECISAO = json.loads(Path(__file__).with_name("opcoes_decisao.json").read_text(encoding="utf-8"))   # listas fechadas do LegalOne


def _opcao(valor, lista) -> str:
    """O valor como esta na lista do LegalOne (sem acento/caixa); fora da lista = "NAO LOCALIZADO" (o advogado escolhe)."""
    chave = lambda v: re.sub(r"\s+", " ", _sem_acento(str(v))).strip().lower()
    return next((o for o in lista if chave(o) == chave(valor)), "NAO LOCALIZADO")


def _extrair_decisao(texto: str, informados: dict, brain) -> dict:
    """Uma leitura da decisao: prompt proprio, com as opcoes reais do LegalOne para tipo/resultado/motivo."""
    polo = informados.get("escritorio_representa")
    dica = {k: v for k, v in informados.items() if k in ("advogado", "natureza") and v}
    prompt = (f"INFORMADO PELO ADVOGADO: {json.dumps(dica, ensure_ascii=False)}\n"
              f"O escritorio representa o {polo}.\n\nTEXTO DA PECA:\n{texto[:pa.MAX_CHARS]}")
    sistema = PROMPT_DECISAO.read_text(encoding="utf-8")
    for marca, chave in (("%%TIPOS%%", "tipo_resultado"), ("%%RESULTADOS%%", "resultado"), ("%%MOTIVOS%%", "motivo_resultado")):
        sistema = sistema.replace(marca, " | ".join(OPCOES_DECISAO[chave]))
    bruto = brain.ask(prompt, system=sistema, **pa._modelo_sem_thinking(brain))
    i, j = bruto.find("{"), bruto.rfind("}")
    try:
        campos = json.loads(bruto[i:j + 1])
    except ValueError:
        raise pa.ErroArquivo("a extracao da decisao nao devolveu JSON valido")
    if not isinstance(campos, dict):
        raise pa.ErroArquivo("a extracao da decisao nao devolveu um objeto")
    return campos


def _extrair_recurso(texto: str, informados: dict, brain) -> dict:
    """Uma leitura do recurso: prompt proprio (o da inicial nao pede orgao, classe, turma...). Mesmo contrato de pa.extrair_campos."""
    polo = informados.get("escritorio_representa")
    dica = {k: v for k, v in informados.items() if k in ("advogado", "natureza") and v}
    prompt = (f"INFORMADO PELO ADVOGADO: {json.dumps(dica, ensure_ascii=False)}\n"
              f"O escritorio representa o {polo}.\n\nTEXTO DA PECA:\n{texto[:pa.MAX_CHARS]}")
    bruto = brain.ask(prompt, system=PROMPT_RECURSO.read_text(encoding="utf-8"), **pa._modelo_sem_thinking(brain))
    i, j = bruto.find("{"), bruto.rfind("}")
    try:
        campos = json.loads(bruto[i:j + 1])
    except ValueError:
        raise pa.ErroArquivo("a extracao do recurso nao devolveu JSON valido")
    if not isinstance(campos, dict):
        raise pa.ErroArquivo("a extracao do recurso nao devolveu um objeto")
    return campos


def _detectar_tipo(texto: str, brain) -> str | None:
    """'inicial' | 'recurso' | 'decisao' | 'outra' pelo modelo; None = nao deu (o advogado escolhe na tela)."""
    try:
        bruto = brain.ask(f"PECA (inicio):\n{texto[:6000]}", system=SYSTEM_TIPO, **pa._modelo_sem_thinking(brain))
        t = str(json.loads(bruto[bruto.find("{"):bruto.rfind("}") + 1]).get("tipo") or "").lower()
        return t if t in ("inicial", "recurso", "decisao", "outra") else None
    except ValueError:   # resposta sem JSON: o advogado escolhe na tela
        return None
    except Exception as e:  # noqa: BLE001 - modelo fora do ar: o mesmo erro das leituras (502), nao "escolha o tipo"
        raise ErroLeitura(f"a leitura do tipo da peca falhou ({type(e).__name__}): tente de novo") from e


REPETIR_SE_FALHAR = ("descricao_pedidos", "pedidos", "objetos")
# Sem pesquisa de jurisprudencia o modelo so' chuta: vale o padrao trabalhista do escritorio (docs/COPILOT_AGENTE.md),
# "Possivel"; Perda se o cliente e' reclamado, Exito se e' reclamante. O advogado ajusta (a dica avisa).
PREVISAO = {p: ("Êxito" if p in ATIVOS else "Perda") for ps in POLOS_POR_NATUREZA.values() for p in ps}
GRAU_PADRAO = "Possível"
CONTINGENCIA = {p: ("Ativa" if p in ATIVOS else "Passiva") for p in PREVISAO}  # polo do CLIENTE
VAZIOS = ("", "NAO LOCALIZADO", None)
# Campos Comuns do CADASTRO INICIAL (prompts/extracao_peticao.md): o resto que o modelo devolve (custas,
# data_sentenca, cobranca_*...) e' de outros tipos e so' polui a conferencia.
CAMPOS = ("tipo_cadastro", "natureza", "cnj", "cliente", "contrario", "instancia", "fase", "contingencia", "probabilidade",
          "grau_probabilidade", "risco", "justificativa_risco", "contrato_honorarios", "incluir_relatorio",
          "funcao_rcte", "outros_envolvidos", "advogado", "procedimento", "cidade_comarca", "valor_causa", "objetos",
          "data_distribuicao", "pedidos", "vinculo_trabalhista", "descricao_pedidos", "responsabilidade",
          "data_julgamento", "data_citacao", "redirecionamento", "posicao", "tipo_vinculo", "vinculo")
LEITURAS = 3   # leituras independentes por peticao; vale o voto da maioria (a IA oscila entre rodadas)
LIVRES = ("objetos", "pedidos", "descricao_pedidos")   # texto livre: nao da' para votar por igualdade
# o valor destes campos nao vem do voto das leituras (o codigo ou o advogado decidem): divergencia deles seria aviso falso
DECIDIDOS_PELO_CODIGO = {"natureza", "posicao", "contingencia", "probabilidade", "grau_probabilidade", "risco",
                         "justificativa_risco", "tipo_cadastro", "contrato_honorarios", "escritorio_representa"}
RESULTADO = ("tipo_resultado", "resultado", "motivo_resultado", "data_resultado")  # so' se ja houver decisao/acordo


def so_do_inicial(c: dict) -> dict:
    if c.get("tipo_cadastro") == TIPO_RECURSO:   # recurso: so' os campos do recurso (nada de pedidos, risco, jurisprudencia)
        return {k: v for k, v in c.items() if k in RECURSO_CAMPOS}
    if c.get("tipo_cadastro") == TIPO_DECISAO:
        return {k: v for k, v in c.items() if k in DECISAO_CAMPOS}
    trab = (c.get("natureza") or "Trabalhista") == "Trabalhista"   # vinculo/responsabilidade/... so' existem na trabalhista
    return {k: v for k, v in c.items() if (k in CAMPOS and (trab or k not in TRABALHISTA)) or (k in RESULTADO and v not in VAZIOS)}



@asynccontextmanager
async def _partida(_app):
    load_dotenv(ENV)  # uvicorn nao le o .env; nao sobrescreve o que a VM ja' exporta
    yield


app = FastAPI(title="Conferencia de peticao", lifespan=_partida)
app.include_router(lg.router)
cerebro = None  # injetavel nos testes
ENV = Path(__file__).with_name(".env")


def _fila(metodo: str, caminho: str, **kw):
    """Unico ponto de rede com a fila do Extrator (na VM, ao lado desta pagina)."""
    url, chave = os.getenv("CONFERENCIA_FILA_URL", "").rstrip("/"), os.getenv("CONFERENCIA_FILA_KEY", "")
    if not (url and chave):
        raise HTTPException(503, "a fila nao esta configurada: nada foi enviado")
    try:
        return requests.request(metodo, url + caminho, headers={"X-Api-Key": chave}, timeout=15, **kw)
    except requests.RequestException:
        raise HTTPException(502, "a fila esta indisponivel: nada foi enviado")


def _brain():
    if cerebro is not None:
        return cerebro
    load_dotenv(ENV)  # nao sobrescreve o que a VM ja' exporta; sem isto o modelo cai no login OAuth e trava
    from claude_brain import get_brain
    return get_brain()


def cnj_formatado(txt: str) -> str | None:
    """CNJ de 20 digitos com digito verificador correto (mod 97), no formato NNNNNNN-DD.AAAA.J.TR.OOOO."""
    d = re.sub(r"\D", "", txt or "")
    if len(d) != 20 or int(d[:7] + d[9:] + d[7:9]) % 97 != 1:
        return None
    return f"{d[:7]}-{d[7:9]}.{d[9:13]}.{d[13]}.{d[14:16]}.{d[16:]}"


PROMPT_RISCO = (
    "Voce casa os PEDIDOS de uma peticao com os assuntos da TABELA DE ASSUNTOS (codigo|assunto). "
    'Responda SOMENTE com JSON: {"assuntos": [{"codigo": N, "valor": reais ou null}]}, um item por pedido que '
    "corresponda a um assunto da tabela, com o valor do pedido em reais SE a peticao o disser (senao null). "
    "Use so codigos que existam na tabela; pedido sem assunto correspondente nao entra. "
    "Pedido declaratorio ou que nao envolva pagamento (grupo economico, responsabilidade solidaria ou subsidiaria, "
    "justica gratuita, honorarios, oficios, citacao) nao entra; reflexos e FGTS ja estao dentro do pedido principal, "
    "nao sao itens a parte. Se um mesmo valor cobre mais de um assunto (ex.: FGTS e multa de 40%, com um valor so'), "
    "repita esse valor em cada um desses assuntos.")


# UF -> TRT. SP fica de fora de proposito: tem TRT-2 e TRT-15, e so a cidade decidiria (nunca chutar).
_TRT_DA_UF = {"RJ": 1, "MG": 3, "RS": 4, "BA": 5, "PE": 6, "CE": 7, "PA": 8, "AP": 8, "PR": 9, "DF": 10, "TO": 10,
              "AM": 11, "RR": 11, "SC": 12, "PB": 13, "RO": 14, "AC": 14, "MA": 16, "ES": 17, "GO": 18, "AL": 19,
              "SE": 20, "RN": 21, "PI": 22, "MT": 23, "MS": 24}


def _alias_pela_comarca(comarca: str) -> str | None:
    """'Contagem/MG' -> 'trt3'. Sem UF reconhecivel, ou SP (ambiguo), devolve None."""
    m = re.search(r"[/\- ]\s*([A-Za-z]{2})\s*$", str(comarca or ""))
    tr = _TRT_DA_UF.get(m.group(1).upper()) if m else None
    return f"trt{tr}" if tr else None


def _sem_acento(t: str) -> str:
    return unicodedata.normalize("NFKD", (t or "").lower()).encode("ascii", "ignore").decode()


# Salario minimo 2026 (Decreto 12.797/2025). Atualizar em janeiro: o teto do rito sumarissimo e' 40 SM (CLT art. 852-A).
SALARIO_MINIMO = 1621.0


def _valor_reais(txt) -> float | None:
    """'R$ 54.669,06' e '54669.06' -> 54669.06 (o parser de jurimetria le o 2o como milhao)."""
    s = re.sub(r"[^\d.,]", "", str(txt or ""))
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif not re.fullmatch(r"\d+\.\d{1,2}", s):
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def _juris_resposta(juris: dict | None) -> dict | None:
    return {"fontes": juris["fontes"], "base": juris["base"]} if juris else None


def _dicas(campos: dict, juris: dict | None = None, natureza: str = "Trabalhista") -> dict:
    """Avisos ao advogado; nunca alteram um valor."""
    motivo = ("sem precedente do TST aplicavel na base" if natureza == "Trabalhista"
              else "sem precedente do STJ aplicavel na consulta")
    dicas = {k: f"padrao do escritorio ({motivo}): confira" for k in ("probabilidade", "grau_probabilidade")
             if campos.get(k)}
    if juris:
        citados = ", ".join(sorted({f["id"] for f in juris["fontes"]}))
        dicas["grau_probabilidade"] = (f"pelo TST ({citados}); base de {jp.ATUALIZADO_EM}, confira se o precedente continua vigente"
                                       if juris["orgao"] == "TST" else
                                       f"pelo STJ ({citados}); base oficial do STJ, confira se o precedente continua vigente e se os fatos sao analogos")
        if juris.get("probabilidade"):
            dicas["probabilidade"] = dicas["grau_probabilidade"]
    valor = _valor_reais(campos.get("valor_causa"))
    if valor is not None and valor <= 40 * SALARIO_MINIMO and "ordin" in _sem_acento(str(campos.get("procedimento"))):
        dicas["procedimento"] = (f"valor ate 40 salarios minimos (R$ {40 * SALARIO_MINIMO:,.0f}): confira se o rito e' sumarissimo"
                                 .replace(",", "."))
    return dicas


_MINUSCULAS = {"de", "da", "do", "dos", "das", "e", "em", "a", "o"}
_SIGLAS = {"ltda": "Ltda", "spe": "SPE", "eireli": "Eireli", "me": "ME", "epp": "EPP", "mei": "MEI", "cia": "Cia"}


def _nome_proprio(txt):
    """'MUNICÍPIO DE BETIM' -> 'Município de Betim'. So' mexe em texto TODO em maiusculas; marca com caixa propria fica."""
    if not isinstance(txt, str) or txt in VAZIOS:
        return txt
    letras = [ch for ch in txt if ch.isalpha()]
    if len(letras) < 4 or sum(ch.isupper() for ch in letras) / len(letras) < 0.8:
        return txt
    def palavra(m):
        w = m.group(0).lower()
        if w in _SIGLAS:
            return _SIGLAS[w]
        return w if w in _MINUSCULAS and m.start() > 0 else w.capitalize()
    return re.sub(r"S/A", "S/A", re.sub(r"\b\w+\b", palavra, txt.lower().replace("s/a", "\x00"))).replace("\x00", "S/A")


def _normalizar(campos: dict, texto: str) -> dict:
    """A IA oscila no FORMATO, nao no conteudo (medido 16/12): o codigo padroniza."""
    c = dict(campos)
    for k in ("cliente", "contrario", "outros_envolvidos"):
        if k in c:
            c[k] = _nome_proprio(c[k])
    if c.get("valor_causa") not in VAZIOS:
        v = _valor_reais(c["valor_causa"])
        if v is not None:
            c["valor_causa"] = "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    cidade = c.get("cidade_comarca")
    if cidade not in VAZIOS and "/" not in str(cidade):   # a UF so' entra se o proprio texto a traz
        m = re.search(r"(?i:" + re.escape(str(cidade).strip()) + r")\s*[/\-\u2013]\s*([A-Z]{2})\b", texto or "")
        if m:
            c["cidade_comarca"] = f"{str(cidade).strip()}/{m.group(1)}"
    if c.get("redirecionamento") in VAZIOS:   # Sim/Nao que a peticao nao menciona: "Nao" (regra do prompt)
        c["redirecionamento"] = "Nao"
    return c


class ErroLeitura(Exception):
    pass


def _votar(leituras: list, texto: str):
    """Junta as leituras: normaliza cada uma e fica com o valor da maioria. -> (campos, campos_em_que_divergiram)"""
    lidas = []
    for l in leituras:
        l = dict(l)
        if "responsabilidade" in l:
            l["responsabilidade"] = _responsabilidade(str(l.get("responsabilidade") or ""), texto)
        achado = equipe.resolver(str(l.get("advogado") or "")) if l.get("advogado") not in VAZIOS else None
        if achado:   # "Marcello Leite" e "Marcello Silva Nunes Leite" sao a mesma pessoa: nao e' divergencia
            l["advogado"] = achado[0]
        lidas.append(_normalizar(l, texto))
    campos, divergentes = {}, []
    for k in dict.fromkeys(k for l in lidas for k in l):
        vals = [l[k] for l in lidas if k in l]
        if k in LIVRES:
            campos[k] = next((v for v in vals if v not in VAZIOS), vals[0])
            continue
        chave = lambda v: re.sub(r"\W+", " ", _sem_acento(str(v))).strip()
        votos = {}
        for v in vals:
            votos.setdefault(chave(v), []).append(v)
        # mais votos; empate: o preenchido, depois a ordem de leitura (sorted e' estavel)
        melhor = sorted(votos.values(), key=lambda g: (-len(g), g[0] in VAZIOS))[0]
        # na mesma opiniao, a grafia mais comum; empate: a mais acentuada ("Município" e' melhor que "Municipio")
        campos[k] = max(melhor, key=lambda v: (melhor.count(v), sum(ord(ch) > 127 for ch in str(v))))
        if len(votos) > 1:
            divergentes.append(k)
    return campos, divergentes


def _responsabilidade(da_ia: str, texto: str = "") -> str:
    """Uma das 3 opcoes reais do campo 3764 do LegalOne (Direta, Subsidiaria, Solidaria), ou "".
    O que a IA disse vale se apontar exatamente uma; senao, o texto da peticao -- mas so' por solidaria/subsidiaria:
    "direta" no texto e' ruido ("diretamente", "acao direta"). Duas (ou nenhuma): o advogado decide."""
    def norm(t): return unicodedata.normalize("NFKD", (t or "").lower()).encode("ascii", "ignore").decode()
    def achadas(t, chaves): return [nome for chave, nome in chaves if re.search(chave, t)]
    ia = achadas(norm(da_ia), ((r"\bdireta\b", "Direta"), ("subsidiari", "Subsidiária"), ("solidari", "Solidária")))
    if len(ia) == 1:
        return ia[0]
    no_texto = achadas(norm(texto), (("subsidiari", "Subsidiária"), ("solidari", "Solidária")))
    return no_texto[0] if len(no_texto) == 1 else ""


def _risco_pela_tabela(campos: dict, cnj: str, brain, texto: str = "") -> tuple[str, str]:
    """risco + justificativa, pela tabela de jurimetria do tribunal do CNJ (mesma fonte do Copilot).
    Qualquer falha (sem tabela, sem JSON, codigo inventado) devolve vazio: o advogado preenche."""
    import jurimetria_risco as jr
    from jurimetria_datajud import alias_do_cnj
    # inicial nova nao tem CNJ: a UF da comarca so' vale p/ peticao trabalhista (tabelas de TRT nao servem a outro ramo)
    alias = alias_do_cnj(cnj) or (_alias_pela_comarca(campos.get("cidade_comarca")) if _sem_acento(texto).count("trabalh") else "") or ""
    tab = jr.tabela(alias)
    if not tab:
        return "", ""
    linhas = "\n".join(f"{cod}|{l['assunto']}" for cod, l in tab.items())
    # a peticao inteira: os valores por pedido (que decidem o risco) nao estao no resumo
    pedidos = texto[:60_000] or campos.get("pedidos") or campos.get("descricao_pedidos") or campos.get("objetos") or ""
    prompt = f"PEDIDOS:\n{pedidos}\n\nTABELA DE ASSUNTOS:\n{linhas}"
    try:
        bruto = brain.ask(prompt, system=PROMPT_RISCO, **pa._modelo_sem_thinking(brain))
        escolhidos = json.loads(bruto[bruto.find("{"):bruto.rfind("}") + 1]).get("assuntos")
        risco, detalhe = jr.risco_dos_pedidos(alias, escolhidos if isinstance(escolhidos, list) else [])
    except (ValueError, AttributeError, TypeError):
        return "", ""
    return ({"Medio": "Médio"}.get(risco, risco) or ""), detalhe


@app.post("/extrair")
async def extrair(request: Request, cnj: str = "", polo: str = "", advogado: str = "", contrato: str = "",
                  natureza: str = "", tipo: str = "", x_nome_arquivo: str = Header(""), _usuario: dict = Depends(lg.exigir_usuario)):
    erros = []
    cnj_ok = cnj_formatado(cnj) if cnj.strip() else None   # vazio: a IA tenta extrair da peticao
    if cnj.strip() and not cnj_ok:
        erros.append("o CNJ digitado e' invalido (confira os 20 digitos) ou deixe em branco para extrair da peticao")
    tp = tipo.strip().lower()   # vazio: a IA identifica o tipo da peca
    if tp and tp not in TIPOS:
        erros.append(f"tipo deve ser um de: {', '.join(TIPOS)}")
    nat = _natureza(natureza) if natureza.strip() else None   # vazio: a IA detecta pela peticao
    if natureza.strip() and not nat:
        erros.append(f"natureza deve ser uma de: {', '.join(NATUREZAS)}")
    if polo.lower() not in _TODOS_POLOS:
        erros.append("diga qual parte o escritorio representa: polo ativo (autor/reclamante) ou passivo (reu/reclamado)")
    elif nat and polo.lower() not in {p.lower() for p in POLOS_POR_NATUREZA[nat]} | {"ativo", "passivo"}:
        erros.append("o polo nao e' da natureza escolhida: " + " ou ".join(POLOS_POR_NATUREZA[nat]))
    if advogado and advogado not in equipe.EQUIPE:  # lista fechada: Marcela, Marcello e Marcelo sao tres pessoas
        erros.append("escolha o advogado responsavel na lista (ou deixe em branco para pegar da assinatura)")
    if erros:
        raise HTTPException(422, "; ".join(erros))
    if int(request.headers.get("content-length") or 0) > MAX_ARQUIVO:
        raise HTTPException(413, f"arquivo maior que {MAX_ARQUIVO // 2**20} MB")
    corpo = await request.body()
    if not corpo:
        raise HTTPException(400, "arquivo vazio")
    if len(corpo) > MAX_ARQUIVO:
        raise HTTPException(413, f"arquivo maior que {MAX_ARQUIVO // 2**20} MB")
    digitados = ({"cnj"} if cnj.strip() else set()) | ({"advogado"} if advogado else set())   # ja' sao dele: sem evidencia
    informados = {"tipo_cadastro": TIPOS.get(tp, TIPO), "advogado": advogado or None, "contrato_honorarios": contrato.strip()}

    brain = _brain()  # uma vez por requisicao

    lido = {}

    def _uma():
        ler = {"recurso": _extrair_recurso, "decisao": _extrair_decisao}.get(lido["tipo"], pa.extrair_campos)
        return ler(lido["texto"], informados, brain)

    def _ler():
        lido["texto"] = pa.texto_do_arquivo(corpo, unquote(x_nome_arquivo))
        lido["tipo"] = tp or _detectar_tipo(lido["texto"], brain)
        if lido["tipo"] not in TIPOS:
            raise pa.ErroArquivo({"outra": "nao parece peticao inicial, recurso nem decisao: confira o arquivo"}.get(
                lido["tipo"], "nao consegui identificar o tipo da peca: escolha 'Peticao inicial', 'Recurso' ou 'Decisao' na tela e envie de novo"))
        informados["tipo_cadastro"] = TIPOS[lido["tipo"]]
        lido["nat"] = nat or _detectar_natureza(lido["texto"], cnj_ok or "", brain)
        if not lido["nat"]:
            raise pa.ErroArquivo("nao consegui identificar a natureza da peticao (trabalhista, civel ou empresarial): "
                                 "escolha a natureza na tela e envie de novo")
        lido["polo"] = _polo_da_natureza(polo, lido["nat"])
        informados.update(natureza=lido["nat"], escritorio_representa=lido["polo"])
        with ThreadPoolExecutor(LEITURAS) as ex:   # leituras em paralelo: o tempo e' o de uma
            futuros = [ex.submit(_uma) for _ in range(LEITURAS)]
        leituras, falha = [], None
        for f in futuros:
            try:
                leituras.append(f.result())
            except pa.ErroArquivo:
                raise
            except Exception as e:   # uma leitura que cai nao derruba as outras
                falha = e
        if not leituras:
            raise ErroLeitura(f"as leituras falharam ({type(falha).__name__}): tente de novo") from falha
        campos, lido["divergentes"] = _votar(leituras, lido["texto"])
        # a IA as vezes desiste dos pedidos ("NAO LOCALIZADO") mesmo com eles no texto: uma releitura, so' desses campos
        falhos = [k for k in REPETIR_SE_FALHAR if campos.get(k) == "NAO LOCALIZADO"] if lido["tipo"] == "inicial" else []
        if falhos:
            segunda = _uma()
            campos.update({k: segunda[k] for k in falhos if segunda.get(k) not in VAZIOS})
        return campos

    try:
        campos = await run_in_threadpool(_ler)
    except pa.ErroArquivo as e:
        raise HTTPException(422, str(e))
    except ErroLeitura as e:
        raise HTTPException(502, str(e))
    nat, polo = lido["nat"], lido["polo"]
    extraidos = ["natureza"] if not natureza.strip() else []   # azul na tela: a IA decidiu, o advogado confere
    if not tp:
        extraidos.append("tipo_cadastro")
    posterior = lido["tipo"] != "inicial"   # recurso e decisao: o processo ja existe no LegalOne
    if not cnj_ok:   # sem CNJ digitado: so' vale o que a peticao traz E fecha o digito verificador (nunca palpite)
        cnj_ok = cnj_formatado(str(campos.get("cnj") or ""))
        if cnj_ok:
            extraidos.append("cnj")
    if not advogado:
        achado = equipe.resolver(str(campos.get("advogado") or ""))   # None se ambiguo ou de fora do escritorio
        # a IA as vezes inventa um nome da equipe: so' vale quem aparece na propria peticao (>= 2 nomes)
        advogado = achado[0] if achado and len(equipe._tokens(achado[0]) & equipe._tokens(lido.get("texto", ""))) >= 2 else ""
        if advogado:
            extraidos.append("advogado")
    informados["advogado"] = advogado
    campos.update({k: v for k, v in informados.items() if v is not None}, cnj=cnj_ok or "", posicao=polo)
    campos.pop("escritorio_representa")
    if posterior:
        if not cnj_ok:
            raise HTTPException(422, f"{lido['tipo']} exige o CNJ: informe o numero do processo (nao achei na peca)")
        if lido["tipo"] == "recurso" and campos.get("vinculo") in VAZIOS:   # recurso com o mesmo numero do processo de origem (o caso comum); senao o advogado corrige
            campos["vinculo"] = cnj_ok
    else:
        campos.update(probabilidade=PREVISAO[polo], grau_probabilidade=GRAU_PADRAO, contingencia=CONTINGENCIA[polo])
    # a IA oscilava aqui: vale o que ela disse (forcado a uma opcao real do LegalOne); senao, o texto da peticao
    if nat == "Trabalhista" and not posterior:
        campos["responsabilidade"] = _responsabilidade(str(campos.get("responsabilidade") or ""), lido.get("texto", ""))
    campos = _normalizar(campos, lido.get("texto", ""))   # antes do risco: a UF da comarca escolhe a tabela
    # o Legal One so' aceita pedido do catalogo: o modelo escolhe os nomes e o codigo confere (falhou/nada: fica o extraido)
    nomes = [] if posterior else await run_in_threadpool(pcat.escolher, lido.get("texto", ""), brain, nat)
    if nomes:
        campos["pedidos"] = pcat.como_texto(nomes)
    # trabalhista: Livro do TST; civel/empresarial: STJ (Kangal). Sem candidato verificado, vale o padrao do escritorio
    juris = (await run_in_threadpool(jp.analisar, nomes, polo, brain, lido.get("texto", ""), None if nat == "Trabalhista" else jstj.FONTE)
             if nomes else None)   # so' precedente que o codigo conferiu
    if juris:
        campos["grau_probabilidade"] = juris["grau_probabilidade"]
        campos["probabilidade"] = juris.get("probabilidade") or campos["probabilidade"]
    if lido["tipo"] == "decisao":
        campos["fase"] = "Decisória"   # decisao sempre grava a fase Decisoria (regra do escritorio, 10/12/2026)
        for k in ("tipo_resultado", "resultado", "motivo_resultado"):   # so' vale opcao real do LegalOne
            campos[k] = _opcao(campos.get(k), OPCOES_DECISAO[k])
        if campos.get("data_resultado") in VAZIOS:
            campos["data_resultado"] = campos.get("data_sentenca") or "NAO LOCALIZADO"
    if posterior:   # risco/jurisprudencia sao da inicial; recurso e decisao nao mexem nisso
        justificativa = ""
    else:
        campos["risco"], justificativa = await run_in_threadpool(_risco_pela_tabela, campos, cnj_ok, brain, lido.get("texto", ""))
    # de onde veio cada dado: o modelo cita o trecho, o codigo confere (None = passo indisponivel: nada e' marcado)
    valores = {k: campos.get(k) for k in evc.CAMPOS if k not in digitados and campos.get(k) not in VAZIOS}
    achados = await run_in_threadpool(evc.coletar, lido.get("texto", ""), valores, brain)
    evidencias, sem_evidencia = achados or {}, ([] if achados is None else sorted(set(valores) - set(achados)))
    if justificativa:
        campos["justificativa_risco"] = justificativa
    campos = so_do_inicial(campos)
    return {"campos": campos, "divergentes": [k for k in lido.get("divergentes", []) if k not in DECIDIDOS_PELO_CODIGO and k not in digitados], "evidencias": evidencias, "sem_evidencia": sem_evidencia, "dicas": {} if posterior else _dicas(campos, juris, nat), "jurisprudencia": _juris_resposta(juris), "extraidos": extraidos, "pendentes": sorted(k for k, v in campos.items() if v in VAZIOS)}


@app.post("/confirmar")
async def confirmar(corpo: dict, usuario: dict = Depends(lg.exigir_usuario)):
    c = dict(corpo.get("campos") or {})
    erros = []
    if not cnj_formatado(c.get("cnj", "")):
        erros.append("CNJ invalido")
    recurso = c.get("tipo_cadastro") == TIPO_RECURSO
    decisao = c.get("tipo_cadastro") == TIPO_DECISAO
    for k in (("cliente",) if recurso or decisao else ("cliente", "contrario")):   # o robo herda o contrario do processo de origem
        if c.get(k) in VAZIOS or not str(c.get(k)).strip():
            erros.append(f"{k} nao preenchido")
    if recurso:
        if not cnj_formatado(str(c.get("vinculo") or "")):
            erros.append("vinculo: informe o CNJ do processo de origem do recurso")
        if c.get("tipo_classe_recurso") in VAZIOS or not str(c.get("tipo_classe_recurso")).strip():
            erros.append("tipo_classe_recurso nao preenchido")
    nat = _natureza(c.get("natureza") or "Trabalhista")
    if not nat:
        erros.append(f"natureza deve ser uma de: {', '.join(NATUREZAS)}")
    elif c.get("posicao") not in POLOS_POR_NATUREZA[nat]:
        erros.append("posicao deve ser " + " ou ".join(POLOS_POR_NATUREZA[nat]))
    else:
        c["natureza"] = nat
        lida = _natureza(corpo.get("natureza_lida"))
        if lida and lida != nat:   # pedidos, risco e jurisprudencia foram feitos para a natureza lida: nao se corrige so' o campo
            erros.append(f"a natureza foi alterada de {lida} para {nat} depois da leitura: volte, escolha a natureza no seletor "
                         "da primeira tela e envie a peticao de novo para recalcular pedidos, risco e jurisprudencia")
    if decisao:
        for k in ("tipo_resultado", "resultado", "motivo_resultado"):
            if _opcao(c.get(k), OPCOES_DECISAO[k]) == "NAO LOCALIZADO":
                if k != "motivo_resultado":
                    erros.append(f"{k}: escolha uma das opcoes do Legal One")
                else:   # o motivo e' opcional: fora da lista fica vazio e a decisao grava o resto
                    c[k] = ""
            else:
                c[k] = _opcao(c[k], OPCOES_DECISAO[k])
        if all(c.get(k) in VAZIOS for k in ("data_sentenca", "data_resultado")):
            erros.append("data_sentenca ou data_resultado nao preenchida")
        c["fase"] = "Decisória"
    if c.get("tipo_cadastro") not in TIPOS.values():
        erros.append(f"esta pagina so' cadastra {' ou '.join(TIPOS.values())}")
    if c.get("advogado") not in equipe.EQUIPE:
        erros.append("advogado deve ser alguem da equipe")
    if erros:
        raise HTTPException(422, "; ".join(erros))
    c["cnj"] = cnj_formatado(c["cnj"])
    if recurso:
        c["vinculo"] = cnj_formatado(c["vinculo"])
    pedido = {**so_do_inicial(c), "conferido": True, "solicitante": usuario.get("email", "")}
    r = await run_in_threadpool(_fila, "POST", "/v1/pedidos", json=pedido)
    if r.status_code not in (200, 202):
        raise HTTPException(502, f"a fila recusou o pedido ({r.status_code}): nada foi enviado")
    j = r.json()
    return {"pedido": pedido, "fila_id": j["id"], "status": j["status"], "duplicado": bool(j.get("duplicado")), "reaberto": bool(j.get("reaberto"))}


ESTADOS = {"pendente": "na fila", "processando": "cadastrando", "feito": "cadastrado", "erro": "erro"}


@app.get("/status/{pid}")
async def status(pid: int, _usuario: dict = Depends(lg.exigir_usuario)):
    r = await run_in_threadpool(_fila, "GET", f"/v1/pedidos/{pid}")
    if r.status_code == 404:
        raise HTTPException(404, "pedido nao existe")
    if r.status_code != 200:
        raise HTTPException(502, "nao consegui consultar a fila")
    p = r.json()  # so' estes campos voltam: o pedido (nomes de clientes) nao
    return {"id": p["id"], "estado": ESTADOS.get(p["status"], p["status"]), "processo_id": p.get("processo_id"),
            "erro": p.get("erro"), "tentativas": p.get("tentativas")}


PAGINA = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Cadastro de petição inicial, recurso ou decisão</title>
<style>body{font:15px system-ui;max-width:820px;margin:24px auto;padding:0 12px;color:#1a3b34}
label{display:block;margin:8px 0 2px;font-weight:600}input,select,textarea{width:100%;box-sizing:border-box;padding:6px;border:1px solid #bbb;border-radius:4px;font:inherit}
button{margin-top:14px;padding:9px 18px;background:#1a3b34;color:#fff;border:0;border-radius:4px;font:inherit;cursor:pointer}
.pend{background:#fff6d6}.ext{background:#e3f0ff}.sem{background:#ffe9d6}.evid{display:block;color:#555;font-weight:400;font-size:.8em}#msg{margin-top:12px;white-space:pre-wrap}.erro{color:#a40000}</style>
<h2>Cadastro de petição inicial, recurso ou decisão</h2>
<form id=f>
<label>Peça (PDF ou Word)<input type=file id=arquivo accept=".pdf,.docx" required></label>
<label>Número do processo (CNJ) — vazio = extrair da peça<input id=cnj placeholder="0000000-00.0000.5.00.0000"></label>
<label>Tipo da peça<select id=tipo><option value="">Identificar pela peça (recomendado)<option value=inicial>Petição inicial<option value=recurso>Recurso<option value=decisao>Decisão (sentença/acórdão)</select></label>
<label>Natureza<select id=natureza><option value="">Identificar pela petição (recomendado)<option>Trabalhista<option>Cível<option>Empresarial</select></label>
<label>O escritório representa<select id=polo><option value=passivo>Réu / Reclamado (polo passivo)<option value=ativo>Autor / Reclamante (polo ativo)</select></label>
<label>Advogado responsável<select id=advogado><option value="">— pegar da assinatura da petição —</option>%%ADV%%</select></label>
<label id=lcontrato>Contrato de honorários (vazio = provisório)<input id=contrato></label>
<button>Ler a peça</button></form>
<div id=msg></div><form id=conf hidden><h3>Confira e corrija</h3><div id=campos></div><button>Confirmar</button></form>
<script>
const EQUIPE=%%EQUIPE_JSON%%,OPC=%%OPCOES_JSON%%;
let NAT_LIDA='';
const $=i=>document.getElementById(i),msg=(t,e)=>{$('msg').textContent=t;$('msg').className=e?'erro':''};
$('tipo').onchange=()=>{$('lcontrato').style.display=['recurso','decisao'].includes($('tipo').value)?'none':''};  /* contrato so' existe na inicial */
$('f').onsubmit=async ev=>{ev.preventDefault();msg('Lendo a peça…');$('conf').hidden=true;
 const a=$('arquivo').files[0],q=new URLSearchParams({cnj:$('cnj').value,natureza:$('natureza').value,tipo:$('tipo').value,polo:$('polo').value,advogado:$('advogado').value,contrato:$('contrato').value});
 const r=await fetch('extrair?'+q,{method:'POST',body:a,headers:{'X-Nome-Arquivo':encodeURIComponent(a.name)}}),j=await r.json();
 if(!r.ok)return msg(j.detail,1);msg('Confira: amarelo = não localizado ou a decidir; azul = extraído da petição (CNJ, advogado).');
 $('campos').innerHTML='';for(const[k,v]of Object.entries(j.campos)){const p=j.pendentes.includes(k),e=(j.extraidos||[]).includes(k),l=document.createElement('label');l.textContent=k+(e?' (extraído da petição)':'')+((j.dicas||{})[k]?' — DICA: '+j.dicas[k]:'');
  const i=document.createElement(k=='advogado'||OPC[k]?'select':String(v).length>80?'textarea':'input');
  if(k=='advogado'){i.innerHTML='<option value="">— escolha —</option>'+EQUIPE.map(n=>'<option>'+n+'</option>').join('')}
  if(OPC[k]){i.innerHTML='<option value="">— escolha —</option>'+OPC[k].map(n=>'<option>'+n+'</option>').join('')}   /* so' opcoes reais do Legal One */
  i.value=v;i.dataset.k=k;if(k=='natureza'){i.readOnly=true;i.title='Para mudar a natureza, escolha no seletor da primeira tela e envie a petição de novo';NAT_LIDA=v}if(p)i.className='pend';if(e)i.className='ext';l.append(i);
  if((j.evidencias||{})[k]){const d=document.createElement('small');d.className='evid';d.textContent='trecho da petição: «'+j.evidencias[k]+'»';l.append(d)}
  if((j.divergentes||[]).includes(k)){l.append(Object.assign(document.createElement('small'),{className:'evid',textContent:'as leituras divergiram neste campo: confira'}))}
  if((j.sem_evidencia||[]).includes(k)){i.classList.add('sem');l.append(Object.assign(document.createElement('small'),{className:'evid',textContent:'sem trecho no texto que confirme: confira'}))}
  $('campos').append(l)}
 const J=j.jurisprudencia;if(J){const d=document.createElement('div');d.className='evid';d.innerHTML='<b>Jurisprudência consultada</b> — '+J.base+':<ul>'+J.fontes.map(f=>'<li>'+f.pedido+' → '+f.id+' ('+f.titulo+'), '+(f.posicao=='favoravel'?'a favor do cliente':'contra o cliente')+': «'+f.trecho+'»</li>').join('')+'</ul>';$('campos').append(d)}
 $('conf').hidden=false};
$('conf').onsubmit=async ev=>{ev.preventDefault();const campos={};document.querySelectorAll('[data-k]').forEach(i=>campos[i.dataset.k]=i.value);
 const r=await fetch('confirmar',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({campos,natureza_lida:NAT_LIDA})}),j=await r.json();
 if(!r.ok)return msg(j.detail,1);
 msg(j.duplicado?'Esse processo já está na fila ou já foi cadastrado (pedido '+j.fila_id+'); nada foi enviado de novo.':j.reaberto?'Pedido '+j.fila_id+' reaberto com os dados corrigidos.':'Enviado para cadastro (pedido '+j.fila_id+').');acompanhar(j.fila_id)};  /* o formulario fica: se der erro, corrija e confirme de novo */
async function acompanhar(id){for(let n=0;n<120;n++){await new Promise(r=>setTimeout(r,5000));
 const r=await fetch('status/'+id),j=await r.json();if(!r.ok)return msg(j.detail,1);
 if(j.estado=='cadastrado')return msg('Cadastrado no Legal One (processo '+j.processo_id+'). A validação segue pelos cartões do Teams.');
 if(j.estado=='erro')return msg('Não cadastrou: '+j.erro,1);msg('Pedido '+id+': '+j.estado+'…')}}
</script>"""


@app.get("/", response_class=HTMLResponse)
def pagina(_usuario: dict = Depends(lg.exigir_usuario)):
    return (PAGINA.replace("%%ADV%%", "".join(f"<option>{html.escape(n)}</option>" for n in equipe.EQUIPE))
            .replace("%%EQUIPE_JSON%%", json.dumps(list(equipe.EQUIPE)).replace("<", "\\u003c"))
            .replace("%%OPCOES_JSON%%", json.dumps({k: OPCOES_DECISAO[k] for k in ("tipo_resultado", "resultado", "motivo_resultado")},
                                                    ensure_ascii=False).replace("<", "\\u003c")))
