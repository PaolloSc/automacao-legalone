"""Orquestrador do cadastro de processo via API REST do LegalOne."""
from __future__ import annotations

import logging
from typing import Optional

from legalone_api_client import LegalOneApiClient
from legalone_api_payload import (
    build_appeal_payload,
    build_archive_payload,
    build_decision_payload,
    build_lawsuit_payload,
    build_task_payload,
)
from legalone_field_resolver import FieldResolver

logger = logging.getLogger("LEGALONE_API")

# Mapa estático do escritório. Preencha com IDs conhecidos para evitar GETs.
#
# "risk"/"result_type"/"result"/"result_reason" não têm NENHUM endpoint GET
# na API (confirmado na spec oficial — sem path, sem schema) — só existem
# aqui. Re-minerado em produção (03/12/2026) escaneando 2.700 Lawsuits reais
# via GET /Lawsuits?$select=id,risk,resultType,result,resultReason.
STATIC_MAP: dict = {
    # chaves ja normalizadas (sem acento/pontuacao) — ver _normalize() em
    # legalone_field_resolver.py
    "risk": {"alto": 1, "baixo": 2, "medio": 3},
    "result_type": {"acordao": 1, "acordo": 2, "decisao": 3, "sentenca": 4, "extinto": 7},
    "result": {
        "exito parcial": 1,
        "exito total": 2,
        "perda": 3,
        "acordo": 4,
        "extinto": 5,
        "reconhecimento da prescricao": 7,
        "extincao por prescricao intercorrente": 10,
        "sentenca homologatoria de acordo": 13,
        "improcedencia": 15,
        "perda parcial": 17,
    },
    # 71 motivos reais (10/12/2026): GET /Lawsuits e /Appeals com $filter=resultReason ne null
    "result_reason": {
        "provas produzidas pela empresa": 1,
        "acordo": 2,
        "provas produzidas pelo reclamante e prova pericial": 3,
        "provas produzidas": 4,
        "provas produzidas pelo reclamante": 5,
        "acordo firmado entre o cliente e o autor": 6,
        "pericia": 7,
        "sentenca improcedente": 8,
        "acordao parcial provimento recurso reclamante": 9,
        "denegado seguimento recurso de revista": 10,
        "provas produzidas pela empresa e tese juridica fixada pelo stf": 11,
        "ausencia de documentos": 12,
        "provimento ao recurso da empresa": 13,
        "ausencia de prova": 14,
        "procedentes jurisprudenciais": 15,
        "ausencia de concreta fundamentacao do rcte": 16,
        "acordo firmado entre as partes": 17,
        "pagamento integral": 18,
        "ausencia de vicios no acordao embargado": 19,
        "intempestividade": 20,
        "ausencia de documentos e erro de cadastro de cpf da reclamante e valor da causa": 21,
        "homologacao de desistencia": 23,
        "provas produzidas pela reclamada": 24,
        "extincao por prescricao intercorrente": 25,
        "acordo firmado a pedido do cliente": 26,
        "acordo formalizado a pedido da empresa": 27,
        "reconhecimento da falha na prestacao do servico": 28,
        "nao foram reconhecidos os danos morais e a contratacao foi comprovada o que ensejou o pagamento da prestacao dos servicos contratados": 29,
        "contumacia": 30,
        "honorarios de sucumbencia fixados na acao de conhecimento e devidos": 31,
        "descumprimento contratual comprovado": 32,
        "danos constatados": 33,
        "aplicacao de tese vinculante do stf tema 725": 34,
        "nao consta nenhum vicio acerca da baixa realizada pela reclamada na ctps do obreiro": 35,
        "indeferimento da minuta de acordo extrajudicial": 36,
        "perda": 37,
        "acordo extrajudicial nao homologado": 38,
        "provas produzidas pela empresa e precedentes jurisprudenciais": 39,
        "falta de documentos": 40,
        "precedentes jurisprudenciais": 41,
        "ausencia de prova do vinculo": 42,
        "comprovado a necessidade de prestacao de alimentos em razao de acidente de veiculo": 43,
        "entendimento jurisprudencial": 44,
        "ausencia de provas que comprovem os demais pedidos": 45,
        "reforma da sentenca pedidos indeferidos ausencia de provas": 46,
        "ausencia do rcte na audiencia": 47,
        "incompetencia do juizo": 48,
        "improcedencia do pedido da reclamante": 49,
        "ausencia de documentos obrigatorios para ajuizamento da acao": 50,
        "revelia": 51,
        "nao cumprimento dos requisitos p acao": 52,
        "acordo a pedido do cliente": 53,
        "acao de consignacao em pagamento com recebimento das verbas": 54,
        "desistencia da acao com relacao a bozel": 55,
        "desistencia rcte": 56,
        "ausencia de provas pela rcte": 57,
        "calculos de liquidacao similares evitar pericia": 58,
        "questao meramente declaratoria": 59,
        "extinto sem resolucao de merito": 60,
        "precedente stf": 61,
        "danos verificados": 62,
        "peticao inicial indeferida": 63,
        "desistencia": 64,
        "reforma integral da decisao de 1o grau": 65,
        "cliente excluido do polo": 66,
        "verbas rescisorias devidas": 67,
        "entrega do trct pela empresa": 68,
        "provas produzidas pelos autores": 69,
        "acordo homologado": 70,
        "divergencia jurisprudencial": 71,
        "nulidade da decisao": 72,
        # Opcoes do Forms cujo texto difere do Legal One (plural; RCTE = reclamante):
        "ausencia de provas": 14,
        "provas produzidas pelo rcte": 5,
        "ausencia de concreta fundamentacao": 16,
        "denegado seguimento ao recurso de revista": 10,
    },
    # O Copilot as vezes manda o tipo de acao no lugar da natureza (02/12/2026).
    # 2 = Cível (GET /LitigationNatures).
    "natureza": {"acao ordinaria": 2, "ordinaria": 2, "procedimento comum": 2,
                 "acao ordinaria procedimento comum": 2, "procedimento comum civel": 2},
    # Tipo de acao quando so vem a natureza trabalhista (22 = Reclamação trabalhista).
    "tipo_acao": {"trabalhista": 22},
    # Vara e procedimento nao tem tabela na API: ids minerados de 1.530 processos
    # reais (GET /lawsuits $select=courtPanel,procedure, 03/12/2026).
    "court_panel": {"vara do trabalho": 4, "vara civel": 1, "unidade jurisdicional civel": 62,
                    "juizado especial civel": 14, "juizado especial civel e criminal": 16,
                    "vara federal com jef adjunto": 109, "vara": 22, "unidade jurisdicional": 90,
                    "vara de familia": 19, "vara empresarial": 61, "vara federal civel": 75,
                    "vara da fazenda publica": 3, "vara federal de execucao fiscal": 72,
                    "vara federal": 23, "vara unica": 25, "vara de execucoes": 29, "turma": 6,
                    "vara da fazenda publica e autarquias": 106},
    "procedure": {"ordinario": 5, "sumarissimo": 3, "especial": 1, "comum": 10, "execucao": 9,
                  "administrativo": 4, "sumario": 2, "jurisdicao voluntaria": 13, "cautelar": 11},
    # Campo "Responsabilidade" (3764): GET /customfieldsdefinitions/3764/options
    "responsabilidade": {"direta": 100, "subsidiaria": 101, "solidaria": 102},
}

