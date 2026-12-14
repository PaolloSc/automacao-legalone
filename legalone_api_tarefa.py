"""Tarefas pos-cadastro pela API oficial (POST /tasks), uma por pessoa.

Decisao do usuario em 02/12/2026: a API nao tem etapas ("Gerenciar etapas"),
entao sao DUAS tarefas: "Revisar" (revisora, Maria) e "Ciencia" (advogado
responsavel), cada uma vinculada ao processo por /tasks/{id}/relationships.
O envolvido e' o id de usuario ativo achado em GET /users pelo e-mail da equipe
(nunca id fixo). Liga com LEGALONE_TAREFA_API=1.
"""
from __future__ import annotations

import logging
import os
import time
from datetime import timedelta, timezone

logger = logging.getLogger(__name__)

# Publicacao / Verificacao (escolha do usuario em 14/12/2026). Ids conferidos por GET em
# /updateappointmenttasktypes/5 e /updateappointmenttasksubtypes/334 (prazo padrao do subtipo: 0).
TIPO_PUBLICACAO = 5
SUBTIPO_VERIFICACAO = 334
STATUS_PENDENTE = 0  # GET /appointmentstasksstatus
STATUS_CUMPRIDO = 1
# ponytail: offset fixo (Brasil sem horario de verao desde 2019); ZoneInfo se voltar.
BRASILIA = timezone(timedelta(hours=-3))


def ligada() -> bool:
    return os.getenv("LEGALONE_TAREFA_API", "").strip().lower() in ("1", "true", "sim")


def _aspas(s: str) -> str:
    return s.replace("'", "''")  # literal OData


def usuario_ativo_por_email(client, email: str) -> int | None:
    """Id do usuario ativo com esse e-mail. None se nao achar ou se estiver
    inativo (a API so aceita usuario ativo como envolvido)."""
    if not email:
        return None
    j = client.get_json("users", {"$filter": f"email eq '{_aspas(email.strip())}'",
                                  "$select": "id,isActive"})
    for u in (j or {}).get("value") or []:
        if u.get("isActive"):
            return u["id"]
    return None


def descricao_revisao(cnj) -> str:
    return f"Revisar cadastro do processo {cnj}"


def descricao_ciencia(cnj) -> str:
    return f"Processo {cnj} cadastrado — ciência"


_NAO_RESPONDEU = object()


def _tarefa_existente(client, descricao: str):
    """Id da tarefa com essa descricao, None se nao ha, _NAO_RESPONDEU se a API falhou.
    A descricao leva o CNJ, entao nao colide entre processos. Casa tambem com tarefa
    concluida/cancelada: reprocessar o mesmo CNJ nao recria (intencional). Mudar o
    texto da descricao no codigo faz recriar para processos ja atendidos."""
    j = client.get_json("tasks", {"$filter": f"description eq '{_aspas(descricao)}'", "$select": "id"})
    if "value" not in (j or {}):
        return _NAO_RESPONDEU
    return j["value"][0]["id"] if j["value"] else None


def _vincular(client, task_id, link_id, link_type) -> dict:
    s, b = client.post_json(f"tasks/{task_id}/relationships", {"linkId": link_id, "linkType": link_type})
    if 200 <= s < 300:
        return {"estado": "OK", "id": task_id, "erro": None}
    return {"estado": "INCERTO", "id": task_id,
            "erro": f"tarefa {task_id} sem vinculo ao processo, vincular a mao (HTTP {s}: {str(b)[:200]})"}


def _garantir_vinculo(client, task_id, link_id, link_type) -> dict:
    """Tarefa ja existente: se uma execucao anterior criou mas nao vinculou, vincula agora."""
    j = client.get_json(f"tasks/{task_id}/relationships")
    if "value" not in (j or {}):
        return {"estado": "INCERTO", "id": task_id, "erro": "API nao respondeu ao conferir o vinculo"}
    if any(r.get("linkId") == link_id and r.get("linkType") == link_type for r in j["value"]):
        return {"estado": "JA_EXISTE", "id": task_id, "erro": None}
    return _vincular(client, task_id, link_id, link_type)


