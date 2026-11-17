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

Divisao de trabalho: o form cria so o esqueleto obrigatorio (com contrato e
centro de custo, que a API recusa); titulo, tipo de acao, valores e pedidos vao
pela API oficial em seguida, e a capa e conferida por GET.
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

# O form so cria o ESQUELETO: os campos com * na tela (lidos ao vivo 17/11/2026:
# status, pasta, cliente+posicao, contrario, responsavel+posicao, natureza,
# escritorios, contrato, centro de custo e os 2 personalizados). Todo o resto vai
# pela API oficial logo depois, para depender o minimo possivel da tela.
# Dois PATCHes porque o PATCH e atomico: um id ruim nos pedidos nao pode
# derrubar o titulo e o tipo de acao.
PATCH_CAPA = ("title", "actionTypeId", "distributionDate", "oldNumber", "phaseId", "courtId")
PATCH_EXTRAS = (
    "MonetaryAmountType", "monetaryAmount", "claims", "contingency", "probabilityType",
    "probability", "resultDate", "risk", "result",
)
# Conferidos depois do PATCH (valores simples, comparaveis 1 a 1).
CONFERIR = ("title", "actionTypeId")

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
    # O form nao tem posicao do contrario (so cliente e responsavel), conferido ao vivo 29/10.
    if resp.get("contactId"):
        campos["Responsavel.EnvolvidoId"] = resp["contactId"]
        if resp.get("positionId"):
            campos["Responsavel.PosicaoEnvolvidoId"] = resp["positionId"]
    # Titulo, tipo de acao e data de distribuicao nao sao obrigatorios na tela:
    # vao pela API oficial (PATCH_CAPA), nao pelo form.
    for form, api in (("NaturezaId", "natureId"), ("StatusId", "statusId"),
                      ("EscritorioResponsavelId", "responsibleOfficeId"),
                      ("EscritorioOrigemId", "originOfficeId")):
        if payload.get(api):
            campos[form] = payload[api]
    return {k: str(v) for k, v in campos.items()}, area


def completar_pela_api(client, novo_id, payload: dict) -> list[str]:
    """PATCH da capa e dos extras pela API oficial e conferencia da capa.
    Devolve avisos; o processo ja existe, entao nada aqui desfaz o cadastro."""
    avisos = []
    for nome, chaves in (("capa", PATCH_CAPA), ("extras", PATCH_EXTRAS)):
        parte = {k: payload[k] for k in chaves if k in payload}
        if not parte:
            continue
        status, body = client.patch_json(f"Lawsuits/{novo_id}", parte)
        if not 200 <= status < 300:
            avisos.append(f"Criado, mas PATCH {nome} {sorted(parte)} falhou: HTTP {status} {str(body)[:300]}")
    esperado = {k: payload[k] for k in CONFERIR if k in payload}
    if esperado:
        lido = client.get_json(f"Lawsuits/{novo_id}", {"$select": ",".join(["id", *esperado])}) or {}
        if "id" not in lido:
            avisos.append("Criado, mas nao deu para conferir a capa pela API")
        else:
            avisos += [f"Conferencia: {k} gravado {lido.get(k)!r}, esperado {v!r}"
                       for k, v in esperado.items() if lido.get(k) != v]
    for a in avisos:
        logger.warning("[HTTP] %s", a)
    return avisos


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
    # O processo existe; o que a API nao gravar fica para conferencia manual.
    avisos = completar_pela_api(client, novo_id, payload)
    if avisos:
        resultado["aviso"] = " | ".join(avisos)
    return resultado