# GET /customfieldsdefinitions (21/10/2026): unicos campos de lista com
# required=true no tenant. 7 e 11 = "Sim" (GET .../{id}/options). Processos
# reais respondem "Sim" em 141/145 dos casos.
CUSTOM_FIELDS_OBRIGATORIOS = [
    {"customFieldId": 3668, "listItemIdValue": 7},   # Datacloud configurado?
    {"customFieldId": 3674, "listItemIdValue": 11},  # Voce cadastrou o Centro de Custo?
]



def _com_obrigatorios(campos: list[dict]) -> list[dict]:
    informados = {c["customFieldId"] for c in campos}
    return campos + [c for c in CUSTOM_FIELDS_OBRIGATORIOS if c["customFieldId"] not in informados]


LAWSUITS_PATH = "Lawsuits"
APPEALS_PATH = "Appeals"



def _erro_http(status, body) -> str:
    """Erro legivel: lista as mensagens de error.details (a API devolve cada
    regra violada la, e cortar o dict em N chars perdia as ultimas)."""
    try:
        msgs = [d["message"].strip() for d in body["error"]["details"] if d.get("message")]
    except (KeyError, TypeError, AttributeError):
        msgs = []
    return f"HTTP {status}: " + (" | ".join(msgs) if msgs else str(body)[:300])


