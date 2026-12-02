"""Tarefas pos-cadastro pela API oficial (POST /tasks), uma por pessoa.

Decisao do usuario em 02/12/2026: a API nao tem etapas ("Gerenciar etapas"),
entao sao DUAS tarefas: "Revisar" (Maria Karolyne) e "Ciencia" (advogado
responsavel), cada uma vinculada ao processo por /tasks/{id}/relationships.
O envolvido e' o id de usuario ativo achado em GET /users pelo e-mail da equipe
(nunca id fixo). Liga com LEGALONE_TAREFA_API=1.
"""
from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

TIPO_DIVERSOS = 4    # GET /updateappointmenttasktypes
STATUS_PENDENTE = 0  # GET /appointmentstasksstatus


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


def _ja_existe(client, descricao: str) -> bool | None:
    """True/False; None se a API nao respondeu (nao da para conferir)."""
    j = client.get_json("tasks", {"$filter": f"description eq '{_aspas(descricao)}'", "$select": "id"})
    if "value" not in (j or {}):
        return None
    return bool(j["value"])


def criar_tarefa(client, tarefa: dict, link_id: int, link_type: str = "Litigation") -> dict:
    """tarefa: descricao, envolvido_email, inicio, conclusao (datetime).
    Retorna {estado, id, erro}. estado:
      OK       criada e vinculada
      JA_EXISTE ja havia tarefa com a mesma descricao (nao duplica)
      FALHOU   nada foi gravado
      INCERTO  pode ter gravado (nao repetir: duplicaria) ou criou sem vinculo
    """
    desc = tarefa["descricao"]
    existe = _ja_existe(client, desc)
    if existe is None:
        return {"estado": "FALHOU", "id": None, "erro": "API indisponivel para conferir duplicata"}
    if existe:
        return {"estado": "JA_EXISTE", "id": None, "erro": None}

    uid = usuario_ativo_por_email(client, tarefa.get("envolvido_email"))
    if not uid:
        return {"estado": "FALHOU", "id": None,
                "erro": f"usuario ativo nao encontrado para {tarefa.get('envolvido_email')}"}

    corpo = {
        "description": desc,
        "typeId": TIPO_DIVERSOS,
        "status": {"id": STATUS_PENDENTE},
        "startDateTime": tarefa["inicio"].strftime("%Y-%m-%dT%H:%M:%S"),
        "endDateTime": tarefa["conclusao"].strftime("%Y-%m-%dT%H:%M:%S"),
        "participants": [{"contact": {"id": uid},
                          "isResponsible": True, "isExecuter": True, "isRequester": True}],
    }
    status, body = client.post_json("tasks", corpo)
    if status == 0:
        return {"estado": "INCERTO", "id": None, "erro": f"sem resposta da API: {body}"}
    if not (200 <= status < 300):
        return {"estado": "FALHOU", "id": None, "erro": f"HTTP {status}: {str(body)[:300]}"}

    task_id = body.get("id") if isinstance(body, dict) else None
    s2, b2 = client.post_json(f"tasks/{task_id}/relationships", {"linkId": link_id, "linkType": link_type})
    if not (200 <= s2 < 300):
        return {"estado": "INCERTO", "id": task_id,
                "erro": f"tarefa {task_id} criada sem vinculo (HTTP {s2}: {str(b2)[:200]})"}
    return {"estado": "OK", "id": task_id, "erro": None}


def criar_tarefas_pos_cadastro(client, lawsuit_id: int, tarefas: list[dict]) -> list[dict]:
    """Uma tarefa por item; a falha de uma nao impede a outra."""
    resultados = []
    for t in tarefas:
        r = criar_tarefa(client, t, lawsuit_id)
        nivel = logging.INFO if r["estado"] in ("OK", "JA_EXISTE") else logging.WARNING
        logger.log(nivel, "   [TAREFA-API] %s: %s %s", t["descricao"], r["estado"], r["erro"] or r["id"])
        resultados.append(r)
    return resultados
