"""Processos cadastrados com contrato de honorario PROVISORIO (Pro bono) ate o Financeiro informar o certo.

Quando o advogado nao sabe o contrato, o robo cadastra com o contrato coringa e registra aqui a
pendencia. Sem esse registro um processo pode ficar 'pro bono' para sempre (e nao ser cobrado).
"""
import json
import re
import os
import time
from pathlib import Path

PROVISORIO = os.getenv("CONTRATO_PROVISORIO", "Hon - 0000080/001")  # contratante 'Pro bono'
ARQ = Path(os.getenv("CONTRATO_PENDENCIAS_ARQ") or Path(__file__).with_name("pendencias_contrato.json"))


def _ler() -> list[dict]:
    try:
        return json.loads(ARQ.read_text(encoding="utf8"))
    except (OSError, ValueError):
        return []


def _gravar(itens: list[dict]) -> None:
    tmp = ARQ.with_suffix(".tmp")
    tmp.write_text(json.dumps(itens, ensure_ascii=False, indent=1), encoding="utf8")
    os.replace(tmp, ARQ)


def registrar(dados: dict) -> None:
    """1 pendencia por CNJ (reenvio nao duplica). Escrita atomica."""
    cnj = str(dados.get("cnj") or "").strip()
    itens = _ler()
    if not cnj or any(i["cnj"] == cnj for i in itens):
        return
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


def corrigir_respondidas(obter_pagina, cliente_api) -> int:
    """Troca o contrato dos processos respondidos pelo Financeiro (1 por vez). So age se ha
    resposta E uma sessao ja logada; nunca levanta. Cada troca recalcula as horas do processo
    no Legal One. Falha de dado (contrato de outro cliente) vira status 'erro'; falha
    temporaria deixa 'respondido' para tentar no proximo ciclo."""
    itens = respondidas()
    if not itens:
        return 0
    page = obter_pagina()
    if page is None:
        return 0
    from legalone_http_cadastro import trocar_contrato_http
    feitas = 0
    for it in itens:
        try:
            from legalone_http_cadastro import buscar_processo
            pid = it.get("processo_id") or buscar_processo(cliente_api, it["cnj"]).get("id")
            if not pid:
                # Nao existe no Legal One (cadastro nao concluiu ou foi apagado): repetir nao adianta.
                _atualizar(it["cnj"], status="erro", erro="processo nao existe no Legal One (busca pelo CNJ)")
                continue
            cliente_id = None
            j = cliente_api.get_json(f"Lawsuits/{pid}", {"$select": "id", "$expand": "participants"}) if pid else {}
            for part in (j or {}).get("participants", []):
                if part.get("type") == "Customer":
                    cliente_id = part.get("contactId")
            res = trocar_contrato_http(page, pid, it["contrato_correto"], cliente_id)
        except Exception as e:  # nunca derruba o ciclo de e-mails
            res = {"sucesso": False, "estado": "FALHOU", "erro": f"{type(e).__name__}: {e}"}
        if res["sucesso"]:
            _atualizar(it["cnj"], status="corrigido", corrigido_em=time.strftime("%Y-%m-%d %H:%M:%S"))
            feitas += 1
        elif res["estado"] == "BLOQUEADO":
            _atualizar(it["cnj"], status="erro", erro=res["erro"][:200])
        else:
            _atualizar(it["cnj"], ultima_falha=str(res.get("erro"))[:200])
    return feitas
