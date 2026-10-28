"""Cadastro inicial pelo POST interno da tela classica (/processos/Processos/Edit).

A API oficial nao cria processo neste tenant: o contrato de honorario e
obrigatorio e o LawsuitModel nao tem campo para ele, e costCenters da erro com
ou sem (testado ao vivo 28/10/2026, chamado 175027). A tela salva com um POST de
formulario comum, sem antifalsificacao, onde contrato e centro de custo sao
campos simples. Ver docs/SPIKE_CADASTRO_HTTP_INTERNO.md.

Usa a pagina ja logada do robo (Playwright) so para ler os defaults do form e
reaproveitar os cookies; os ids vem do mesmo payload da API (contatos, natureza
e tipo de acao tem o mesmo id nos dois lados; contrato NAO: 92 na tela, 1064
na API, por isso o contrato vem do lookup da tela).
"""
from __future__ import annotations

import html as _html
import logging
import re
import unicodedata

logger = logging.getLogger("LEGALONE_HTTP")

BASE = "https://carvalhofurtadoadv.novajus.com.br"
CREATE_URL = BASE + "/processos/processos/create"
EDIT_URL = BASE + "/processos/Processos/Edit"
LOOKUP_CONTRATO = BASE + "/contratos/Negociacoes/LookupNegociacoesGrid"

# Centro de custo (Areas[...].AreaId) acompanha a natureza (spike 23/10). A
# natureza e texto livre do Copilot ("Tributário", "Reclamacao Trabalhista",
# "Civel"), por isso casa por radical. Outra natureza = robo (nao adivinhar).
AREA_POR_NATUREZA = {"tribut": 15, "trabalh": 12, "civ": 6}

# Campos personalizados obrigatorios do tenant, "Sim" nos dois.
CUSTOM_FIELDS_FORM = {
    "DatacloudConfigurado_ProcessoEntitySchema_p3668_o.Id": "7",
    "VoceCadastrouOCentroDeCusto_ProcessoEntitySchema_p3674_o.Id": "11",
}

# O que o form nao tem e vai num PATCH pela API logo depois de criar.
CAMPOS_PATCH = (
    "MonetaryAmountType", "monetaryAmount", "claims", "contingency", "probabilityType",
    "probability", "distributionDate", "resultDate", "oldNumber", "phaseId", "courtId",
    "risk", "result",
)

JS_FILL = """(v) => {
  const t = document.querySelector('#tipo-relacionamento-processo-judicial'); if (t) t.checked = true;
  const faltou = [];
  for (const [k, val] of Object.entries(v.campos)) {
    const e = document.querySelector(`[name="${k}"]`);
    if (e) e.value = val; else faltou.push(k);
  }
  const area = document.querySelector('[name^="Areas["][name$="].AreaId"]');
  if (area) area.value = v.area; else faltou.push('Areas[].AreaId');
  return faltou;
}"""
JS_SERIALIZE = ("() => new URLSearchParams(new FormData("
                "document.querySelector('[name=NumeroCNJ]').form)).toString()")


class CadastroBloqueado(Exception):
    """Regra de negocio: nao cadastrar e nao cair no robo (avisar a equipe)."""


def _norm(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or ""))
    return re.sub(r"\s+", " ", "".join(c for c in s if not unicodedata.combining(c))).strip().lower()


def _participante(payload: dict, tipo: str) -> dict:
    return next((p for p in payload.get("participants", []) if p.get("type") == tipo), {})


def escolher_contrato(rows: list[dict], contrato: str, cliente_id) -> dict:
    """Linha do lookup cujo numero bate exatamente e cujo contratante e o cliente."""
    alvo = _norm(contrato)
    achados = [r for r in rows if alvo in (_norm(r.get("Value")), _norm(r.get("Pasta")))]
    if not achados:
        raise CadastroBloqueado(f"Contrato de honorarios '{contrato}' nao encontrado no Legal One.")
    dono = [r for r in achados if str(r.get("ContratanteId")) == str(cliente_id)]
    if not dono:
        r = achados[0]
        raise CadastroBloqueado(
            f"Contrato '{contrato}' pertence a '{r.get('ContratanteText')}', nao ao cliente do processo."
        )
    return dono[0]