class LegalOneApiCadastro:
    def __init__(
        self,
        client: Optional[LegalOneApiClient] = None,
        default_status_id: Optional[int] = None,
        default_office_id: Optional[int] = None,
        static_map: Optional[dict] = None,
    ):
        self.client = client or LegalOneApiClient.from_env()
        self.resolver = FieldResolver(self.client, static_map or STATIC_MAP)
        self.default_status_id = default_status_id
        self.default_office_id = default_office_id

    def _extrair_pedidos(self, dados: dict) -> list[dict]:
        pedidos = (dados or {}).get("pedidos")
        if isinstance(pedidos, list):
            return pedidos
        return []

    def cadastrar_processo(self, dados: dict) -> dict:
        dados = dados or {}
        cnj = dados.get("cnj")
        if not cnj:
            return {"sucesso": False, "erro": "CNJ ausente nos dados", "id": None}

        if not self.client.configured:
            return {
                "sucesso": False,
                "erro": "API nao configurada (client_id/secret ausentes)",
                "id": None,
            }

        logger.info("[API] Cadastrando processo CNJ=%s", cnj)
        payload = build_lawsuit_payload(
            dados,
            self.resolver,
            pedidos=self._extrair_pedidos(dados),
            default_status_id=self.default_status_id,
            default_office_id=self.default_office_id,
        )

        payload["customFields"] = _com_obrigatorios(payload.get("customFields", []))
        status, body = self.client.post_json(LAWSUITS_PATH, payload)
        if 200 <= status < 300:
            new_id = body.get("id") if isinstance(body, dict) else None
            logger.info("[API] Processo cadastrado id=%s", new_id)
            return {"sucesso": True, "erro": None, "id": new_id, "payload": payload}

        erro = _erro_http(status, body)
        logger.error("[API] Falha no cadastro CNJ=%s - %s", cnj, erro)
        return {"sucesso": False, "erro": erro, "id": None, "payload": payload}

    def cadastrar_recurso(self, dados: dict, related_lawsuit_id: int) -> dict:
        """Recurso (Appeal) vinculado ao processo de origem via
        relatedLitigationType/relatedLitigationId — confirmado ao vivo que
        e' editavel via POST (a doc oficial diz "only GET", errado)."""
        dados = dados or {}
        cnj = dados.get("cnj")
        if not cnj:
            return {"sucesso": False, "erro": "CNJ ausente nos dados", "id": None}

        if not self.client.configured:
            return {
                "sucesso": False,
                "erro": "API nao configurada (client_id/secret ausentes)",
                "id": None,
            }

        logger.info("[API] Cadastrando recurso CNJ=%s vinculado ao processo %s", cnj, related_lawsuit_id)
        payload = build_appeal_payload(
            dados,
            self.resolver,
            related_lawsuit_id=related_lawsuit_id,
            pedidos=self._extrair_pedidos(dados),
            default_status_id=self.default_status_id,
            default_office_id=self.default_office_id,
        )

        payload["customFields"] = _com_obrigatorios(payload.get("customFields", []))
        status, body = self.client.post_json(APPEALS_PATH, payload)
        if 200 <= status < 300:
            new_id = body.get("id") if isinstance(body, dict) else None
            logger.info("[API] Recurso cadastrado id=%s", new_id)
            return {"sucesso": True, "erro": None, "id": new_id, "payload": payload}

        erro = _erro_http(status, body)
        logger.error("[API] Falha no cadastro de recurso CNJ=%s - %s", cnj, erro)
        return {"sucesso": False, "erro": erro, "id": None, "payload": payload}

    def atualizar_decisao(self, lawsuit_id: int, dados: dict) -> dict:
        """PATCH em Lawsuits/{id} pra registrar resultado/decisao — nunca envia
        PATCH vazio (retorna NAO_SE_APLICA para cair no navegador)."""
        payload = build_decision_payload(dados or {}, self.resolver)
        if not payload:
            logger.info("[API] Decisao processo %s sem campos cobertos — NAO_SE_APLICA", lawsuit_id)
            return {"sucesso": False, "estado": "NAO_SE_APLICA",
                    "erro": "Payload de decisao vazio (nenhum campo coberto pela API)", "payload": {}}
        status, body = self.client.patch_json(f"{LAWSUITS_PATH}/{lawsuit_id}", payload)
        if 200 <= status < 300:
            logger.info("[API] Decisao registrada no processo %s", lawsuit_id)
            return {"sucesso": True, "estado": "OK", "erro": None, "payload": payload}

        erro = _erro_http(status, body)
        logger.error("[API] Falha ao registrar decisao no processo %s - %s", lawsuit_id, erro)
        return {"sucesso": False, "estado": "FALHOU_ANTES", "erro": erro, "payload": payload}

    def arquivar_processo(self, lawsuit_id: int, dados: dict) -> dict:
        """PATCH em Lawsuits/{id} pra arquivar/dar baixa — nunca envia PATCH vazio."""
        payload = build_archive_payload(dados or {}, self.resolver)
        if not payload:
            logger.info("[API] Arquivamento processo %s sem campos cobertos — NAO_SE_APLICA", lawsuit_id)
            return {"sucesso": False, "estado": "NAO_SE_APLICA",
                    "erro": "Payload de arquivamento vazio (nenhum campo coberto pela API)", "payload": {}}
        status, body = self.client.patch_json(f"{LAWSUITS_PATH}/{lawsuit_id}", payload)
        if 200 <= status < 300:
            logger.info("[API] Processo %s arquivado", lawsuit_id)
            return {"sucesso": True, "estado": "OK", "erro": None, "payload": payload}

        erro = _erro_http(status, body)
        logger.error("[API] Falha ao arquivar processo %s - %s", lawsuit_id, erro)
        return {"sucesso": False, "estado": "FALHOU_ANTES", "erro": erro, "payload": payload}

    def criar_tarefa(self, lawsuit_id: int, tarefa: dict) -> dict:
        """Cria uma tarefa (TaskModel) e vincula ao processo via
        POST /Tasks/{id}/Relationships (TaskModel nao tem campo direto de
        vinculo ao Lawsuit — confirmado ao vivo)."""
        payload = build_task_payload(
            tarefa,
            self.resolver,
            default_office_id=self.default_office_id,
        )
        status, body = self.client.post_json("Tasks", payload)
        if not (200 <= status < 300):
            erro = _erro_http(status, body)
            logger.error("[API] Falha ao criar tarefa: %s", erro)
            return {"sucesso": False, "erro": erro, "id": None}

        task_id = body.get("id") if isinstance(body, dict) else None
        status2, body2 = self.client.post_json(
            f"Tasks/{task_id}/Relationships",
            {"linkId": lawsuit_id, "linkType": "Litigation"},
        )
        if not (200 <= status2 < 300):
            erro = _erro_http(status2, body2)
            logger.error(
                "[API] Tarefa %s criada mas falhou o vinculo ao processo %s: %s",
                task_id, lawsuit_id, erro,
            )
            return {"sucesso": False, "erro": erro, "id": task_id}

        logger.info("[API] Tarefa %s criada e vinculada ao processo %s", task_id, lawsuit_id)
        return {"sucesso": True, "erro": None, "id": task_id}