def concluir_tarefa(client, descricao: str) -> dict:
    """Marca como Cumprido a tarefa com essa descricao (a do CNJ). Idempotente.
    estado: OK | JA_CONCLUIDA | NAO_ENCONTRADA | FALHOU."""
    existente = _tarefa_existente(client, descricao)
    if existente is _NAO_RESPONDEU:
        return {"estado": "FALHOU", "id": None, "erro": "API indisponivel para achar a tarefa"}
    if not existente:
        return {"estado": "NAO_ENCONTRADA", "id": None, "erro": None}
    atual = client.get_json(f"tasks/{existente}") or {}
    if atual.get("statusId") == STATUS_CUMPRIDO:
        return {"estado": "JA_CONCLUIDA", "id": existente, "erro": None}
    status, body = client.patch_json(f"tasks/{existente}", {"statusId": STATUS_CUMPRIDO})
    if 200 <= status < 300:
        return {"estado": "OK", "id": existente, "erro": None}
    return {"estado": "FALHOU", "id": existente, "erro": f"HTTP {status}: {str(body)[:300]}"}


def _brasilia(dt) -> str:
    """Com offset explicito: datetime ingenuo e' hora local da maquina; em servidor UTC
    sem isso a tarefa gravaria 3h deslocada."""
    return dt.astimezone(BRASILIA).isoformat(timespec="seconds")


def buscar_processo_com_espera(client, cnj: str, tentativas: int = 3, espera: float = 5.0) -> dict:
    """Processo recem-cadastrado pode demorar a aparecer na API."""
    from legalone_http_cadastro import buscar_processo
    for i in range(tentativas):
        proc = buscar_processo(client, cnj)
        if proc or i == tentativas - 1:
            return proc
        time.sleep(espera)
    return {}


def criar_tarefa(client, tarefa: dict, link_id: int, link_type: str = "Litigation") -> dict:
    """tarefa: descricao, envolvido_email, inicio, conclusao (datetime).
    Retorna {estado, id, erro}. estado:
      OK       criada e vinculada
      JA_EXISTE ja havia tarefa com a mesma descricao (nao duplica)
      FALHOU   nada foi gravado
      INCERTO  pode ter gravado (nao repetir: duplicaria) ou criou sem vinculo
    """
    desc = tarefa["descricao"]
    existente = _tarefa_existente(client, desc)
    if existente is _NAO_RESPONDEU:
        return {"estado": "FALHOU", "id": None, "erro": "API indisponivel para conferir duplicata"}
    if existente:
        return _garantir_vinculo(client, existente, link_id, link_type)

    uid = usuario_ativo_por_email(client, tarefa.get("envolvido_email"))
    if not uid:
        return {"estado": "FALHOU", "id": None,
                "erro": f"usuario ativo nao encontrado para {tarefa.get('envolvido_email')}"}

    corpo = {
        "description": desc,
        "publishDate": _brasilia(tarefa["inicio"]),  # obrigatorio quando ha subTypeId (HTTP 400 sem ele)
        "typeId": TIPO_PUBLICACAO,
        "subTypeId": SUBTIPO_VERIFICACAO,
        "status": {"id": STATUS_PENDENTE},
        "startDateTime": _brasilia(tarefa["inicio"]),
        "endDateTime": _brasilia(tarefa["conclusao"]),
        "participants": [{"contact": {"id": uid},
                          "isResponsible": True, "isExecuter": True, "isRequester": True}],
    }
    status, body = client.post_json("tasks", corpo)
    if status == 0:
        return {"estado": "INCERTO", "id": None, "erro": f"sem resposta da API: {body}"}
    if not (200 <= status < 300):
        return {"estado": "FALHOU", "id": None, "erro": f"HTTP {status}: {str(body)[:300]}"}

    task_id = body.get("id") if isinstance(body, dict) else None
    if not task_id:
        return {"estado": "INCERTO", "id": None, "erro": f"HTTP {status} sem id da tarefa: {str(body)[:200]}"}
    return _vincular(client, task_id, link_id, link_type)


def criar_tarefas_pos_cadastro(client, lawsuit_id: int, tarefas: list[dict]) -> list[dict]:
    """Uma tarefa por item; a falha de uma nao impede a outra."""
    resultados = []
    for t in tarefas:
        r = criar_tarefa(client, t, lawsuit_id)
        nivel = logging.INFO if r["estado"] in ("OK", "JA_EXISTE") else logging.WARNING
        logger.log(nivel, "   [TAREFA-API] %s: %s %s", t["descricao"], r["estado"], r["erro"] or r["id"])
        resultados.append(r)
    return resultados
