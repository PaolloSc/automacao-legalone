"""Evidencia por campo: o modelo cita o trecho da peca que sustenta cada valor; o CODIGO confere.

Um trecho so' vale se (1) existe LITERALMENTE no texto (ignorando caixa, acento, pontuacao e espaco) e
(2) sustenta o valor (os nomes/numeros do valor aparecem nele). Isso pega invencao em qualquer campo (ex.: o
advogado de uma tabela que nao esta na peca) e mostra ao advogado de onde veio cada dado.
Usa a saida estruturada do LangChain quando o brain a oferece (formato garantido por tool-calling); senao, JSON puro.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

CAMPOS = ("cnj", "cliente", "contrario", "outros_envolvidos", "advogado", "valor_causa", "cidade_comarca")
NUMERICOS = ("cnj", "valor_causa")
MAX_TEXTO = 150_000
MIN_TRECHO = 8     # caracteres normalizados: "em face" nao prova nada

SYSTEM = ("Voce confere dados extraidos de uma peca juridica. Para cada campo, copie LITERALMENTE do TEXTO o trecho "
          "(ate ~200 caracteres) que sustenta o valor informado. Nunca parafraseie, resuma ou junte trechos distantes. "
          "Se nao houver trecho que sustente o valor, devolva o trecho vazio.")


class Evidencia(BaseModel):
    campo: str
    trecho: str = ""


class Evidencias(BaseModel):
    itens: list[Evidencia] = Field(default_factory=list)


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", str(t or "").lower()).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", t)).strip()


def _tokens(t: str) -> list[str]:
    return [p for p in _norm(t).split() if len(p) > 2]


def suportado(campo: str, valor: str, trecho: str) -> bool:
    """O trecho contem o que o valor afirma? (numero: mesmos digitos; nome/lugar: a maioria das palavras)"""
    if campo in NUMERICOS:
        d = re.sub(r"\D", "", str(valor or ""))
        return len(d) >= 3 and d in re.sub(r"\D", "", str(trecho or ""))
    toks = _tokens(valor)
    if not toks:
        return False
    alvo = _norm(trecho)
    achadas = sum(1 for p in toks if p in alvo.split())
    if campo == "advogado":   # o valor e' o nome cadastrado (completo); a peca assina com nome mais curto: 2 palavras bastam
        return achadas >= min(len(toks), 2)
    return achadas >= min(len(toks), 2) and achadas / len(toks) >= 0.6


def _perguntar(brain, texto: str, valores: dict) -> list[Evidencia] | None:
    pedido = json.dumps(valores, ensure_ascii=False)
    prompt = (f"Para cada campo, copie LITERALMENTE do TEXTO o trecho que sustenta o valor (vazio se nao houver).\n\n"
              f"CAMPOS E VALORES A SUSTENTAR:\n{pedido}\n\nTEXTO:\n{texto[:MAX_TEXTO]}")
    modelo = None
    try:  # saida estruturada do LangChain: o formato vem garantido; qualquer problema cai no JSON puro
        modelo = brain._chat_model_langchain() if hasattr(brain, "_chat_model_langchain") else None
        if modelo is not None:
            r = modelo.with_structured_output(Evidencias).invoke(
                [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}])
            return list(r.itens)
    except Exception as e:  # ImportError, API, validacao...
        logger.warning("[EVIDENCIA] saida estruturada falhou (%s); usando JSON puro", type(e).__name__)
    try:
        import peticao_arquivo as pa
        bruto = brain.ask(prompt + '\n\nResponda SOMENTE com JSON: {"itens": [{"campo": "...", "trecho": "..."}]}',
                          system=SYSTEM, **pa._modelo_sem_thinking(brain))
        return list(Evidencias.model_validate_json(bruto[bruto.find("{"):bruto.rfind("}") + 1]).itens)
    except Exception as e:
        logger.warning("[EVIDENCIA] passo de evidencia indisponivel (%s)", type(e).__name__)
        return None


def coletar(texto: str, valores: dict, brain) -> dict | None:
    """{campo: trecho literal verificado}. None = o passo falhou (nao se sabe nada); {} = nada foi sustentado."""
    valores = {k: v for k, v in valores.items() if k in CAMPOS and str(v or "").strip()}
    if not valores:
        return {}
    itens = _perguntar(brain, texto, valores)
    if itens is None:
        return None
    alvo, achados = _norm(texto), {}
    for it in itens:
        if it.campo in valores and len(_norm(it.trecho)) >= MIN_TRECHO and _norm(it.trecho) in alvo \
                and suportado(it.campo, valores[it.campo], it.trecho):
            achados.setdefault(it.campo, it.trecho.strip())
    return achados
