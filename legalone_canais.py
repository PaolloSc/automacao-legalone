"""Orquestracao de canais com estados explicitos, reconciliacao de INCERTO e conferencia API.

Implementa as Regras 1 e 2 de docs/DECISAO_ARQUITETURA_HIBRIDA.md:
- Todo canal devolve EstadoCanal: OK | NAO_SE_APLICA | FALHOU_ANTES | INCERTO | BLOQUEADO.
- Fallback para o proximo canal SO ocorre em NAO_SE_APLICA ou FALHOU_ANTES.
- INCERTO passa por reconciliacao via API GET com backoff; se o processo existe,
  completa capa/extras sem recriar; se nao confirmar, para para revisao manual.
- Toda operacao concluida (inclusive pelo navegador) pode ser conferida pela API GET.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import logging
import time
from typing import Callable

logger = logging.getLogger("LEGALONE_CANAIS")


class EstadoCanal(str, Enum):
    OK = "OK"
    NAO_SE_APLICA = "NAO_SE_APLICA"
    FALHOU_ANTES = "FALHOU_ANTES"
    INCERTO = "INCERTO"
    BLOQUEADO = "BLOQUEADO"


@dataclass
class ResultadoCanal:
    estado: EstadoCanal
    canal: str
    id: int | None = None
    pasta: str | None = None
    erro: str | None = None
    avisos: list[str] = field(default_factory=list)
    payload: dict | None = None
    reconciliado: bool = False
    conferido_api: bool = False


def _buscar_com_retry(client, cnj: str, atrasos: tuple[float, ...], sleep: Callable[[float], None]) -> tuple[dict | None, str | None]:
    """Consulta Lawsuits pelo CNJ com backoff.

    Retorna (row_ou_dict_vazio, erro_api). Se erro_api != None, a API esteve indisponivel."""
    from legalone_http_cadastro import buscar_processo

    ultimo_erro = None
    for idx, espera in enumerate(atrasos):
        if espera and espera > 0:
            sleep(espera)
        try:
            achou = buscar_processo(client, cnj)
            ultimo_erro = None
            if achou and achou.get("id"):
                return achou, None
        except Exception as e:
            ultimo_erro = str(e)
            logger.warning("[CANAIS] Tentativa %d/%d de consulta CNJ=%s falhou: %s",
                           idx + 1, len(atrasos), cnj, e)
    return ({} if ultimo_erro is None else None), ultimo_erro


def reconciliar_cadastro_incerto(
    client,
    cnj: str,
    payload: dict | None = None,
    *,
    canal: str = "http",
    erro_original: str | None = None,
    atrasos: tuple[float, ...] = (2.0, 3.0, 5.0),
    sleep: Callable[[float], None] = time.sleep,
) -> ResultadoCanal:
    """Reconcilia um envio INCERTO consultando a API com backoff.

    Se o processo apareceu, completa capa/extras via API (quando payload fornecido)
    e devolve OK (nunca recria). Caso contrario, permanece INCERTO para revisao manual."""
    if not client or not cnj:
        return ResultadoCanal(
            estado=EstadoCanal.INCERTO, canal=canal,
            erro=f"Envio incerto sem cliente/CNJ para reconciliacao ({erro_original or 'sem detalhe'})",
        )

    achou, erro_api = _buscar_com_retry(client, cnj, atrasos, sleep)
    if achou and achou.get("id"):
        novo_id = achou["id"]
        avisos = []
        if payload:
            from legalone_http_cadastro import completar_pela_api
            avisos = completar_pela_api(client, novo_id, payload)
        logger.info("[CANAIS] Reconciliacao OK CNJ=%s id=%s (canal=%s)", cnj, novo_id, canal)
        return ResultadoCanal(
            estado=EstadoCanal.OK,
            canal=canal,
            id=novo_id,
            pasta=achou.get("folder"),
            avisos=avisos,
            reconciliado=True,
            conferido_api=True,
        )

    if erro_api:
        motivo = f"Envio incerto e API indisponivel na reconciliacao ({erro_api}); revisar manualmente sem recriar"
    else:
        motivo = (
            f"Envio incerto ({erro_original or 'sem confirmacao'}) e processo CNJ {cnj} "
            "nao apareceu na reconciliacao; revisar manualmente sem recriar"
        )
    logger.warning("[CANAIS] %s", motivo)
    return ResultadoCanal(estado=EstadoCanal.INCERTO, canal=canal, erro=motivo)


def _reconciliar_recurso_incerto(client, dados, *, canal, erro_original, atrasos, sleep) -> ResultadoCanal:
    """Recurso incerto: confere em Appeals. Nao serve consultar Lawsuits pelo CNJ, porque no
    trabalhista o recurso tem o MESMO CNJ da origem e a origem sempre aparece (falso OK)."""
    from legalone_api_payload import _achatar_dados
    from legalone_http_cadastro import buscar_processo, buscar_recurso

    d = _achatar_dados(dados or {})
    cnj_recurso = str(d.get("cnj_recurso") or d.get("numero_recurso") or d.get("cnj") or "").strip()
    cnj_origem = str(d.get("cnj_origem") or d.get("vinculo") or d.get("cnj") or "").strip()
    erro = None
    for espera in atrasos:
        if espera and espera > 0:
            sleep(espera)
        try:
            origem_id = (buscar_processo(client, cnj_origem) or {}).get("id")
            achou = buscar_recurso(client, cnj_recurso, origem_id) if origem_id else {}
            erro = None
        except Exception as e:
            achou, erro = {}, str(e)
        if achou.get("id"):
            logger.info("[CANAIS] Reconciliacao OK recurso CNJ=%s id=%s (canal=%s)", cnj_recurso, achou["id"], canal)
            return ResultadoCanal(estado=EstadoCanal.OK, canal=canal, id=achou["id"],
                                  pasta=achou.get("folder"), reconciliado=True, conferido_api=True)
    motivo = (f"Envio de recurso incerto ({erro_original or 'sem confirmacao'}) e o recurso "
              f"{cnj_recurso} nao apareceu em Appeals" + (f" (API: {erro})" if erro else "")
              + "; revisar manualmente sem recriar")
    logger.warning("[CANAIS] %s", motivo)
    return ResultadoCanal(estado=EstadoCanal.INCERTO, canal=canal, erro=motivo)


def conferir_pos_escrita_api(
    client,
    operacao: str,
    dados: dict,
    *,
    atrasos: tuple[float, ...] = (0.0, 2.0, 4.0),
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Conferencia independente pela API oficial apos escrita (inclusive pelo navegador).

    Retorna {conferido: bool, id: int | None, pasta: str | None, avisos: list[str]}.
    Nunca levanta excecao — falha de leitura vira aviso para conferencia manual."""
    cnj = (dados or {}).get("cnj")
    if not client or not cnj:
        return {"conferido": False, "id": None, "pasta": None, "avisos": []}

    op = str(operacao or "").upper()
    achou, erro_api = _buscar_com_retry(client, cnj, atrasos, sleep)
    if erro_api:
        return {
            "conferido": False, "id": None, "pasta": None,
            "avisos": [f"Conferencia API indisponivel para CNJ {cnj}: {erro_api}"],
        }
    if not achou or not achou.get("id"):
        return {
            "conferido": False, "id": None, "pasta": None,
            "avisos": [f"Conferencia API: processo CNJ {cnj} nao encontrado apos {op}"],
        }

    proc_id = achou["id"]
    pasta = achou.get("folder")
    avisos = []

    try:
        if op == "ARQUIVAMENTO":
            det = client.get_json(f"Lawsuits/{proc_id}") or {}
            if det and not det.get("closed") and not det.get("closingDate"):
                avisos.append(
                    f"Conferencia API (id {proc_id}): processo ainda nao consta como encerrado/arquivado"
                )
        elif op == "DECISAO":
            det = client.get_json(f"Lawsuits/{proc_id}") or {}
            if det and (dados.get("resultado") or dados.get("data_julgamento")) and not (
                det.get("result") or det.get("resultDate") or det.get("decisionDate")
            ):
                avisos.append(
                    f"Conferencia API (id {proc_id}): resultado/data de decisao ainda vazios no Legal One"
                )
        elif op in ("RECURSO", "RECURSO_CIVEL"):
            j = client.get_json("Appeals", {"$filter": f"relatedLitigationId eq {proc_id}", "$select": "id,relatedLitigationId"})
            if "value" in (j or {}):
                if not j["value"]:
                    avisos.append(
                        f"Conferencia API (id {proc_id}): nenhum recurso (Appeal) vinculado encontrado na pasta"
                    )
            else:
                avisos.append(f"Conferencia API: nao foi possivel consultar Appeals para processo {proc_id}")
    except Exception as e:
        avisos.append(f"Conferencia API parcial para id {proc_id}: {e}")

    return {"conferido": True, "id": proc_id, "pasta": pasta, "avisos": avisos}


