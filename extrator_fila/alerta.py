"""Alerta de pedido parado (rodar a cada 5 min por timer na VM).

Avisa uma vez por pedido que esta pendente (PC desligado?) ou em erro sem mais
tentativas ha mais de LIMITE_MIN. Destino: ALERTA_URL (fluxo HTTP do Power
Automate que manda e-mail) e ALERTA_PARA; sem ALERTA_URL so escreve no log.
"""
from __future__ import annotations

import os
import sys
import time

import requests

from extrator_fila.api import MAX_TENTATIVAS, _db

LIMITE_MIN = int(os.environ.get("ALERTA_LIMITE_MIN", "30"))


def parados(con, agora: int | None = None):
    agora = agora or int(time.time())
    return con.execute(
        "SELECT id,cnj,status,erro FROM pedidos WHERE alertado_em IS NULL"
        " AND atualizado_em<? AND (status='pendente'"
        "  OR (status='erro' AND tentativas>=?) OR status='processando')",
        (agora - LIMITE_MIN * 60, MAX_TENTATIVAS)).fetchall()


def main() -> int:
    con = _db()
    url = os.environ.get("ALERTA_URL")
    for p in parados(con):
        texto = (f"Pedido {p['id']} (CNJ {p['cnj']}) parado ha mais de {LIMITE_MIN} min: {p['status']}"
                 + (f" - {p['erro']}" if p["erro"] else "")
                 + ". Se estiver pendente, confira se o PC do robo esta ligado.")
        print(texto, flush=True)
        if url:
            r = requests.post(url, json={"para": os.environ.get("ALERTA_PARA", ""),
                                         "assunto": "LegalOne: pedido parado",
                                         "corpo_html": f"<p>{texto}</p>"},
                              timeout=30)
            if r.status_code >= 300:
                print(f"alerta falhou HTTP {r.status_code}", file=sys.stderr)
                continue  # tenta de novo no proximo ciclo
        con.execute("UPDATE pedidos SET alertado_em=? WHERE id=?", (int(time.time()), p["id"]))
        con.commit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