def montar_campos(dados: dict, payload: dict, contrato_row: dict) -> tuple[dict, int]:
    """Campos do form que sobrescrevem os defaults da tela + id da area."""
    natureza = _norm(dados.get("natureza"))
    area = next((a for radical, a in AREA_POR_NATUREZA.items() if radical in natureza), None)
    if not area:
        raise ValueError(f"Natureza sem centro de custo conhecido: {dados.get('natureza')!r}")
    cli, con, resp = (_participante(payload, t) for t in ("Customer", "OtherParty", "PersonInCharge"))
    if not cli.get("contactId") or not cli.get("positionId"):
        raise ValueError("Cliente ou posicao do cliente nao resolvidos")
    if not con.get("contactId"):
        raise ValueError("Contrario principal nao resolvido")
    campos = {
        "NumeroCNJ": payload["identifierNumber"],
        "Cliente.EnvolvidoId": cli["contactId"], "Cliente.EnvolvidoText": dados.get("cliente", ""),
        "Cliente.PosicaoEnvolvidoId": cli["positionId"],
        "Contrario.EnvolvidoId": con["contactId"], "Contrario.EnvolvidoText": dados.get("contrario", ""),
        "NegociacaoContratoHonorarioId": contrato_row["Id"],
        "NegociacaoContratoHonorarioText": contrato_row["Value"],
        **CUSTOM_FIELDS_FORM,
    }
    if con.get("positionId"):
        campos["Contrario.PosicaoEnvolvidoId"] = con["positionId"]
    if resp.get("contactId"):
        campos["Responsavel.EnvolvidoId"] = resp["contactId"]
        if resp.get("positionId"):
            campos["Responsavel.PosicaoEnvolvidoId"] = resp["positionId"]
    for form, api in (("Titulo", "title"), ("NaturezaId", "natureId"), ("TipoAcaoId", "actionTypeId"),
                      ("StatusId", "statusId"), ("EscritorioResponsavelId", "responsibleOfficeId"),
                      ("EscritorioOrigemId", "originOfficeId")):
        if payload.get(api):
            campos[form] = payload[api]
    if dados.get("data_distribuicao"):
        campos["DataDistribuicao"] = dados["data_distribuicao"]
    return {k: str(v) for k, v in campos.items()}, area


def erros_da_resposta(html: str) -> list[str]:
    """A resposta e sempre 200; erro de validacao so aparece no HTML."""
    achados = re.findall(
        r'class="[^"]*(?:field-validation-error|validation-summary-errors)[^"]*"[^>]*>(.*?)</(?:span|div|ul)>',
        html, re.S)
    return [t for t in (_html.unescape(re.sub(r"<[^>]+>", " ", a)).strip() for a in achados) if t]


def buscar_processo(client, cnj: str) -> dict:
    j = client.get_json("Lawsuits", {"$filter": f"identifierNumber eq '{cnj}'", "$select": "id,folder"})
    if "value" not in (j or {}):
        # get_json devolve {} em qualquer erro: sem conferir, nao posta (evita duplicar).
        raise RuntimeError("API indisponivel para conferir o CNJ")
    vals = j["value"] or []
    return vals[0] if vals else {}


def cadastrar_processo_http(page, dados: dict, cad_api) -> dict:
    """Cria o processo pelo form. cad_api = LegalOneApiCadastro (client + resolver).
    Retorno igual ao cadastro pela API: {sucesso, id, erro}, mais
    bloqueado=True quando e regra de negocio (nao cair no robo)."""
    from legalone_api_payload import build_lawsuit_payload

    client, cnj = cad_api.client, dados.get("cnj")
    try:
        payload = build_lawsuit_payload(
            dados, cad_api.resolver, pedidos=cad_api._extrair_pedidos(dados),
            default_status_id=cad_api.default_status_id, default_office_id=cad_api.default_office_id)
        if buscar_processo(client, cnj):
            # O robo sabe tratar "ja cadastrado" (log, pasta, sem tarefas novas).
            return {"sucesso": False, "id": None, "erro": "Processo ja existe no Legal One"}

        contrato = dados.get("contrato_honorarios") or dados.get("negociacao_contrato") or ""
        r = page.context.request.get(LOOKUP_CONTRATO, params={"term": contrato, "pageSize": "20"})
        rows = ((r.json() or {}).get("Rows") or []) if r.ok else []
        cli = _participante(payload, "Customer").get("contactId")
        contrato_row = escolher_contrato(rows, contrato, cli)

        campos, area = montar_campos(dados, payload, contrato_row)
        page.goto(CREATE_URL, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_selector('[name="NumeroCNJ"]', state="attached", timeout=60000)
        faltou = page.evaluate(JS_FILL, {"campos": campos, "area": str(area)})
        if faltou:
            return {"sucesso": False, "id": None, "erro": f"Form mudou, campos ausentes: {faltou}"}
        body = page.evaluate(JS_SERIALIZE)
        resp = page.context.request.post(EDIT_URL, data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded", "Referer": CREATE_URL})
        erros = erros_da_resposta(resp.text())
        criado = buscar_processo(client, cnj)
        novo_id = criado.get("id")
        if not novo_id:
            return {"sucesso": False, "id": None,
                    "erro": "Form nao criou o processo: " + ("; ".join(erros) or f"HTTP {resp.status}")}
    except CadastroBloqueado as e:
        return {"sucesso": False, "id": None, "erro": str(e), "bloqueado": True}
    except Exception as e:
        logger.exception("[HTTP] Falha no cadastro CNJ=%s", cnj)
        return {"sucesso": False, "id": None, "erro": f"{type(e).__name__}: {e}"}

    logger.info("[HTTP] Processo criado id=%s (contrato %s)", novo_id, contrato_row["Value"])
    resultado = {"sucesso": True, "id": novo_id, "erro": None, "pasta": criado.get("folder")}
    extras = {k: payload[k] for k in CAMPOS_PATCH if k in payload}
    if extras:
        status, body = client.patch_json(f"Lawsuits/{novo_id}", extras)
        if not 200 <= status < 300:
            # O processo existe; o resto (valor, pedidos...) fica para conferencia manual.
            resultado["aviso"] = f"Criado, mas PATCH de {sorted(extras)} falhou: HTTP {status} {str(body)[:300]}"
            logger.warning("[HTTP] %s", resultado["aviso"])
    return resultado
