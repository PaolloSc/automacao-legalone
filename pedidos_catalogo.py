"""Pedidos da peticao -> nomes do catalogo do Legal One (por natureza: Trabalhista, Civel, Empresarial).

A API so' aceita pedido que exista em /litigationclaimtypename (por natureza): "a) horas extras (R$ 10.000,00)"
nunca casa. O modelo escolhe nomes do catalogo e o CODIGO so' aceita nome que exista nele (grafia do catalogo).
catalogo_pedidos_<natureza>.json e' um retrato da API (GET /litigationclaimtypename?$expand=linksNature); gere de novo
com tools/gerar_catalogo_pedidos.py quando a equipe mudar o catalogo.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from pathlib import Path

logger = logging.getLogger(__name__)

CATALOGO: list[str] = json.loads((Path(__file__).with_name("catalogo_pedidos_trabalhista.json")).read_text(encoding="utf-8"))["pedidos"]
MAX_TEXTO = 60_000

SYSTEM = ("Voce casa os PEDIDOS de uma peticao com o CATALOGO DE PEDIDOS do sistema. Devolva SOMENTE JSON: "
          '{"pedidos": [{"nome": "nome do catalogo", "valor": "R$ 0,00"}, ...]}. O nome deve ser copiado EXATAMENTE de uma linha '
          "do catalogo. O valor e' o que a peca pede para aquele pedido, em reais; se a peca nao disser (ou o pedido nao for "
          "de pagamento, como justica gratuita), deixe o valor vazio. Se um mesmo valor cobre dois itens do catalogo, repita-o "
          "nos dois. Escolha o item mais especifico que cobre cada pedido (ex.: 'horas extras e reflexos' e nao 'Horas Extras', "
          "se a peca pede os reflexos). Inclua so' o que a peca realmente pede; nao invente e nao repita. "
          "Se nenhum item servir, devolva a lista vazia.")


def _chave(t) -> str:
    t = unicodedata.normalize("NFKD", str(t or "").lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


_POR_CHAVE = {_chave(n): n for n in CATALOGO}
_ARQUIVOS = {"trabalhista": "trabalhista", "civel": "civel", "empresarial": "empresarial"}
_cache: dict[str, tuple[list[str], dict[str, str]] | None] = {}


def catalogo(natureza: str = "Trabalhista"):
    """(nomes, por_chave) da natureza, ou None se nao ha catalogo gerado para ela."""
    k = _chave(natureza)
    if k == "trabalhista":
        return CATALOGO, _POR_CHAVE
    if k not in _cache:
        arq = Path(__file__).with_name(f"catalogo_pedidos_{_ARQUIVOS[k]}.json") if k in _ARQUIVOS else None
        if arq and arq.exists():
            nomes = json.loads(arq.read_text(encoding="utf-8"))["pedidos"]
            _cache[k] = (nomes, {_chave(n): n for n in nomes})
        else:
            _cache[k] = None
    return _cache[k]


def _reais(txt) -> float | None:
    t = re.sub(r"[^\d.,]", "", str(txt or ""))
    if not t:
        return None
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif not re.fullmatch(r"\d+\.\d{1,2}", t):
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def _valores_da_peca(texto: str) -> set:
    """Todo numero que aparece na peca: o valor de um pedido so' vale se estiver aqui."""
    achados = set()
    for m in re.finditer(r"\d{1,3}(?:\.\d{3})*(?:,\d{2})?|\d+(?:,\d{2})?", texto or ""):
        v = _reais(m.group(0))
        if v:
            achados.add(v)
    return achados


def _formata(v: float) -> str:
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def como_texto(pedidos: list) -> str:
    """Campo `pedidos` da tela e da fila: 'Nome | R$ 10.000,00; Outro' (o cadastro le' esse formato)."""
    return "; ".join(f"{p['pedido']} | {p['valor']}" if p.get("valor") else p["pedido"] for p in pedidos)


def escolher(texto: str, brain, natureza: str = "Trabalhista") -> list | None:
    """[{pedido, valor}]: nome na grafia do catalogo (ordem do modelo, sem repetir); valor so' se estiver na peca
    ('R$ 10.000,00'), senao vazio. None = o passo falhou."""
    if not (texto or "").strip():
        return []
    cat = catalogo(natureza)
    if cat is None:
        return None
    nomes_cat, por_chave = cat
    linhas = "\n".join(nomes_cat)
    prompt = f"CATALOGO DE PEDIDOS:\n{linhas}\n\nPECA:\n{texto[:MAX_TEXTO]}"
    try:
        import peticao_arquivo as pa
        bruto = brain.ask(prompt, system=SYSTEM, **pa._modelo_sem_thinking(brain))
        itens = json.loads(bruto[bruto.find("{"):bruto.rfind("}") + 1]).get("pedidos")
        if not isinstance(itens, list):
            raise TypeError("pedidos nao e lista")
    except Exception as e:  # noqa: BLE001 - qualquer falha deixa o que foi extraido
        logger.warning("[PEDIDOS] catalogo indisponivel (%s)", type(e).__name__)
        return None
    existentes, achados = _valores_da_peca(texto), []
    for it in itens:
        nome, valor = (it.get("nome") or it.get("pedido"), it.get("valor")) if isinstance(it, dict) else (it, "")
        oficial = por_chave.get(_chave(nome)) if isinstance(nome, str) else None
        if not oficial or any(a["pedido"] == oficial for a in achados):
            continue
        v = _reais(valor)
        achados.append({"pedido": oficial, "valor": _formata(v) if v and v in existentes else ""})
    return achados