def erro_decisao_nao_gravada(client, dados: dict) -> str | None:
    """Mensagem de erro se, apos o navegador 'salvar', o Legal One segue sem resultado/data
    de decisao (o navegador diz OK mesmo quando o servidor recusou); None se gravou ou nao deu
    para conferir."""
    conf = conferir_pos_escrita_api(client, "DECISAO", dados)
    if any("ainda vazios" in a for a in conf.get("avisos") or []):
        return ("Decisao NAO gravada no Legal One (resultado/data vazios apos salvar). "
                "Confira se a data da decisao nao e anterior a distribuicao do processo.")
    return None


def executar_operacao(
    operacao: str,
    dados: dict,
    *,
    canais: list[tuple[str, Callable[[dict], ResultadoCanal]]],
    client=None,
    atrasos_reconciliacao: tuple[float, ...] = (2.0, 3.0, 5.0),
    sleep: Callable[[float], None] = time.sleep,
) -> ResultadoCanal:
    """Executa a cadeia de canais respeitando a Regra 2 (anti-duplicata)."""
    ultimo = ResultadoCanal(estado=EstadoCanal.FALHOU_ANTES, canal="nenhum", erro="Nenhum canal configurado")
    for nome_canal, fn in canais:
        res = fn(dados)
        logger.info("[CANAIS] op=%s canal=%s estado=%s id=%s", operacao, nome_canal, res.estado.value, res.id)
        if res.estado == EstadoCanal.OK:
            return res
        if res.estado == EstadoCanal.BLOQUEADO:
            return res
        if res.estado == EstadoCanal.INCERTO:
            if client is not None and (dados or {}).get("cnj") and str(operacao).upper() in ("RECURSO", "RECURSO_CIVEL"):
                return _reconciliar_recurso_incerto(
                    client, dados, canal=nome_canal, erro_original=res.erro,
                    atrasos=atrasos_reconciliacao, sleep=sleep)
            if client is not None and (dados or {}).get("cnj"):
                return reconciliar_cadastro_incerto(
                    client, dados["cnj"], payload=res.payload,
                    canal=nome_canal, erro_original=res.erro,
                    atrasos=atrasos_reconciliacao, sleep=sleep,
                )
            return res
        # NAO_SE_APLICA ou FALHOU_ANTES: seguro tentar o proximo canal.
        ultimo = res
    return ultimo
