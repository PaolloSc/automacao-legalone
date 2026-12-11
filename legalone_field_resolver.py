"""Resolve nome -> ID dos campos por ID do LegalOne.

Estratégia: mapa estático do escritório (rápido) -> GET na system table
(com cache em memória) -> None se não encontrar. Match normalizado
(sem acento, case-insensitive).
"""
from __future__ import annotations

import difflib
import logging
import re
import unicodedata
from typing import Any, Optional

logger = logging.getLogger("LEGALONE_API")


_PATHS = {
    "natureza": "LitigationNatures",
    "posicao": "LitigationParticipantPositions",
    "tipo_acao": "LitigationActionAppealProceduralIssuetypes",
    "area": "Areas",
    "status": "LitigationStatus",
    "fase": "LitigationPhases",
    "tribunal": "LitigationCourts",
    "comarca": "LitigationJurisdictions",
}


def _normalize(value: Any) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _sem_conectivos(value: Any) -> str:
    palavras = ("artigo" if w == "art" else w for w in _normalize(value).split())
    return " ".join(w for w in palavras if w not in ("de", "da", "do", "das", "dos", "e"))


def _only_digits(value: Any) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _mascarar_documento(digits: str) -> str:
    """CPF (11 digitos) ou CNPJ (14) formatado — Contacts guarda
    `identificationNumber` assim, nao em digitos puros (confirmado ao vivo:
    filtro por digitos retorna vazio, so o valor com pontuacao bate)."""
    if len(digits) == 11:
        return f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"
    if len(digits) == 14:
        return f"{digits[:2]}.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-{digits[12:]}"
    return digits


