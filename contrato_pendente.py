"""Processos cadastrados com contrato de honorario PROVISORIO (Pro bono) ate o Financeiro informar o certo.

Quando o advogado nao sabe o contrato, o robo cadastra com o contrato coringa e registra aqui a
pendencia. Sem esse registro um processo pode ficar 'pro bono' para sempre (e nao ser cobrado).
"""
import json
import logging
import re
import os
import time
from pathlib import Path

logger = logging.getLogger(__name__)
MAX_TENTATIVAS_SEM_PROCESSO = 5
PROVISORIO = os.getenv("CONTRATO_PROVISORIO", "Hon - 0000080/001")  # contratante 'Pro bono'
ARQ = Path(os.getenv("CONTRATO_PENDENCIAS_ARQ") or Path(__file__).with_name("pendencias_contrato.json"))


def _ler() -> list[dict]:
    """Sem arquivo = fila vazia. JSON corrompido NAO vira fila vazia (o proximo registrar
    sobrescreveria tudo): guarda a copia em .corrompido e recomeca com aviso alto.
    Outro erro de leitura (arquivo preso por antivirus/OneDrive) sobe: melhor falhar que apagar."""
    try:
        return json.loads(ARQ.read_text(encoding="utf8"))
    except FileNotFoundError:
        return []
    except ValueError:
        copia = ARQ.with_suffix(f".corrompido.{time.strftime('%Y%m%d%H%M%S')}")
        os.replace(ARQ, copia)
        logger.error("[CONTRATO] %s estava corrompido; copia em %s. Conferir as pendencias a mao.", ARQ.name, copia.name)
        return []


def _gravar(itens: list[dict]) -> None:
    tmp = ARQ.with_suffix(".tmp")
    tmp.write_text(json.dumps(itens, ensure_ascii=False, indent=1), encoding="utf8")
    os.replace(tmp, ARQ)


def registrar(dados: dict) -> None:
    """1 pendencia ABERTA por CNJ (reenvio nao duplica). Se a anterior ja foi 'corrigido' ou
    'erro' (processo apagado e recadastrado como provisorio), abre uma nova no lugar dela.
    Escrita atomica."""
    cnj = str(dados.get("cnj") or "").strip()
    itens = _ler()
    if not cnj or any(i["cnj"] == cnj and i.get("status") in ("pendente", "respondido") for i in itens):
        return
    itens = [i for i in itens if i["cnj"] != cnj]  # a antiga (encerrada) sai
    itens.append({
        "cnj": cnj,
        "cliente": dados.get("cliente") or dados.get("autor") or "",
        "advogado": dados.get("advogado") or "",
        "processo_id": dados.get("legalone_api_id") or "",
        "criado_em": time.strftime("%Y-%m-%d %H:%M:%S"),
        "status": "pendente",
    })
    _gravar(itens)


def abertas() -> list[dict]:
    return [i for i in _ler() if i.get("status") == "pendente"]


def _atualizar(cnj: str, **campos) -> bool:
    itens = _ler()
    for i in itens:
        if i["cnj"] == cnj:
            i.update(campos)
            _gravar(itens)
            return True
    return False


def normalizar_contrato(texto: str) -> str:
    """O Legal One nomeia 'Hon - 0000080/001' (7 digitos / 3 digitos). Quem responde pode digitar
    '0000080/001', 'hon 80/1', '000080001' (sem barra, zeros a menos). Os 3 ultimos digitos sem
    barra sao a sequencia. Sem numero reconhecivel (menos de 4 ou mais de 10 digitos), devolve o
    texto como veio e o robo recusa na conferencia com o lookup."""
    texto = texto or ""
    m = re.search(r"(\d+)\s*/\s*(\d+)", texto)
    if m and len(m.group(1)) <= 7 and len(m.group(2)) <= 3:
        num, seq = m.group(1), m.group(2)
    else:
        digitos = re.sub(r"\D", "", texto)
        if not 4 <= len(digitos) <= 10:
            return texto.strip()
        num, seq = digitos[:-3], digitos[-3:]
    return f"Hon - {num.zfill(7)}/{seq.zfill(3)}"


