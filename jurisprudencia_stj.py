"""Jurisprudencia do STJ para a pagina de conferencia (natureza Civel e Empresarial).

Fonte: API do Kangal na mesma VM (GET /v1/jurisprudencia/stj), que le os dados abertos OFICIAIS do STJ (sumulas, temas
repetitivos e espelhos de acordaos; a carga mensal e' do Kangal). Aqui so' viram CANDIDATOS: quem decide o que vale e'
jurisprudencia.analisar (o modelo escolhe e cita trecho literal; o codigo confere). Sem chave ou com o Kangal fora do ar:
nenhum candidato, e o padrao do escritorio continua valendo.
"""
from __future__ import annotations

import json
import logging
import os
import re

import requests

logger = logging.getLogger(__name__)

URL = os.getenv("KANGAL_JURIS_URL", "http://127.0.0.1:8010").rstrip("/")
KEY = os.getenv("KANGAL_JURIS_KEY", "")
CANDIDATOS = 8
TIMEOUT = 45
_CANCELADO = ("cancelad", "revogad")


def _vigente(situacao) -> bool:
    return not any(m in str(situacao or "").lower() for m in _CANCELADO)


def buscar(pedido: str, k: int = CANDIDATOS) -> list[dict]:
    """Sumulas vigentes, depois temas repetitivos com tese, depois acordaos; [{id, titulo, texto}]."""
    if not KEY:
        return []
    try:
        r = requests.get(f"{URL}/v1/jurisprudencia/stj", params={"busca": pedido, "limite": k},
                         headers={"x-api-key": KEY}, timeout=TIMEOUT)
        if r.status_code != 200:
            raise OSError(f"HTTP {r.status_code}")
        d = r.json()
    except (OSError, ValueError, requests.RequestException) as e:
        logger.warning("[JURISPRUDENCIA-STJ] indisponivel (%s)", type(e).__name__)
        return []
    out = [{"id": f"STJ-SUM-{s['sumula']}", "titulo": f"Súmula {s['sumula']}/STJ", "texto": s["enunciado"]}
           for s in d.get("sumulas", []) if _vigente(s.get("situacao")) and s.get("enunciado")]
    out += [{"id": f"STJ-TEMA-{t['tema']}", "titulo": f"Tema repetitivo {t['tema']}/STJ",
             "texto": f"{t.get('questao', '')} Tese: {t['tese']}".strip()}
            for t in d.get("temas", []) if _vigente(t.get("situacao")) and t.get("tese")]
    out += [{"id": f"STJ-{a['processo']}", "titulo": f"{a['processo']}, {a.get('orgao', '')}, {a.get('data_julgamento', '')}".strip(", "),
             "texto": a["ementa"]} for a in d.get("acordaos", []) if a.get("ementa")]
    return out[:k]


SYSTEM = ("Voce confere PEDIDOS de uma peticao civel/empresarial contra PRECEDENTES do STJ (sumulas, temas repetitivos e "
          "acordaos) oferecidos como candidatos. "
          'Devolva SOMENTE JSON: {"pedidos": [{"pedido": "nome igual ao da lista", "precedente": "ID de um candidato DESSE pedido", '
          '"favorece": "autor" ou "reu", "trecho": "copia LITERAL de uma frase do precedente"}]}. '
          "'favorece' = QUEM o precedente ampara naquele pedido, olhando os FATOS da peticao (nao quem pede). "
          "So' inclua o pedido se o candidato tratar mesmo do assunto E se aplicar aos fatos descritos; acordao e' caso concreto: "
          "so' use se os fatos forem analogos; use apenas candidatos listados; nunca cite de memoria. "
          "Sem candidato aplicavel, omita o pedido.")


SYSTEM_CONSULTA = ("Para cada PEDIDO de uma peticao civel/empresarial, escreva de 3 a 5 palavras-chave juridicas para buscar "
                   "jurisprudencia do STJ sobre ESSE pedido nos FATOS descritos (ex.: 'vicio produto consumidor dano moral'). "
                   "So' termos juridicos e substantivos; sem numeros nem nomes de pessoas. "
                   'Devolva SOMENTE JSON: {"consultas": {"nome do pedido": "palavras-chave"}}.')


def consultas(pedidos: list[dict], brain, texto: str) -> dict[str, str]:
    """Palavras-chave por pedido, a partir dos fatos (a busca so' pelo nome do pedido traz julgado de passagem).
    O que o modelo devolver e' so' texto de busca: curto, sem simbolos; qualquer falha cai no nome do pedido."""
    try:
        import peticao_arquivo as pa
        prompt = f"PETICAO (trecho):\n{texto[:4000]}\n\nPEDIDOS:\n" + "\n".join(f"- {p['pedido']}" for p in pedidos)
        bruto = brain.ask(prompt, system=SYSTEM_CONSULTA, **pa._modelo_sem_thinking(brain))
        d = json.loads(bruto[bruto.find("{"):bruto.rfind("}") + 1]).get("consultas")
    except Exception as e:  # noqa: BLE001
        logger.warning("[JURISPRUDENCIA-STJ] consulta por palavras-chave indisponivel (%s)", type(e).__name__)
        return {}
    out = {}
    for p in pedidos:
        q = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", str((d or {}).get(p["pedido"]) or ""))).strip()
        if 3 <= len(q) <= 80 and len(q.split()) <= 8:
            out[p["pedido"]] = q
    return out


import jurisprudencia as _jp  # noqa: E402  (no fim: jurisprudencia nao importa este modulo)

FONTE = _jp.Fonte("STJ", lambda pedido: buscar(pedido), SYSTEM, ("autor", "reu"), _jp.lado_civel,
                  lambda: "STJ, dados abertos oficiais (súmulas, temas repetitivos e acórdãos)", consultas)