class FieldResolver:
    def __init__(self, client, static_map: Optional[dict] = None):
        self.client = client
        self.static_map = static_map or {}
        self._cache: dict[str, list[dict]] = {}
        self._lookup_cache: dict[str, Optional[int]] = {}

    def _resolve_table(self, kind: str, name: Any) -> Optional[int]:
        key = _normalize(name)
        if not key:
            return None

        static_values = self.static_map.get(kind, {})
        static_hit = static_values.get(key)
        if static_hit is not None:
            return static_hit

        path = _PATHS[kind]
        if path not in self._cache:
            rows = self._todas_as_paginas(path)
            if rows is None:  # falha da API: nao cacheia (um 429 viraria "nao encontrado" ate reiniciar)
                return None
            self._cache[path] = rows

        for row in self._cache[path]:
            row_name = row.get("name") or row.get("description") or row.get("title")
            if _normalize(row_name) == key:
                return row.get("id")

        logger.warning("[RESOLVE] %s nao encontrado: %s", kind, name)
        return None

    def _todas_as_paginas(self, path: str, base: Optional[dict] = None) -> Optional[list[dict]]:
        """A API pagina de 30 em 30 (@odata.nextLink). Ler so a 1a pagina
        deixava 'Ação Ordinária' (66) e o TJMG (170) de fora (03/12/2026).
        None = a API falhou (get_json devolve {} sem a chave 'value'): lista incompleta."""
        rows: list[dict] = []
        params = dict(base) if base else None
        for _ in range(100):  # teto: 3000 linhas
            data = self.client.get_json(path, params) if params else self.client.get_json(path)
            if isinstance(data, dict) and "value" not in data:
                return None
            pagina = data.get("value", data) if isinstance(data, dict) else data
            if not isinstance(pagina, list) or not pagina:
                break
            rows += pagina
            if not (isinstance(data, dict) and data.get("@odata.nextLink")):
                break
            params = {**(base or {}), "$skip": len(rows)}
        return rows

    def resolve_filtrado(self, path: str, filtro: str) -> Optional[dict]:
        """Primeira linha de `path` que casa com o $filter OData (cacheado).
        Para tabelas grandes (Cities, LitigationJurisdictions, LitigationCourts)."""
        chave = f"{path}?{filtro}"
        if chave not in self._lookup_cache:
            data = self.client.get_json(path, {"$filter": filtro, "$top": 1})
            if not (isinstance(data, dict) and "value" in data):
                return None  # falha da API: nao cacheia
            rows = data.get("value")
            self._lookup_cache[chave] = rows[0] if rows else None
            if not rows:
                logger.warning("[RESOLVE] %s sem resultado para: %s", path, filtro)
        return self._lookup_cache[chave]

    def resolve_natureza(self, name: Any) -> Optional[int]:
        return self._resolve_table("natureza", name)

    def resolve_posicao(self, name: Any) -> Optional[int]:
        return self._resolve_table("posicao", name)

    def resolve_tipo_acao(self, name: Any) -> Optional[int]:
        return self._resolve_table("tipo_acao", name)

    def resolve_area(self, name: Any) -> Optional[int]:
        return self._resolve_table("area", name)

    def resolve_status(self, name: Any) -> Optional[int]:
        return self._resolve_table("status", name)

    def resolve_fase(self, name: Any) -> Optional[int]:
        return self._resolve_table("fase", name)

    def resolve_tribunal(self, name: Any) -> Optional[int]:
        return self._resolve_table("tribunal", name)

    def resolve_comarca(self, name: Any) -> Optional[int]:
        return self._resolve_table("comarca", name)

    def resolve_contact_id(self, document: Any) -> Optional[int]:
        digits = _only_digits(document)
        if not digits:
            return None
        if digits in self._lookup_cache:
            return self._lookup_cache[digits]

        mascarado = _mascarar_documento(digits)
        params = {"$filter": f"identificationNumber eq '{mascarado}'"}
        data = self.client.get_json("Contacts", params=params)
        rows = data.get("value", data) if isinstance(data, dict) else data
        contact_id = None
        if isinstance(rows, list):
            for row in rows:
                candidates = (
                    row.get("identificationNumber"),
                    row.get("documentNumber"),
                    row.get("document"),
                    row.get("cpf"),
                    row.get("cnpj"),
                    row.get("taxId"),
                )
                if any(_only_digits(candidate) == digits for candidate in candidates):
                    contact_id = row.get("id") or row.get("contactId")
                    break
            if contact_id is None and len(rows) == 1:
                contact_id = rows[0].get("id") or rows[0].get("contactId")

        self._lookup_cache[digits] = contact_id
        if contact_id is None:
            logger.warning("[RESOLVE] contato nao encontrado para documento: %s", digits)
        return contact_id

    def resolve_contact_by_name(self, name: Any) -> Optional[int]:
        """Fallback quando nao ha CPF/CNPJ: casa nome exato (normalizado) via Contacts.

        O nome pode vir com um sufixo de papel entre parenteses (ex.: "Fulano
        (Reclamante)", como o Forms manda em "Contrario principal") — isso
        nunca bate com o nome cadastrado no LegalOne, entao o sufixo e
        descartado antes de filtrar/comparar.
        """
        nome_limpo = re.sub(r"\s*\([^)]*\)\s*$", "", str(name or "")).strip()
        key = _normalize(nome_limpo)
        if not key:
            return None
        cache_key = f"name:{key}"
        if cache_key in self._lookup_cache:
            return self._lookup_cache[cache_key]

        filtro = nome_limpo.replace("'", "''")
        params = {"$filter": f"contains(name,'{filtro}')"}
        data = self.client.get_json("Contacts", params=params)
        rows = data.get("value", data) if isinstance(data, dict) else data
        contact_id = None
        if isinstance(rows, list):
            for row in rows:
                if _normalize(row.get("name")) == key:
                    contact_id = row.get("id") or row.get("contactId")
                    break

        self._lookup_cache[cache_key] = contact_id
        if contact_id is None:
            logger.warning("[RESOLVE] contato nao encontrado por nome: %s", nome_limpo)
        return contact_id

    def _resolve_static_only(self, kind: str, name: Any) -> Optional[int]:
        """Pra campos sem nenhum endpoint GET (risk/resultType/result/
        resultReason — confirmado: nao existe path nem schema pra eles na
        API oficial). So resolve via static_map, minerado de processos
        reais existentes (GET /lawsuits com $select); nunca chama rede."""
        key = _normalize(name)
        if not key:
            return None
        return self.static_map.get(kind, {}).get(key)

    def resolve_court_panel(self, name: Any) -> Optional[int]:
        return self._resolve_static_only("court_panel", name)

    def resolve_procedure(self, name: Any) -> Optional[int]:
        return self._resolve_static_only("procedure", name)

    def resolve_responsabilidade(self, name: Any) -> Optional[int]:
        return self._resolve_static_only("responsabilidade", name)

    def resolve_risk(self, name: Any) -> Optional[int]:
        return self._resolve_static_only("risk", name)

    def resolve_result_type(self, name: Any) -> Optional[int]:
        return self._resolve_static_only("result_type", name)

    def resolve_result(self, name: Any) -> Optional[int]:
        return self._resolve_static_only("result", name)

    def resolve_result_reason(self, name: Any) -> Optional[int]:
        return self._resolve_static_only("result_reason", name)

    def resolve_claim_type(self, name: Any, nature_id: Any = None) -> Optional[int]:
        """Pedido nao e texto livre: vem de /litigationclaimtypename, um
        catalogo restrito por natureza (confirmado ao vivo: pedido fora do
        catalogo da natureza vira erro de validacao). O vinculo de natureza
        (`linksNature`) so vem com `$expand=linksNature` explicito —
        confirmado ao vivo em 17/09/2026. Com nature_id, desempata entre
        pedidos de mesmo nome em naturezas diferentes; sem nature_id, casa
        so por nome (primeira ocorrencia)."""
        key = _normalize(name)
        if not key:
            return None
        if "litigationclaimtypename" not in self._cache:
            rows = self._todas_as_paginas("litigationclaimtypename", {"$expand": "linksNature"})
            if rows is None:  # falha da API: nao cacheia
                return None
            self._cache["litigationclaimtypename"] = rows

        candidatos = [
            row for row in self._cache["litigationclaimtypename"]
            if _normalize(row.get("description")) == key
        ] or [  # "Multa do Artigo 477 da CLT" == "Multa artigo 477 clt" (Copilot, 03/12/2026)
            row for row in self._cache["litigationclaimtypename"]
            if _sem_conectivos(row.get("description")) == _sem_conectivos(name)
        ]
        if not candidatos:
            logger.warning("[RESOLVE] pedido nao encontrado no catalogo: %s", name)
            return None

        if nature_id is not None:
            for row in candidatos:
                natureza_ids = {
                    link.get("nature", {}).get("id")
                    for link in row.get("linksNature") or []
                }
                if nature_id in natureza_ids:
                    return row.get("id")

        return candidatos[0].get("id")

    def sugerir_pedido(self, name: Any, nature_id: Optional[int] = None) -> Optional[str]:
        """Nome do pedido do catalogo mais parecido com `name` (so sugestao pro aviso;
        nunca usado pra gravar). Considera so' pedidos da natureza, quando informada."""
        rows = self._cache.get("litigationclaimtypename") or []
        alvo = _sem_conectivos(name)
        if not alvo:
            return None
        nomes = {}
        for row in rows:
            if nature_id is not None and nature_id not in {
                    (l.get("nature") or {}).get("id") for l in row.get("linksNature") or []}:
                continue
            nomes.setdefault(_sem_conectivos(row.get("description")), row.get("description"))
        achou = difflib.get_close_matches(alvo, list(nomes), n=1, cutoff=0.5)
        return nomes[achou[0]] if achou else None

    # /litigationclaimratingprobability guarda duas faixas paralelas de id
    # por `probabilityType` (0/1) — confirmado ao vivo via PATCH em
    # Lawsuits/{id}: id da faixa errada da 400 "Probabilidade selecionada
    # nao foi encontrada". 0 = Success (Exito), 1 = Loss (Perda).
    _PROBABILITY_TYPE_MAP = {"Success": 0, "Loss": 1}

    def resolve_claim_probability(self, name: Any, probability_type: Optional[str] = None) -> Optional[int]:
        """Grau (possivel/provavel/remota), desambiguado por probability_type
        ("Success"/"Loss") quando informado — mesmo grau tem ids diferentes
        em cada faixa. Sem probability_type, casa so por nome (primeira
        ocorrencia, compat com chamadas antigas)."""
        key = _normalize(name)
        if not key:
            return None
        if "litigationclaimratingprobability" not in self._cache:
            data = self.client.get_json("litigationclaimratingprobability")
            rows = data.get("value", data) if isinstance(data, dict) else data
            self._cache["litigationclaimratingprobability"] = rows if isinstance(rows, list) else []

        candidatos = [
            row for row in self._cache["litigationclaimratingprobability"]
            if _normalize(row.get("description")) == key
        ]
        if not candidatos:
            return None

        if probability_type is not None:
            tipo_esperado = self._PROBABILITY_TYPE_MAP.get(probability_type)
            for row in candidatos:
                if row.get("probabilityType") == tipo_esperado:
                    return row.get("id")

        return candidatos[0].get("id")
