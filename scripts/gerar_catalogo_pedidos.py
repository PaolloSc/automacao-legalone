"""Gera docs/copilot/catalogo_pedidos.md (Conhecimento do agente do Copilot) a partir
da API: nomes exatos de pedido por natureza, mais as regras de vara/citacao/responsabilidade.
Uso: python scripts/gerar_catalogo_pedidos.py  (depois re-subir o .md no Copilot Studio)."""
import collections
import os
import sys

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
from dotenv import load_dotenv

load_dotenv(os.path.join(RAIZ, ".env"))
from legalone_api_cadastro import STATIC_MAP
from legalone_api_client import LegalOneApiClient
from legalone_field_resolver import FieldResolver

r = FieldResolver(LegalOneApiClient.from_env(), STATIC_MAP)
naturezas = {n["id"]: n["name"] for n in r._todas_as_paginas("LitigationNatures")}
por_nat = collections.defaultdict(set)
for p in r._todas_as_paginas("litigationclaimtypename", {"$expand": "linksNature"}):
    for link in p.get("linksNature") or []:
        por_nat[(link.get("nature") or {}).get("id")].add(p["description"].strip())

linhas = [
    "# Catálogo de pedidos do Legal One (e regras de vara, citação e responsabilidade)",
    "",
    "Gerado da API do Legal One por scripts/gerar_catalogo_pedidos.py. O Legal One só aceita",
    "pedidos com o NOME EXATO abaixo, da natureza do processo.",
    "",
    "- `pedidos`: nomes exatos desta lista, separados por `;`. Cada pedido da petição vira o",
    "  nome mais próximo da lista (ex.: \"condenar ao pagamento de horas extras\" -> Horas Extras).",
    "  Nunca invente nome; sem correspondente, deixe de fora e cite em `descricao_pedidos`.",
    "- `vara`: como na capa, `Nª <tipo>` (ex.: `46ª Vara do Trabalho`, `2ª Vara Cível`).",
    "- `data_citacao`: DD/MM/AAAA, só se constar nos autos.",
    "- `responsabilidade`: Direta, Subsidiária ou Solidária (do cliente).",
    "",
]
for nid in sorted(por_nat, key=lambda i: -len(por_nat[i])):
    if nid in naturezas:
        # Um pedido por linha, com a natureza: a busca do Copilot le o arquivo em
        # trechos, e uma linha com 257 nomes so voltava pela metade (03/12/2026).
        nat = naturezas[nid]
        linhas += [f"## Pedidos {nat}", ""] + [f"- {nat}: {p}" for p in sorted(por_nat[nid], key=str.lower)] + [""]
destino = os.path.join(RAIZ, "docs", "copilot", "catalogo_pedidos.md")
open(destino, "w", encoding="utf-8").write("\n".join(linhas))
print(destino, sum(len(v) for v in por_nat.values()), "pedidos")
