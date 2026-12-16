"""Pedidos da peticao -> nomes do catalogo trabalhista do Legal One.

A API so' aceita pedido que exista em /litigationclaimtypename (por natureza): "a) horas extras (R$ 10.000,00)"
nunca casa. O modelo escolhe nomes do catalogo e o CODIGO so' aceita nome que exista nele (grafia do catalogo).
catalogo_pedidos_trabalhista.json e' um retrato da API (GET /litigationclaimtypename?$expand=linksNature,
natureza Trabalhista); gere de novo quando a equipe mudar o catalogo.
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

SYSTEM = ("Voce casa os PEDIDOS de uma peticao trabalhista com o CATALOGO DE PEDIDOS do sistema. Devolva SOMENTE JSON: "
          '{"pedidos": ["nome do catalogo", ...]}. Cada nome deve ser copiado EXATAMENTE de uma linha do catalogo. '
          "Escolha o item mais especifico que cobre cada pedido (ex.: 'horas extras e reflexos' e nao 'Horas Extras', se a "
          "peca pede os reflexos). Inclua so' o que a peca realmente pede; nao invente e nao repita. "
          "Se nenhum item servir, devolva a lista vazia.")


def _chave(t) -> str:
    t = unicodedata.normalize("NFKD", str(t or "").lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


_POR_CHAVE = {_chave(n): n for n in CATALOGO}


def escolher(texto: str, brain) -> list[str] | None:
    """Nomes do catalogo (grafia do catalogo, na ordem do modelo, sem repetir). None = o passo falhou."""
    if not (texto or "").strip():
        return []
    linhas = "\n".join(CATALOGO)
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
    achados = []
    for nome in itens:
        oficial = _POR_CHAVE.get(_chave(nome)) if isinstance(nome, str) else None
        if oficial and oficial not in achados:
            achados.append(oficial)
    return achados