def responder(cnj: str, contrato: str) -> bool:
    """O Financeiro informou o contrato certo: a pendencia fica pronta para o robo corrigir.
    Processo ja 'corrigido' ignora a resposta (False): refazer a troca recalcularia as horas."""
    if any(i["cnj"] == cnj and i.get("status") == "corrigido" for i in _ler()):
        return False
    return _atualizar(cnj, status="respondido", contrato_correto=normalizar_contrato(contrato),
                      respondido_em=time.strftime("%Y-%m-%d %H:%M:%S"))


def respondidas() -> list[dict]:
    return [i for i in _ler() if i.get("status") == "respondido"]


def corrigir_respondidas(obter_pagina, cliente_api, avisar=None) -> int:
    """Troca o contrato dos processos respondidos pelo Financeiro (1 por vez). So age se ha
    resposta E uma sessao ja logada; nunca levanta. Cada troca recalcula as horas do processo
    no Legal One.
    - Falha temporaria (API, tela, cliente do processo nao lido) deixa 'respondido' e tenta no
      proximo ciclo.
    - Contrato recusado (de outro cliente, inexistente): reabre como 'pendente' com o motivo e
      chama avisar(item, motivo), para o Financeiro responder de novo; sempre logger.error.
    - Processo ainda nao achado pelo CNJ: tenta ate MAX_TENTATIVAS_SEM_PROCESSO ciclos
      (indexacao tardia) antes de virar 'erro'."""
    itens = respondidas()
    if not itens:
        return 0
    try:
        page = obter_pagina()
    except Exception as e:
        logger.warning("[CONTRATO] Nao consegui abrir sessao para corrigir: %s", e)
        return 0
    if page is None:
        return 0
    from legalone_http_cadastro import buscar_processo, trocar_contrato_http
    feitas = 0
    for it in itens:
        cnj = it["cnj"]
        try:
            pid = it.get("processo_id") or buscar_processo(cliente_api, cnj).get("id")
            if not pid:
                n = int(it.get("tentativas") or 0) + 1
                if n >= MAX_TENTATIVAS_SEM_PROCESSO:
                    logger.error("[CONTRATO] %s: processo nao existe no Legal One apos %s tentativas.", cnj, n)
                    _atualizar(cnj, status="erro", tentativas=n,
                               erro="processo nao existe no Legal One (busca pelo CNJ)")
                else:
                    _atualizar(cnj, tentativas=n, ultima_falha="processo ainda nao achado pelo CNJ")
                continue
            cliente_id = None
            j = cliente_api.get_json(f"Lawsuits/{pid}", {"$select": "id", "$expand": "participants"})
            for part in (j or {}).get("participants", []):
                if part.get("type") == "Customer":
                    cliente_id = part.get("contactId")
            if cliente_id is None:
                # Sem o cliente nao da para conferir o dono do contrato: nao decide (nao e' recusa).
                _atualizar(cnj, ultima_falha="cliente do processo nao lido pela API")
                continue
            res = trocar_contrato_http(page, pid, it["contrato_correto"], cliente_id)
        except Exception as e:  # nunca derruba o ciclo de e-mails
            res = {"sucesso": False, "estado": "FALHOU", "erro": f"{type(e).__name__}: {e}"}
        if res["sucesso"]:
            _atualizar(cnj, status="corrigido", corrigido_em=time.strftime("%Y-%m-%d %H:%M:%S"))
            feitas += 1
        elif res["estado"] == "BLOQUEADO":
            motivo = str(res["erro"])[:200]
            logger.error("[CONTRATO] %s: contrato %s recusado (%s). Pedido reaberto.",
                         cnj, it.get("contrato_correto"), motivo)
            _atualizar(cnj, status="pendente", erro=motivo)
            if avisar:
                try:
                    avisar(it, motivo)
                except Exception as e:
                    logger.warning("[CONTRATO] Falha ao avisar o Financeiro: %s", e)
        else:
            _atualizar(cnj, ultima_falha=str(res.get("erro"))[:200])
    return feitas
