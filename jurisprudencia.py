"""Jurisprudencia trabalhista (TST) para probabilidade/grau da pagina de conferencia.

Fonte OFICIAL: 'Livro de Jurisprudencia' do TST (tst.jus.br), convertido por tools/gerar_jurisprudencia.py em
docs/jurisprudencia/tst_consolidada.json (so' sumulas/OJs VIGENTES: cancelada e item cancelado ficam de fora).
tools/atualizar_jurisprudencia.py (timer semanal na VM) baixa a edicao mais nova do site do TST; este modulo relê o
arquivo quando ele muda, entao a pagina acompanha a publicacao do TST sem reiniciar. O TST nao tem API de sumulas:
'ao vivo' aqui = tao atual quanto a ultima edicao que o TST publicou (a data aparece na tela). NAO pesquisa acordaos.
O modelo ESCOLHE entre candidatos que o codigo achou e CITA um trecho literal; o codigo so' aceita precedente que estava
entre os candidatos do pedido e trecho que existe no texto dele (nada de sumula de memoria).
"""
from __future__ import annotations

import json
import logging
import math
import re
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

logger = logging.getLogger(__name__)

ARQUIVO = Path(__file__).parent / "docs" / "jurisprudencia" / "tst_consolidada.json"
BASE: list[dict] = []
ATUALIZADO_EM = ""
_mtime = 0.0


def _carregar() -> None:
    """Le o arquivo na partida e de novo sempre que o atualizador o trocar."""
    global BASE, ATUALIZADO_EM, _mtime
    m = ARQUIVO.stat().st_mtime
    if m != _mtime:
        d = json.loads(ARQUIVO.read_text(encoding="utf-8"))
        BASE, _mtime = d["itens"], m
        ATUALIZADO_EM = "/".join(reversed(d["atualizado_em"].split("-")))   # 2025-09-26 -> 26/09/2025


_carregar()
CANDIDATOS = 8
MAX_TEXTO = 6000
MIN_TRECHO = 25
LADOS = ("reclamante", "reclamado")
_STOP = {"de", "da", "do", "das", "dos", "e", "em", "a", "o", "as", "os", "por", "para", "com", "sem", "ao", "aos", "no",
         "na", "nos", "nas", "ou", "um", "uma", "que", "se", "art", "clt", "valor", "reflexos", "reflexo", "pedido"}
_df: Counter | None = None


def _sem_acento(s) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(s or "")) if not unicodedata.combining(c)).lower()


def _tokens(s) -> set[str]:
    out = set()
    for t in re.findall(r"[a-z0-9]+", _sem_acento(s)):
        if len(t) > 2 and t not in _STOP:
            out.add(re.sub(r"(coes|cao|es|s)$", "", t) if len(t) > 4 else t.rstrip("s"))
    return out


def _recarregar_se_mudou() -> None:
    try:
        if ARQUIVO.stat().st_mtime != _mtime:
            _carregar()
    except OSError:
        pass   # sem o arquivo fica a base que ja estava na memoria


def _indice() -> Counter:
    global _df
    if _df is None or getattr(_indice, "base", None) is not BASE:
        _df = Counter(t for i in BASE for t in _tokens(i["titulo"] + " " + i["texto"]))
        _indice.base = BASE
    return _df


def buscar(consulta: str, k: int = CANDIDATOS) -> list[dict]:
    """Candidatos pelo vocabulario do pedido: titulo pesa mais; palavra rara vale mais (idf)."""
    df, n, q = _indice(), max(len(BASE), 1), _tokens(consulta)
    pontos = []
    for item in BASE:
        titulo, corpo = _tokens(item["titulo"]), _tokens(item["texto"])
        s = sum(math.log(1 + n / df[t]) * (3 if t in titulo else 1) for t in q if t in titulo or t in corpo)
        if s > 0:
            pontos.append((s, item))
    pontos.sort(key=lambda x: -x[0])
    return [i for _, i in pontos[:k]]


def _reais(txt) -> float:
    t = re.sub(r"[^\d.,]", "", str(txt or ""))
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t) if t else 0.0
    except ValueError:
        return 0.0


SYSTEM = ("Voce confere PEDIDOS de uma peticao trabalhista contra PRECEDENTES do TST (sumulas e OJs) oferecidos como candidatos. "
          'Devolva SOMENTE JSON: {"pedidos": [{"pedido": "nome igual ao da lista", "precedente": "ID de um candidato DESSE pedido", '
          '"favorece": "reclamante" ou "reclamado", "trecho": "copia LITERAL de uma frase do precedente"}]}. '
          "'favorece' = QUEM o precedente ampara naquele pedido, olhando os FATOS da peticao (nao quem pede). "
          "So' inclua o pedido se um candidato tratar mesmo do assunto E se aplicar aos fatos descritos; use apenas candidatos "
          "listados; nunca cite de memoria. Sem candidato aplicavel, omita o pedido.")


