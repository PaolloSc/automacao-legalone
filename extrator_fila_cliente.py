"""Robo puxa pedidos da fila do Extrator (so conexao de saida; docs/fluxo_extrator_api.md).

Liga com EXTRATOR_FILA_URL (ex.: https://<vm>/extrator) e EXTRATOR_FILA_KEY.
puxar() devolve pedidos no mesmo formato de um e-mail do Copilot (dados_diretos);
baixar() informa o resultado. Erro de rede nunca derruba o robo: o pedido
continua na fila.
"""
from __future__ import annotations

import logging
import os

import requests

logger = logging.getLogger(__name__)


class FilaCliente:
    def __init__(self, url: str, chave: str):
        self.url = url.rstrip("/")
        self.h = {"X-Api-Key": chave}

    @classmethod
    def do_ambiente(cls):
        url, chave = os.getenv("EXTRATOR_FILA_URL"), os.getenv("EXTRATOR_FILA_KEY")
        return cls(url, chave) if url and chave else None

    def puxar(self, maximo: int = 5) -> list[dict]:
        itens = []
        for _ in range(maximo):
            try:
                r = requests.post(f"{self.url}/v1/fila/proximo", headers=self.h, timeout=30)
            except requests.RequestException as e:
                logger.warning(f"[FILA] sem conexao com a fila: {e}")
                break
            if r.status_code == 204:
                break
            if r.status_code != 200:
                logger.warning(f"[FILA] HTTP {r.status_code} ao puxar: {r.text[:200]}")
                break
            p = r.json()
            dados = p["dados"]
            itens.append({
                "subject": f"[FILA] pedido {p['id']} CNJ {dados.get('cnj', '?')}",
                "sender": "extrator-fila", "received_time": "", "body": "",
                "entry_id": f"fila-{p['id']}", "forms_link": None,
                "dados_diretos": dados, "fila_id": p["id"], "_fila_final": bool(p.get("final")),
            })
        return itens

    def baixar(self, email_data: dict) -> None:
        """Pedido sem '_ok' conta como erro (processar_email registra o motivo em '_erro')."""
        ok = email_data.get("_ok")
        corpo = ({"ok": True, "processo_id": ok.get("id")} if ok else
                 {"ok": False, "erro": email_data.get("_erro") or "falhou; ver log do robo",
                  "definitivo": bool(email_data.get("_definitivo"))})
        try:
            r = requests.post(f"{self.url}/v1/fila/{email_data['fila_id']}/baixa",
                              headers=self.h, json=corpo, timeout=30)
            if r.status_code != 200:
                logger.warning(f"[FILA] baixa do pedido {email_data['fila_id']}: HTTP {r.status_code}")
        except requests.RequestException as e:
            # sem baixa o pedido fica 'processando' e volta sozinho em 30 min
            logger.warning(f"[FILA] baixa falhou, o pedido volta sozinho: {e}")
