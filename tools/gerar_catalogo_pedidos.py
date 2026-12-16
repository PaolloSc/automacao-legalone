"""Retrato do catalogo de pedidos do Legal One por natureza -> catalogo_pedidos_<slug>.json (so' leitura na API).

Uso: python tools/gerar_catalogo_pedidos.py <id da natureza> <slug>      ex.: 2 civel | 10 empresarial | 6 trabalhista
Gere de novo quando a equipe mudar o catalogo."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dotenv import load_dotenv  # noqa: E402

from legalone_api_client import LegalOneApiClient  # noqa: E402


def baixar(client, natureza_id: int, pagina: int = 30) -> list[str]:
    nomes, skip = set(), 0
    while True:
        r = client.get_json("litigationclaimtypename", {"$expand": "linksNature", "$top": pagina, "$skip": skip}) or {}
        itens = r.get("value") or []
        for it in itens:
            if any((l.get("nature") or {}).get("id") == natureza_id for l in it.get("linksNature") or []):
                nomes.add((it.get("description") or "").strip())
        if len(itens) < pagina:
            return sorted(n for n in nomes if n)
        skip += pagina


if __name__ == "__main__":
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    nid, slug = int(sys.argv[1]), sys.argv[2]
    c = LegalOneApiClient.from_env()
    nat = next((x.get("description") or x.get("name")) for x in c.get_json("litigationnatures", {"$top": 30})["value"] if x["id"] == nid)
    nomes = baixar(c, nid)
    destino = Path(__file__).resolve().parent.parent / f"catalogo_pedidos_{slug}.json"
    destino.write_text(json.dumps({"natureza": nat, "natureza_id": nid, "pedidos": nomes}, ensure_ascii=False, indent=0), encoding="utf-8")
    print(nat, len(nomes), "pedidos ->", destino.name)
