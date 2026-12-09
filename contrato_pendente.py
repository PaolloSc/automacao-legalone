"""Processos cadastrados com contrato de honorario PROVISORIO (Pro bono) ate o Financeiro informar o certo.

Quando o advogado nao sabe o contrato, o robo cadastra com o contrato coringa e registra aqui a
pendencia. Sem esse registro um processo pode ficar 'pro bono' para sempre (e nao ser cobrado).
"""
import json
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
    tmp = ARQ.with_suffix(".tmp")
    tmp.write_text(json.dumps(itens, ensure_ascii=False, indent=1), encoding="utf8")
    os.replace(tmp, ARQ)


def abertas() -> list[dict]:
    return [i for i in _ler() if i.get("status") == "pendente"]
