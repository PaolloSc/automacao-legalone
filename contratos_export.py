"""Envia a lista de contratos de honorario do Legal One para a VM, a cada ciclo do robo.

O lookup da tela so responde com a sessao do robo (a API oficial nao lista contratos:
/services cobre so um terco). O agente do Copilot consulta a lista na VM por cliente e o
advogado ESCOLHE o contrato; o robo continua conferindo ao vivo no cadastro
(legalone_http_cadastro.escolher_contrato), entao lista velha nunca liga o contrato errado.
Ativa so com PETICAO_URL e PETICAO_API_KEY no .env.
"""
from __future__ import annotations

import logging
import os
import time

import requests

from legalone_http_cadastro import LOOKUP_CONTRATO

logger = logging.getLogger("CONTRATOS_EXPORT")
TAMANHO_PAGINA = 200  # pageSize do lookup
MAX_PAGINAS = 50      # trava contra laco infinito (10 mil contratos)
_ultima = 0.0


def coletar(buscar) -> list[dict]:
    """`buscar(pagina)` -> {"Count": total, "Rows": [...]} (pagina comeca em 1; achado pelo
    reverse-api-engineer em 03/12/2026: o lookup traz o total em Count e pagina por pageIndex).
    Se nao fechar o total, levanta: lista incompleta nao substitui a boa na VM."""
    vistos, lidos, total = {}, 0, 0
    for pagina in range(1, MAX_PAGINAS + 1):
        r = buscar(pagina)
        linhas, total = r.get("Rows") or [], int(r.get("Count") or 0)
        lidos += len(linhas)
        for l in linhas:
            if str(l.get("Value", "")).startswith("Hon - "):
                vistos[l.get("Id") or l["Value"]] = {
                    "numero": l["Value"], "contratante_id": str(l.get("ContratanteId") or ""),
                    "contratante": l.get("ContratanteText") or "", "descricao": l.get("Descricao") or "",
                    "situacao": l.get("SituacaoText") or ""}
        if lidos >= total or not linhas:
            break
    if not vistos:
        raise RuntimeError("nenhum contrato encontrado: lookup mudou ou sessao invalida")
    if lidos < total:
        raise RuntimeError(f"lista incompleta ({lidos} de {total}): nao envio")
    return list(vistos.values())


def enviar(contratos: list[dict]) -> int:
    r = requests.post(os.environ["PETICAO_URL"].rstrip("/") + "/v1/contratos", json={"contratos": contratos},
                      headers={"X-API-Key": os.environ["PETICAO_API_KEY"].strip()}, timeout=30)
    r.raise_for_status()
    return r.json()["recebidos"]


def exportar_se_vencido(obter_pagina, agora=time.time) -> bool:
    """Chamar a cada ciclo. So age se configurado e se passaram CONTRATOS_EXPORT_MIN minutos
    (padrao 15). Nunca levanta: falha aqui nao pode derrubar o ciclo de e-mails."""
    global _ultima
    if not (os.getenv("PETICAO_URL") and os.getenv("PETICAO_API_KEY")):
        return False
    if agora() - _ultima < float(os.getenv("CONTRATOS_EXPORT_MIN", "15")) * 60:
        return False
    try:
        page = obter_pagina()
        if page is None:  # sem sessao logada nao ha tentativa: o relogio nao corre
            return False
        _ultima = agora()  # mesmo se falhar: tenta de novo so no proximo intervalo

        def buscar(pagina):
            params = {"term": "", "pageSize": str(TAMANHO_PAGINA)}
            if pagina >= 2:
                params["pageIndex"] = str(pagina)
            r = page.context.request.get(LOOKUP_CONTRATO, params=params,
                                         headers={"X-Requested-With": "XMLHttpRequest"})
            if not r.ok or "json" not in r.headers.get("content-type", ""):
                raise RuntimeError(f"lookup HTTP {r.status} (sessao caiu?)")
            return r.json() or {}

        n = enviar(coletar(buscar))
        logger.info("[CONTRATOS] %d contratos enviados para a VM", n)
        return True
    except Exception as e:
        logger.warning("[CONTRATOS] exportacao falhou, tenta no proximo intervalo: %s", e)
        return False