def _prompt(pedidos: list[dict], cands: dict[str, list[dict]], texto: str) -> str:
    blocos = []
    for p in pedidos:
        linhas = [f"- {c['id']} ({c['titulo']}): {c['texto'][:700]}" for c in cands[p["pedido"]]]
        blocos.append(f"PEDIDO: {p['pedido']}" + (f"\nVALOR PEDIDO: {p['valor']}" if p.get("valor") else "") + "\nCANDIDATOS:\n" + "\n".join(linhas))
    return (f"PETICAO (trecho):\n{texto[:MAX_TEXTO]}\n\n" if texto else "") + "\n\n".join(blocos)


ATIVOS = {"reclamante", "autor", "requerente", "exequente"}


class Fonte:
    """De onde vem os candidatos: busca(pedido)->[{id,titulo,texto}], o prompt, os lados e o nome do orgao."""
    def __init__(self, orgao, busca, system, lados, lado_cliente, base, consultas=None):
        self.orgao, self.busca, self.system, self.lados, self.lado_cliente, self.base = orgao, busca, system, lados, lado_cliente, base
        self.consultas = consultas   # opcional: (pedidos, brain, texto) -> {pedido: palavras-chave}


def _fonte_tst() -> Fonte:
    return Fonte("TST", buscar, SYSTEM, LADOS, lambda polo: polo.lower(), lambda: f"Livro de Jurisprudência do TST, edição de {ATUALIZADO_EM}")


def lado_civel(polo: str) -> str:
    return "autor" if polo.lower() in ATIVOS else "reu"


def analisar(pedidos: list[dict], polo: str, brain, texto: str = "", fonte: Fonte | None = None) -> dict | None:
    """{probabilidade, grau_probabilidade, fontes:[{pedido,id,titulo,posicao,trecho}], orgao, base} ou None (sem base verificada)."""
    _recarregar_se_mudou()
    fonte = fonte or _fonte_tst()
    consultas = fonte.consultas(pedidos, brain, texto) if fonte.consultas else {}
    with ThreadPoolExecutor(4) as ex:   # o STJ e' consulta de rede (ate' ~20s a frio): em paralelo
        cands = dict(zip((p["pedido"] for p in pedidos),
                         ex.map(lambda p: fonte.busca(consultas.get(p["pedido"]) or p["pedido"]), pedidos)))
    com_cand = [p for p in pedidos if cands[p["pedido"]]]
    if not com_cand:
        return None
    try:
        import peticao_arquivo as pa
        bruto = brain.ask(_prompt(com_cand, cands, texto), system=fonte.system, **pa._modelo_sem_thinking(brain))
        itens = json.loads(bruto[bruto.find("{"):bruto.rfind("}") + 1]).get("pedidos")
        if not isinstance(itens, list):
            raise TypeError("pedidos nao e lista")
    except Exception as e:  # noqa: BLE001 - sem jurisprudencia o padrao do escritorio continua valendo
        logger.warning("[JURISPRUDENCIA] indisponivel (%s)", type(e).__name__)
        return None
    por_nome = {_sem_acento(p["pedido"]): p for p in com_cand}
    sem_parenteses = lambda n: re.sub(r"\s*\([^)]*\)\s*$", "", _sem_acento(n))   # o modelo as vezes devolve "Nome (R$ ...)"
    fontes, vistos = [], set()
    for it in itens:
        if not isinstance(it, dict):
            continue
        ped = por_nome.get(sem_parenteses(it.get("pedido")))
        prec = next((c for c in cands[ped["pedido"]] if c["id"] == it.get("precedente")), None) if ped else None
        trecho = re.sub(r"\s+", " ", str(it.get("trecho") or "")).strip()
        if (not prec or it.get("favorece") not in fonte.lados or len(trecho) < MIN_TRECHO
                or _sem_acento(trecho) not in re.sub(r"\s+", " ", _sem_acento(prec["texto"]))
                or ped["pedido"] in vistos):
            continue
        vistos.add(ped["pedido"])
        fontes.append({"pedido": ped["pedido"], "id": prec["id"], "titulo": prec["titulo"], "posicao": "favoravel" if it["favorece"] == fonte.lado_cliente(polo) else "contraria",
                       "trecho": trecho, "peso": _reais(ped.get("valor")) or 1.0, "com_valor": bool(_reais(ped.get("valor")))})
    if not fontes:
        return None
    # so' pedido com valor decide o veredito (justica gratuita, honorarios etc. nao pesam); sem nenhum valor, todos pesam igual
    ha_valor = any(_reais(p.get("valor")) for p in pedidos)
    fontes_v = [f for f in fontes if f["com_valor"]] if ha_valor else fontes
    if not fontes_v:   # so' pedido sem valor (ex.: justica gratuita) citou precedente: nao decide nada
        return None
    favor = sum(f["peso"] for f in fontes_v if f["posicao"] == "favoravel")
    contra = sum(f["peso"] for f in fontes_v if f["posicao"] == "contraria")
    maior = max(fontes_v, key=lambda f: f["peso"])
    resultado = {"orgao": fonte.orgao, "base": fonte.base(), "grau_probabilidade": "Provável" if maior["posicao"] == "favoravel" else "Remota",
                 "fontes": [{k: v for k, v in f.items() if k not in ("peso", "com_valor")} for f in fontes]}
    if favor != contra:
        resultado["probabilidade"] = "Êxito" if favor > contra else "Perda"
    return resultado
