"""Fila de pedidos do Extrator (roda na VM, atras do Caddy; ver docs/fluxo_extrator_api.md).

  POST /v1/pedidos            chave do produtor (Power Automate): grava, dedup por CNJ (ou pelo
                              item do SharePoint se vier "arquivo" sem cnj), 202
  GET  /v1/pedidos/{id}       qualquer das duas chaves: status
  POST /v1/fila/proximo       chave do robo: pega o proximo pedido (204 se nao ha)
  POST /v1/fila/{id}/baixa    chave do robo: {ok, processo_id?, erro?}
  GET  /v1/health

Chaves em EXTRATOR_KEY_PRODUTOR e EXTRATOR_KEY_ROBO (ambiente, nunca no codigo).
Banco: EXTRATOR_DB (SQLite). Erro volta para a fila marcado (ate MAX_TENTATIVAS),
nunca some.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import sqlite3
import time

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response

MAX_TENTATIVAS = 3
ESPERA_ERRO_S = 600       # erro volta a ser puxavel depois de 10 min
PROCESSANDO_VENCE_S = 1800  # robo caiu no meio: o pedido volta apos 30 min
MAX_CORPO = 64 * 1024

app = FastAPI(title="Fila do Extrator", docs_url=None, redoc_url=None, openapi_url=None)


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(os.environ.get("EXTRATOR_DB", "extrator.db"), timeout=15)
    con.row_factory = sqlite3.Row
    con.execute(
        "CREATE TABLE IF NOT EXISTS pedidos ("
        " id INTEGER PRIMARY KEY, chave TEXT UNIQUE NOT NULL, cnj TEXT NOT NULL,"
        " payload TEXT NOT NULL, status TEXT NOT NULL, tentativas INTEGER NOT NULL DEFAULT 0,"
        " erro TEXT, processo_id TEXT, criado_em INTEGER NOT NULL,"
        " atualizado_em INTEGER NOT NULL, alertado_em INTEGER)"
    )
    return con


def _chave_ok(recebida: str | None, *nomes: str) -> bool:
    for nome in nomes:
        esperada = os.environ.get(nome, "")
        if esperada and recebida and hmac.compare_digest(recebida, esperada):
            return True
    return False


def _exige(*nomes: str):
    def dep(x_api_key: str | None = Header(default=None)):
        if not _chave_ok(x_api_key, *nomes):
            raise HTTPException(401, "chave invalida")
    return dep


produtor = Depends(_exige("EXTRATOR_KEY_PRODUTOR"))
robo = Depends(_exige("EXTRATOR_KEY_ROBO"))
qualquer = Depends(_exige("EXTRATOR_KEY_PRODUTOR", "EXTRATOR_KEY_ROBO"))


def _digitos(cnj) -> str:
    return re.sub(r"\D", "", str(cnj or ""))


@app.get("/v1/health")
def health():
    return {"ok": True}


@app.post("/v1/pedidos", dependencies=[produtor])
async def criar(request: Request, response: Response):
    cl = request.headers.get("content-length") or "0"
    if cl.isdigit() and int(cl) > MAX_CORPO:
        raise HTTPException(413, "corpo grande demais")
    bruto = await request.body()
    if len(bruto) > MAX_CORPO:
        raise HTTPException(413, "corpo grande demais")
    try:
        dados = json.loads(bruto)
    except ValueError:
        raise HTTPException(422, "JSON invalido")
    if not isinstance(dados, dict):
        raise HTTPException(422, "esperado um objeto JSON")
    cnj = _digitos(dados.get("cnj"))
    arq = dados.get("arquivo")
    if arq is not None:
        # Peticao em arquivo (SharePoint): o agente nao le o conteudo, entao nao ha CNJ ainda
        # (o robo extrai). Dedup pelo item do SharePoint.
        if not isinstance(arq, dict) or not arq.get("item_id") or not arq.get("drive_id"):
            raise HTTPException(422, "arquivo exige drive_id e item_id")
        if cnj and len(cnj) != 20:
            raise HTTPException(422, "cnj deve ter 20 digitos")
        base = f"arq:{arq['drive_id']}:{arq['item_id']}"
    elif len(cnj) != 20:
        raise HTTPException(422, "cnj deve ter 20 digitos")
    else:
        base = cnj
    # Mesmo processo + mesmo tipo + mesma revisao = mesmo pedido. Reenvio
    # intencional (correcao) manda "revisao": n+1.
    chave = f"{base}|{dados.get('tipo_cadastro') or ''}|{dados.get('revisao') or 0}"
    agora = int(time.time())
    con = _db()
    try:
        try:
            cur = con.execute(
                "INSERT INTO pedidos (chave,cnj,payload,status,criado_em,atualizado_em)"
                " VALUES (?,?,?, 'pendente', ?, ?)",
                (chave, cnj, json.dumps(dados, ensure_ascii=False), agora, agora))
            con.commit()
            response.status_code = 202
            return {"id": cur.lastrowid, "status": "pendente"}
        except sqlite3.IntegrityError:
            r = con.execute("SELECT id,status FROM pedidos WHERE chave=?", (chave,)).fetchone()
            # Reenvio depois de erro (advogado corrige o dado e manda de novo): reabre com o
            # corpo novo. Pendente/processando/feito segue duplicado (nao engole nem duplica).
            cur = con.execute(
                "UPDATE pedidos SET payload=?, status='pendente', tentativas=0, erro=NULL,"
                " alertado_em=NULL, atualizado_em=? WHERE id=? AND status='erro'",
                (json.dumps(dados, ensure_ascii=False), agora, r["id"]))
            con.commit()
            if cur.rowcount:
                response.status_code = 202
                return {"id": r["id"], "status": "pendente", "reaberto": True}
            return {"id": r["id"], "status": r["status"], "duplicado": True}
    finally:
        con.close()


@app.get("/v1/pedidos/{pid}", dependencies=[qualquer])
def ver(pid: int):
    con = _db()
    try:
        r = con.execute(
            "SELECT id,cnj,status,tentativas,erro,processo_id,criado_em,atualizado_em"
            " FROM pedidos WHERE id=?", (pid,)).fetchone()
    finally:
        con.close()
    if not r:
        raise HTTPException(404, "pedido nao existe")
    return dict(r)


@app.post("/v1/fila/proximo", dependencies=[robo])
def proximo():
    agora = int(time.time())
    con = _db()
    try:
        con.execute("BEGIN IMMEDIATE")
        # Robo caiu no meio: o pedido esquecido vira erro (conta tentativa) e segue o
        # caminho normal; assim um pedido que derruba o robo nao volta para sempre.
        con.execute(
            "UPDATE pedidos SET status='erro', tentativas=tentativas+1, erro='robo nao deu baixa',"
            " alertado_em=NULL, atualizado_em=? WHERE status='processando' AND atualizado_em<?",
            (agora, agora - PROCESSANDO_VENCE_S))
        r = con.execute(
            "SELECT id,payload,tentativas FROM pedidos WHERE"
            " status='pendente'"
            " OR (status='erro' AND tentativas<? AND atualizado_em<?)"
            " ORDER BY id LIMIT 1",
            (MAX_TENTATIVAS, agora - ESPERA_ERRO_S)).fetchone()
        if not r:
            con.commit()
            return Response(status_code=204)
        con.execute("UPDATE pedidos SET status='processando', atualizado_em=? WHERE id=?",
                    (agora, r["id"]))
        con.commit()
        # final: se esta tentativa falhar, nao ha outra (o robo so avisa o advogado ai)
        return {"id": r["id"], "dados": json.loads(r["payload"]),
                "final": r["tentativas"] + 1 >= MAX_TENTATIVAS}
    finally:
        con.close()


@app.post("/v1/fila/{pid}/baixa", dependencies=[robo])
async def baixa(pid: int, request: Request):
    try:
        corpo = await request.json()
    except ValueError:
        raise HTTPException(422, "JSON invalido")
    if not isinstance(corpo, dict):
        raise HTTPException(422, "esperado um objeto JSON")
    agora = int(time.time())
    con = _db()
    try:
        if corpo.get("ok"):
            cur = con.execute(
                "UPDATE pedidos SET status='feito', erro=NULL, processo_id=?, atualizado_em=?,"
                " cnj=CASE WHEN cnj='' THEN ? ELSE cnj END"
                " WHERE id=? AND status='processando'",
                (str(corpo.get("processo_id") or "") or None, agora, _digitos(corpo.get("cnj")), pid))
        else:
            cur = con.execute(
                "UPDATE pedidos SET status='erro', tentativas=CASE WHEN ? THEN ? ELSE tentativas+1 END,"
                " erro=?, alertado_em=NULL, atualizado_em=? WHERE id=? AND status='processando'",
                (bool(corpo.get("definitivo")), MAX_TENTATIVAS,
                 str(corpo.get("erro") or "sem motivo")[:500], agora, pid))
        con.commit()
        if not cur.rowcount:
            # baixa tardia/duplicada nao desfaz o que ja foi decidido
            existe = con.execute("SELECT 1 FROM pedidos WHERE id=?", (pid,)).fetchone()
            raise HTTPException(409 if existe else 404, "pedido nao esta em processamento")
        return {"id": pid}
    finally:
        con.close()
