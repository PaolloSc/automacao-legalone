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
import json
import logging
import re
import unicodedata
import uuid
from urllib.parse import parse_qsl, urlencode

logger = logging.getLogger("LEGALONE_HTTP")

BASE = "https://carvalhofurtadoadv.novajus.com.br"
CREATE_URL = BASE + "/processos/processos/create"
EDIT_URL = BASE + "/processos/Processos/Edit"
LOOKUP_CONTRATO = BASE + "/contratos/Negociacoes/LookupNegociacoesGrid"

# Centro de custo (Areas[...].AreaId) acompanha a natureza (spike 23/10). A
# natureza e texto livre do Copilot ("Tributário", "Reclamacao Trabalhista",
# "Civel"), por isso casa por radical. Outra natureza = robo (nao adivinhar).
# "ordin"/"procedimento comum": o agente as vezes manda o tipo de acao no lugar da area; sao civeis.
AREA_POR_NATUREZA = {"tribut": 15, "trabalh": 12, "civ": 6, "ordin": 6, "procedimento comum": 6, "empresari": 21}   # 21 = area Empresarial (GET /areas, 16/12)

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
PATCH_CAPA = ("title", "actionTypeId", "distributionDate", "oldNumber", "phaseId")
# Localizacao em PATCH proprio: um id de cidade/comarca ruim nao derruba a capa.
PATCH_LOCAL = ("courtId", "justiceId", "levelId", "stateId", "cityId", "jurisdictionId",
               "courtPanel", "courtPanelNumberText", "procedure")
PATCH_EXTRAS = (
    "MonetaryAmountType", "monetaryAmount", "contingency", "probabilityType",
    "probability", "resultDate", "risk", "result",
)
# Conferidos depois do PATCH (valores simples, comparaveis 1 a 1).
CONFERIR = ("title", "actionTypeId")

# Contrario sem cadastro e criado pela API oficial (POST /individuals ou
# /companies; testado ao vivo 17/11/2026), nao pelo robo. A API exige CPF/CNPJ
# OU uma justificativa (`reason`). Sem documento, decide PJ pelo nome.
MOTIVO_SEM_DOCUMENTO = "CPF/CNPJ nao informado no Copilot - cadastro automatico"
_MARCA_PJ = re.compile(
    r"\b(ltda|eireli|epp|banco|cia|companhia|uniao|fazenda|municipio|prefeitura|"
    r"instituto|fundacao|associacao|cooperativa|ministerio|caixa|condominio|sindicato|"
    r"inss|estado de|distrito federal|empresa|comercio|industria|servicos)\b")
# "S.A." / "S/A" / "SA" no texto ORIGINAL e em maiuscula: "Sá" (sobrenome) nao casa.
_SA = re.compile(r"\bS\s?[./]?\s?A\.?(?=[\s,)]|$)")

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
    if not dono:  # 'Pro bono' e contrato coringa: vale para qualquer cliente (regra do usuario, 02/12/2026)
        dono = [r for r in achados if _norm(r.get("ContratanteText")) == "pro bono"]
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
    if not payload.get("natureId"):  # sem ela o form so responde "Campo obrigatório."
        raise ValueError(f"Natureza nao resolvida no Legal One: {dados.get('natureza')!r}")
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
    for nome, chaves in (("capa", PATCH_CAPA), ("local", PATCH_LOCAL), ("extras", PATCH_EXTRAS)):
        parte = {k: payload[k] for k in chaves if k in payload}
        if not parte:
            continue
        status, body = client.patch_json(f"Lawsuits/{novo_id}", parte)
        if not 200 <= status < 300:
            avisos.append(f"Criado, mas PATCH {nome} {sorted(parte)} falhou: HTTP {status} {str(body)[:300]}")
    # Pedidos e campos personalizados tem rota propria (testado no 9196, 03/12/2026).
    for claim in payload.get("claims", []):
        status, body = client.post_json(f"Lawsuits/{novo_id}/claims", claim)
        if not 200 <= status < 300:
            avisos.append(f"Criado, mas pedido {claim['claim']['id']} falhou: HTTP {status} {str(body)[:200]}")
    if payload.get("customFields"):
        linhas = {c.get("customFieldId"): c.get("id") for c in
                  (client.get_json(f"Lawsuits/{novo_id}/customfields") or {}).get("value") or []}
        for campo in payload["customFields"]:
            linha = linhas.get(campo["customFieldId"])
            valor = {k: v for k, v in campo.items() if k != "customFieldId"}
            status, body = (client.patch_json(f"Lawsuits/{novo_id}/customfields/{linha}", valor) if linha
                            else client.post_json(f"Lawsuits/{novo_id}/customfields", campo))
            if not 200 <= status < 300:
                avisos.append(f"Criado, mas campo {campo['customFieldId']} falhou: HTTP {status} {str(body)[:200]}")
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


def eh_pessoa_juridica(nome: str, documento: str = "") -> bool:
    digitos = re.sub(r"\D", "", documento or "")
    if len(digitos) in (11, 14):
        return len(digitos) == 14
    return bool(_SA.search(nome or "") or _MARCA_PJ.search(re.sub(r"[.,]", "", _norm(nome))))


_CONECTIVOS = {"de", "da", "do", "das", "dos", "e"}
# Sufixos societarios ignorados na comparacao: "Claro S/A" == "Claro S.A.".
_SUFIXO_PJ = re.compile(r"(?:\s+(?:s\s?a|s\s?c|ltda|me|epp|eireli|cia))+$")


def _chave_nome(nome: str, tirar_papel: bool = False) -> str:
    """Nome comparavel: sem caixa, acento, pontuacao e sufixo societario.
    tirar_papel: so para o nome do Forms ("Fulano (Reclamante)"); no Legal One
    o parentese faz parte do nome ("União Federal (Fazenda Nacional)")."""
    from legalone_field_resolver import _normalize
    if tirar_papel:
        nome = re.sub(r"\s*\([^)]*\)\s*$", "", str(nome or ""))
    return _SUFIXO_PJ.sub("", _normalize(nome)).strip()


def _tokens(chave: str) -> set[str]:
    return {t for t in chave.split() if len(t) > 1 and t not in _CONECTIVOS}


def procurar_contato(client, nome: str, doc: str = "") -> int | None:
    """Confere na API oficial se o contato ja existe ANTES de criar.

    1. Documento (a API guarda formatado: so o valor com pontuacao casa).
    2. Nome: busca pelas palavras (a API ignora caixa e acento, mas nao
       pontuacao, entao "Claro S/A" direto nao acha "Claro S.A.") e compara
       aqui ignorando pontuacao e sufixo societario.
    Nome parecido mas nao igual ("Bruno Martins" x "Bruno Drumond Martins") e
    bloqueio: escolher o contato errado poe a parte errada no processo, e criar
    duplica o cadastro. Quem decide e a equipe (informar o CPF/CNPJ no Forms).
    """
    from difflib import SequenceMatcher
    from legalone_field_resolver import _mascarar_documento

    if len(doc) in (11, 14):
        achou = (client.get_json("Contacts", {"$filter": f"identificationNumber eq '{_mascarar_documento(doc)}'",
                                              "$select": "id,name"}) or {}).get("value") or []
        if achou:
            return achou[0]["id"]

    chave = _chave_nome(nome, tirar_papel=True)
    tokens = _tokens(chave)
    if not tokens:
        return None
    busca = sorted(tokens, key=len, reverse=True)[:3]
    filtro = " and ".join(f"contains(name,'{t}')" for t in busca)
    linhas, skip = [], 0
    while skip < 300:
        j = client.get_json("Contacts", {"$filter": filtro, "$select": "id,name,identificationNumber",
                                         "$top": "30", "$skip": str(skip)})
        if "value" not in (j or {}):
            raise RuntimeError("API indisponivel para conferir se o contrario ja existe")
        linhas += j["value"]
        if len(j["value"]) < 30:
            break
        skip += 30

    def doc_bate(linha):  # contato com OUTRO documento e outra pessoa (homonimo)
        outro = re.sub(r"\D", "", linha.get("identificationNumber") or "")
        return not (doc and outro and outro != doc)

    candidatos = [l for l in linhas if doc_bate(l)]
    iguais = [l for l in candidatos if _chave_nome(l.get("name")) == chave]
    if len(iguais) == 1:
        return iguais[0]["id"]

    def parecido(linha):
        outra = _chave_nome(linha.get("name"))
        t = _tokens(outra)
        return bool(t) and (tokens <= t or t <= tokens or SequenceMatcher(None, chave, outra).ratio() >= 0.9)

    parecidos = iguais or [l for l in candidatos if parecido(l)]
    if parecidos:
        lista = "; ".join(f"'{l['name']}' (id {l['id']})" for l in parecidos[:5])
        raise CadastroBloqueado(
            f"Contrario '{nome}' parece ja cadastrado como {lista}. Confirme qual e e informe "
            "o CPF/CNPJ do contrario no Copilot para nao duplicar o contato.")
    return None


def _garantir_contato(client, resolver, nome: str, doc: str, rotulo: str, criados: list | None = None):
    """Acha o contato na API oficial ou, se nao existir, cria. -> id. RuntimeError se a API nao criar
    (cai no robo); CadastroBloqueado se houver contato parecido (a equipe decide)."""
    from legalone_field_resolver import _mascarar_documento, _normalize

    contato = procurar_contato(client, nome, doc)
    if contato:
        logger.info("[HTTP] %s %r ja existe (id=%s) - reaproveitado", rotulo, nome, contato)
    else:
        corpo = {"name": nome}
        if len(doc) in (11, 14):
            corpo["identificationNumber"] = _mascarar_documento(doc)
        else:
            corpo["reason"] = MOTIVO_SEM_DOCUMENTO
        recurso = "Companies" if eh_pessoa_juridica(nome, doc) else "Individuals"
        status, body = client.post_json(recurso, corpo)
        contato = body.get("id") if isinstance(body, dict) else None
        if not (200 <= status < 300 and contato):
            raise RuntimeError(f"API nao criou o {rotulo.lower()} {nome!r} ({recurso}): HTTP {status} {str(body)[:200]}")
        logger.info("[HTTP] %s %r criado pela API (%s id=%s)", rotulo, nome, recurso, contato)
        if criados is not None:
            criados.append({"rota": f"{recurso}/{contato}", "id": contato, "nome": nome, "doc": doc})
    # O resolver e reaproveitado entre processos e guardou "nao encontrado":
    # sem isto, o proximo processo com o mesmo contato procuraria/criaria de novo.
    cache = getattr(resolver, "_lookup_cache", None)
    if isinstance(cache, dict):
        cache[f"name:{_normalize(nome)}"] = contato
        if doc:
            cache[doc] = contato
    return contato


def _sem_papel(nome) -> str:
    return re.sub(r"\s*\([^)]*\)\s*$", "", str(nome or "")).strip()   # "Fulano (Autor)" -> "Fulano"


def garantir_contrario_pela_api(client, resolver, dados: dict, criados: list | None = None) -> dict:
    """Contrario: acha ou cria. Devolve o participante pronto para o payload."""
    from legalone_api_payload import _doc_contrario, _posicao_contrario

    nome = _sem_papel(dados.get("contrario"))
    if not nome:
        raise ValueError("Contrario principal ausente no Copilot")
    contato = _garantir_contato(client, resolver, nome, re.sub(r"\D", "", _doc_contrario(dados)), "Contrario", criados)
    participante = {"contactId": contato, "isMainParticipant": True, "type": "OtherParty"}
    posicao = resolver.resolve_posicao(_posicao_contrario(dados))
    if posicao:
        participante["positionId"] = posicao
    return participante


def garantir_cliente_pela_api(client, resolver, dados: dict, criados: list | None = None) -> dict:
    """Cliente que nao esta nos contatos: acha ou cria pela API (o navegador demora e quebra).
    So' e' chamado depois de o contrato permitir um cliente novo (nao deixa contato orfao)."""
    from legalone_api_payload import _doc_cliente, _normalizar_posicao, _posicao_cliente

    nome = _sem_papel(dados.get("cliente"))
    contato = _garantir_contato(client, resolver, nome, re.sub(r"\D", "", _doc_cliente(dados)), "Cliente", criados)
    participante = {"contactId": contato, "isMainParticipant": True, "type": "Customer"}
    posicao = resolver.resolve_posicao(_normalizar_posicao(_posicao_cliente(dados)))
    if posicao:
        participante["positionId"] = posicao
    return participante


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


def _desfazer_contatos(client, resolver, criados: list) -> list[str]:
    """Apaga os contatos criados nesta execucao (o processo nao saiu). -> rotas que NAO foram apagadas."""
    restaram = []
    cache = getattr(resolver, "_lookup_cache", None)
    for c in reversed(criados):
        status = client.delete_json(c["rota"])
        if status in (200, 202, 204, 404):
            logger.info("[HTTP] Contato %s desfeito (o processo nao saiu)", c["rota"])
            if isinstance(cache, dict):
                for k in [k for k, v in cache.items() if v == c["id"]]:
                    del cache[k]
        else:
            logger.error("[HTTP] Nao consegui apagar o contato %s (HTTP %s)", c["rota"], status)
            restaram.append(c["rota"])
    return restaram


def cadastrar_processo_http(page, dados: dict, cad_api,
                            _atrasos_pos_post: tuple[float, ...] = (0.0, 2.0, 3.0),
                            _sleep=None) -> dict:
    """Atomico: se o processo nao sai (FALHOU_ANTES/BLOQUEADO), os contatos criados aqui sao apagados.
    INCERTO nao apaga (o processo pode existir e usar os contatos). Ver _cadastrar_processo_http."""
    criados: list = []
    res = _cadastrar_processo_http(page, dados, cad_api, criados, _atrasos_pos_post, _sleep)
    if criados and not res.get("sucesso") and res.get("estado") in ("FALHOU_ANTES", "BLOQUEADO"):
        restaram = _desfazer_contatos(cad_api.client, cad_api.resolver, criados)
        if restaram:
            res["erro"] = f"{res.get('erro')} | contato(s) criado(s) e NAO apagado(s), apagar a mao: {', '.join(restaram)}"
    return res


def _cadastrar_processo_http(page, dados: dict, cad_api, criados: list,
                             _atrasos_pos_post: tuple[float, ...] = (0.0, 2.0, 3.0),
                             _sleep=None) -> dict:
    """Cria o processo pelo form. cad_api = LegalOneApiCadastro (client + resolver).
    Retorno: {sucesso, estado, id, erro}, mais pasta/aviso/bloqueado/payload.
    estado: OK | FALHOU_ANTES | INCERTO | BLOQUEADO."""
    import time as _time
    from legalone_api_payload import build_lawsuit_payload

    dormir = _sleep or _time.sleep
    client, cnj = cad_api.client, dados.get("cnj")
    fora, enviado, payload = [], False, None
    try:
        payload = build_lawsuit_payload(
            dados, cad_api.resolver, pedidos=cad_api._extrair_pedidos(dados),
            default_status_id=cad_api.default_status_id, default_office_id=cad_api.default_office_id,
            pedidos_fora=fora)
        if buscar_processo(client, cnj):
            # O robo sabe tratar "ja cadastrado" (log, pasta, sem tarefas novas).
            return {"sucesso": False, "estado": "FALHOU_ANTES", "id": None,
                    "erro": "Processo ja existe no Legal One"}

        contrato = dados.get("contrato_honorarios") or dados.get("negociacao_contrato") or ""
        r = page.context.request.get(LOOKUP_CONTRATO, params={"term": contrato, "pageSize": "20"},
                                    headers={"X-Requested-With": "XMLHttpRequest"})  # sem ele volta HTML
        rows = ((r.json() or {}).get("Rows") or []) if r.ok else []
        cli = _participante(payload, "Customer").get("contactId")
        if not cli and dados.get("cliente"):
            # Cliente novo: so' um contrato "Pro bono" (coringa) pode ser dele; qualquer outro e' de outro
            # cliente e bloqueia ANTES de criar o contato (nao deixa orfao).
            escolher_contrato(rows, contrato, None)
            novo = garantir_cliente_pela_api(client, cad_api.resolver, dados, criados)
            payload.setdefault("participants", []).append(novo)
            cli = novo["contactId"]
        contrato_row = escolher_contrato(rows, contrato, cli)

        # So depois de passar pela duplicidade e pelo contrato: caso bloqueado
        # nao deixa contato orfao no Legal One.
        if dados.get("contrario") and not _participante(payload, "OtherParty"):
            payload.setdefault("participants", []).append(
                garantir_contrario_pela_api(client, cad_api.resolver, dados, criados))

        campos, area = montar_campos(dados, payload, contrato_row)
        page.goto(CREATE_URL, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_selector('[name="NumeroCNJ"]', state="attached", timeout=60000)
        faltou = page.evaluate(JS_FILL, {"campos": campos, "area": str(area)})
        if faltou:
            return {"sucesso": False, "estado": "FALHOU_ANTES", "id": None,
                    "erro": f"Form mudou, campos ausentes: {faltou}"}
        body = page.evaluate(JS_SERIALIZE)
        enviado = True
        resp = page.context.request.post(EDIT_URL, data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded", "Referer": CREATE_URL})
        erros = erros_da_resposta(resp.text())
        atrasos = (0.0,) if erros else (_atrasos_pos_post or (0.0,))
        criado = {}
        for espera in atrasos:
            if espera and espera > 0:
                dormir(espera)
            criado = buscar_processo(client, cnj)
            if criado.get("id"):
                break
        novo_id = criado.get("id")
        if not novo_id:
            if erros:
                return {"sucesso": False, "estado": "FALHOU_ANTES", "id": None,
                        "erro": "Form nao criou o processo: " + "; ".join(erros)}
            return {"sucesso": False, "estado": "INCERTO", "id": None, "payload": payload,
                    "erro": f"Form nao confirmou criacao do processo: HTTP {resp.status}"}
    except CadastroBloqueado as e:
        return {"sucesso": False, "estado": "BLOQUEADO", "id": None, "erro": str(e), "bloqueado": True}
    except Exception as e:
        logger.exception("[HTTP] Falha no cadastro CNJ=%s", cnj)
        res_err = {"sucesso": False, "estado": "INCERTO" if enviado else "FALHOU_ANTES",
                   "id": None, "erro": f"{type(e).__name__}: {e}"}
        if enviado and payload is not None:
            res_err["payload"] = payload
        return res_err

    logger.info("[HTTP] Processo criado id=%s (contrato %s)", novo_id, contrato_row["Value"])
    resultado = {"sucesso": True, "estado": "OK", "id": novo_id, "erro": None, "pasta": criado.get("folder")}
    # O processo existe; o que a API nao gravar fica para conferencia manual.
    avisos = completar_pela_api(client, novo_id, payload)
    sugerir = getattr(cad_api.resolver, "sugerir_pedido", lambda *a: None)
    for nome in fora:
        perto = sugerir(nome, payload.get("natureId"))
        avisos.append(f"Pedido {nome!r} nao existe no catalogo do Legal One: NAO cadastrado, conferir na peticao"
                      + (f" (mais proximo no catalogo: {perto!r})" if perto else ""))
    if avisos:
        resultado["aviso"] = " | ".join(avisos)
    return resultado


# ── Trocar o contrato de honorario de um processo JA criado ─────────────────
# A API oficial nao tem campo de contrato (parecer item 10); so a tela. Capturado ao vivo
# em 09/12/2026 no processo de teste 9196: salvar a edicao devolve um AVISO ("pode alterar o
# valor das horas trabalhadas"); a troca so vale no 2o envio, com o form que o servidor
# devolveu + ConfirmationViewModel.HasConfirmed=True. O form devolvido perde o que a tela
# marca por JS (ex.: Tipo judicial), por isso o 2o envio completa com os campos do 1o.
# ATENCAO: cada troca dispara o recalculo das horas trabalhadas do processo no Legal One.
EDIT_PROCESSO_URL = BASE + "/processos/processos/edit/{}"
JS_LER_CONTRATO = """() => {
  const g = n => (document.querySelector(`[name="${n}"]`) || {}).value;
  return {id: g('NegociacaoContratoHonorarioId'), texto: g('NegociacaoContratoHonorarioText')};
}"""
JS_TROCAR_CONTRATO = """async (novo) => {
  const trocar = (pares, extra) => pares.map(([k, v]) => [k,
    k === 'NegociacaoContratoHonorarioId' ? novo.id :
    k === 'NegociacaoContratoHonorarioText' ? novo.texto : (k in extra ? extra[k] : v)]);
  const post = async (url, pares) => {
    const r = await fetch(url, {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded'}, body: new URLSearchParams(pares)});
    return await r.text();
  };
  const form = document.querySelector('[name=NumeroCNJ]').form;
  const p1 = [...new FormData(form)].map(([k, v]) => [k, String(v)]);
  const t1 = await post(form.action, trocar(p1, {ButtonSave: '0'}));
  const campo2 = new DOMParser().parseFromString(t1, 'text/html').querySelector('[name=NumeroCNJ]');
  if (!campo2) return {ok: false, erro: 'resposta sem formulario'};
  const f2 = campo2.form;
  let p2 = [...new FormData(f2)].map(([k, v]) => [k, String(v)]);
  const tem = new Set(p2.map(([k]) => k));
  p2 = p2.concat(p1.filter(([k]) => !tem.has(k)));
  const t2 = await post(f2.action, trocar(p2, {ButtonSave: '0', 'ConfirmationViewModel.HasConfirmed': 'True'}));
  return {ok: /alterado com sucesso/i.test(t2), obrigatorio: /Campo obrigat/i.test(t2)};
}"""


def trocar_contrato_http(page, processo_id, contrato: str, cliente_id) -> dict:
    """Troca o contrato de honorario do processo pela tela. So troca por contrato do cliente do
    processo (ou o coringa Pro bono) e confere relendo a tela. Nunca levanta.
    Retorno: {sucesso, estado, erro, antes, depois}. estado: OK | JA_ESTAVA | BLOQUEADO | FALHOU."""
    try:
        r = page.context.request.get(LOOKUP_CONTRATO, params={"term": contrato, "pageSize": "20"},
                                    headers={"X-Requested-With": "XMLHttpRequest"})
        rows = ((r.json() or {}).get("Rows") or []) if r.ok else []
        alvo = escolher_contrato(rows, contrato, cliente_id)
    except CadastroBloqueado as e:
        return {"sucesso": False, "estado": "BLOQUEADO", "erro": str(e)}
    except Exception as e:
        return {"sucesso": False, "estado": "FALHOU", "erro": f"{type(e).__name__}: {e}"}
    url = EDIT_PROCESSO_URL.format(processo_id)
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_selector('[name="NumeroCNJ"]', state="attached", timeout=60000)
        antes = page.evaluate(JS_LER_CONTRATO)
        if str(antes.get("id")) == str(alvo["Id"]):
            return {"sucesso": True, "estado": "JA_ESTAVA", "erro": None, "antes": antes, "depois": antes}
        res = page.evaluate(JS_TROCAR_CONTRATO, {"id": str(alvo["Id"]), "texto": alvo["Value"]})
        page.goto(url, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_selector('[name="NumeroCNJ"]', state="attached", timeout=60000)
        depois = page.evaluate(JS_LER_CONTRATO)  # a tela relida e' a prova, nao a resposta do envio
        if str(depois.get("id")) == str(alvo["Id"]):
            logger.info("[HTTP] Contrato do processo %s: %s -> %s", processo_id, antes.get("texto"), depois.get("texto"))
            return {"sucesso": True, "estado": "OK", "erro": None, "antes": antes, "depois": depois}
        return {"sucesso": False, "estado": "FALHOU", "antes": antes, "depois": depois,
                "erro": f"troca nao pegou (campo obrigatorio: {res.get('obrigatorio')}, erro: {res.get('erro')})"}
    except Exception as e:
        logger.exception("[HTTP] Falha ao trocar o contrato do processo %s", processo_id)
        return {"sucesso": False, "estado": "FALHOU", "erro": f"{type(e).__name__}: {e}"}


# ── Tarefa com etapas pelo form interno (POST /tasks da API da 403) ─────────
# Capturado ao vivo em 26/11/2026 (reverse-api-engineer). Uma tarefa ("atividade")
# com uma etapa por pessoa, no painel "Gerenciar etapas"; ao salvar, o Legal One
# gera uma tarefa filha por etapa. O form pre-preenche por JS os envolvidos
# (solicitante = usuario logado, responsavel = o do processo) e os lembretes:
# por isso le o form na pagina, como o cadastro, e nao o HTML cru.

TAREFA_FORM_URL = BASE + "/processos/Tarefas/CreateCompromissoTarefa"
TAREFA_EDIT_URL = BASE + "/processos/Tarefas/Edit"
BUSCA_PROCESSO_URL = BASE + "/processos/processos/search"
LOOKUP_USUARIO = BASE + "/config/Usuarios/LookupUsuarioAtivos"
TAREFAS_DO_PROCESSO = BASE + "/processos/processos/DetailsCompromissosTarefas/{}"
JS_SERIALIZE_TAREFA = ("() => new URLSearchParams(new FormData("
                       "document.querySelector('[name=Descricao]').form)).toString()")
JS_ENVOLVIDOS_PRONTOS = ("() => [...document.querySelectorAll("
                         "'[name^=\"Envolvidos[\"][name$=\"].EnvolvidoId\"]')].some(e => e.value)")
_GRUPO = re.compile(r"^(Envolvidos|Lembretes)\[([^\]]+)\]\.(.+)$")
_INDICE = re.compile(r"^(Envolvidos|Lembretes)\.Index$")


def id_processo_pela_tela(request, cnj: str) -> int | None:
    """Id interno do processo pela busca da tela (o resultado vem num JSON no HTML)."""
    r = request.get(BUSCA_PROCESSO_URL, params={"Search": cnj, "IsSearchExecutedByUser": "True"})
    m = re.search(r"navigation\.create\('(\[.*?\])'", r.text(), re.S) if r.ok else None
    itens = json.loads(m.group(1)) if m else []
    return itens[0]["Id"] if len(itens) == 1 else None


def id_usuario(request, nome: str) -> int:
    """Nome exato: a busca e por trecho ("Maria" traz 3 pessoas)."""
    r = request.get(LOOKUP_USUARIO, params={"term": nome, "pageSize": "10"})
    rows = ((r.json() or {}).get("Rows") or []) if r.ok else []
    iguais = [x for x in rows if _norm(x.get("Value")) == _norm(nome)]
    if len(iguais) != 1:
        raise ValueError(f"Usuario {nome!r} nao encontrado (ou ambiguo) no Legal One")
    return iguais[0]["Id"]


def campos_etapa(nome: str, responsavel: str, responsavel_id: int, conclusao: str) -> list[tuple]:
    """Uma etapa (Steps[guid]). Prazo (DeadlineCount) e obrigatorio; prazo fatal = conclusao."""
    g = str(uuid.uuid4())
    p = f"Steps[{g}]"
    return [("Steps.Index", g), (f"{p}._Index", p), (f"{p}.Id", ""), (f"{p}.Description", nome),
            (f"{p}.TypeText", "Publicação / Verificação"), (f"{p}.TypeId", "subtipo_334"),
            (f"{p}.DeadlineOperation", "0"), (f"{p}.DeadlineCount", "0"), (f"{p}.DeadlineType", "0"),
            (f"{p}.ExpectedCompletionDate", conclusao), (f"{p}.Deadline", conclusao),
            (f"{p}.ResponsableText", responsavel), (f"{p}.ResponsableId", str(responsavel_id))]


def envolvidos_so_solicitante_e(campos: list[tuple], novo_id: int, novo_nome: str) -> list[tuple]:
    """Na tarefa ficam so o solicitante (usuario logado) e `novo` no lugar do
    responsavel que a tela pre-preenche (o do processo), com os lembretes dele.
    Qualquer outra linha de envolvido/lembrete sai (pedido do usuario em 26/11)."""
    ids, solicitante = {}, None
    for k, v in campos:
        m = _GRUPO.match(k)
        if m and m.group(3) == "EnvolvidoId":
            ids[m.group(1, 2)] = v
        elif m and m.group(1) == "Envolvidos" and m.group(3) == "IsSolicitante" and v == "true":
            solicitante = m.group(1, 2)
    sol_id = ids.get(solicitante)
    outros = [c for c in ids if c[0] == "Envolvidos" and c != solicitante and ids[c]]
    trocar = {outros[0]} if outros else set()
    if outros and ids[outros[0]] != sol_id:
        trocar |= {c for c in ids if c[0] == "Lembretes" and ids[c] == ids[outros[0]]}
    manter = trocar | {c for c in ids if c == solicitante or (c[0] == "Lembretes" and ids[c] and ids[c] == sol_id)}

    saida = []
    for k, v in campos:
        mi = _INDICE.match(k)
        if mi:
            if (mi.group(1), v) in manter:
                saida.append((k, v))
            continue
        m = _GRUPO.match(k)
        if m:
            chave = m.group(1, 2)
            if chave not in manter:
                continue
            if chave in trocar and m.group(3) in ("EnvolvidoId", "EnvolvidoEfetivoId"):
                v = str(novo_id)
            elif chave in trocar and m.group(3) == "EnvolvidoText":
                v = novo_nome
        saida.append((k, v))
    return saida


def criar_tarefa_http(page, cnj: str, descricao: str, inicio: str, conclusao: str,
                      etapas: list[dict]) -> dict:
    """Cria a tarefa com etapas. etapas = [{"nome", "responsavel"}] (nome completo
    do usuario); o 1o responsavel vira o responsavel da tarefa. Datas dd/mm/aaaa.

    estado: OK | FALHOU_ANTES (nada gravado: pode cair no navegador) | INCERTO
    (POST enviado sem confirmacao: NAO repetir, criar tarefa nao e idempotente).
    """
    req, enviado = page.context.request, False
    try:
        proc = id_processo_pela_tela(req, cnj)
        if not proc:
            return {"estado": "FALHOU_ANTES", "erro": f"Processo {cnj} nao achado (ou mais de um) na busca"}
        lista = TAREFAS_DO_PROCESSO.format(proc)

        def existe() -> bool:
            return descricao in _html.unescape(req.get(lista).text())

        if existe():  # reprocessamento: nao duplica
            return {"estado": "OK", "erro": None, "aviso": "tarefa ja existia"}
        ids = {e["responsavel"]: id_usuario(req, e["responsavel"]) for e in etapas}

        page.goto(f"{TAREFA_FORM_URL}?parentId={proc}&tipoContexto=1",
                  wait_until="domcontentloaded", timeout=90000)
        page.wait_for_function(JS_ENVOLVIDOS_PRONTOS, timeout=30000)
        trocas = {"Descricao": descricao, "DtInicial": inicio, "DtFinal": conclusao}
        campos = [(k, trocas.get(k, v)) for k, v in parse_qsl(page.evaluate(JS_SERIALIZE_TAREFA),
                                                              keep_blank_values=True)
                  if not k.startswith("Steps") and k != "RecoverySteps"]
        primeiro = etapas[0]["responsavel"]
        campos = envolvidos_so_solicitante_e(campos, ids[primeiro], primeiro)
        steps = [c for e in etapas for c in campos_etapa(e["nome"], e["responsavel"], ids[e["responsavel"]], conclusao)]
        body = urlencode([("RecoverySteps", "True"), *steps, *campos])

        enviado = True
        resp = req.post(TAREFA_EDIT_URL, data=body, max_redirects=0, headers={
            "Content-Type": "application/x-www-form-urlencoded", "Referer": TAREFA_FORM_URL})
        if existe():
            logger.info("[HTTP] Tarefa criada no processo %s (%d etapas)", proc, len(etapas))
            return {"estado": "OK", "erro": None}
        # O LegalOne tambem retorna 200 ao gravar. Um erro no HTML ajuda na
        # conferencia manual, mas nao prova que nenhuma tarefa foi criada.
        erros = erros_da_resposta(resp.text()) if resp.status == 200 else []
        motivo = f"HTTP {resp.status}; tarefa nao confirmada no processo"
        if erros:
            motivo += ": " + "; ".join(erros)
        return {"estado": "INCERTO", "erro": motivo}
    except Exception as e:
        logger.exception("[HTTP] Falha na tarefa CNJ=%s", cnj)
        return {"estado": "INCERTO" if enviado else "FALHOU_ANTES", "erro": f"{type(e).__name__}: {e}"}


# ---------- Arquivamento completo via form HTTP (/processos/Processos/Edit/{id}) ----------

LOOKUP_STATUS = BASE + "/config/StatusProcesso/LookupStatus"
LOOKUP_FASE = BASE + "/config/FaseProcesso/LookupFase"
LOOKUP_TIPO_RESULTADO = BASE + "/config/TipoResultado/LookupTipoResultado"
LOOKUP_RESULTADO = BASE + "/config/Resultados/LookupResultado"
LOOKUP_MOTIVO_RESULTADO = BASE + "/config/ReasonForResult/LookupReasonForResult"

# Classificacao individual de pedidos exige a grade de pedidos na tela:
# se presente, a operacao inteira vai pelo navegador (Regra 3).
CAMPOS_ARQUIVAMENTO_SO_NAVEGADOR = (
    "situacao_pedido",
    "valor_deferido_por_pedido",
    "valor_total_deferido",
)

JS_FILL_ALTERACAO = """(v) => {
  const faltou = [];
  for (const [k, val] of Object.entries(v.campos || {})) {
    const e = document.querySelector(`[name="${k}"]`);
    if (e) e.value = val; else faltou.push(k);
  }
  if (v.encerrado === true) {
    const cb = document.querySelector('input[type="checkbox"][name="IsEncerrado"], #IsEncerrado');
    if (cb) {
      cb.checked = true;
      cb.dispatchEvent(new Event('change', {bubbles: true}));
    } else {
      faltou.push('IsEncerrado');
    }
  }
  return faltou;
}"""


def _lookup_id_tela(page, url: str, texto: str) -> str | None:
    """Consulta um lookup da tela classica e retorna o Id do item com nome exato."""
    alvo = _norm(texto)
    if not alvo:
        return None
    r = page.context.request.get(
        url,
        params={"term": texto, "pageSize": "50"},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    rows = ((r.json() or {}).get("Rows") or []) if r.ok else []
    for row in rows:
        rotulo = row.get("Value") or row.get("Text") or row.get("Name") or row.get("Descricao")
        if _norm(rotulo) == alvo and row.get("Id") is not None:
            return str(row["Id"])
    return None


def arquivar_processo_http(page, dados: dict, cad_api,
                           _atrasos_pos_post: tuple[float, ...] = (0.0, 2.0, 3.0),
                           _sleep=None) -> dict:
    """Arquiva processo existente via form interno (/processos/Processos/Edit/{id}),
    marcando IsEncerrado=true e conferindo closed==True via GET /Lawsuits/{id}.
    Devolve {sucesso, estado, id, pasta, erro}."""
    import time as _time
    from legalone_api_payload import _achatar_dados, _tem_valor

    dormir = _sleep or _time.sleep
    d = _achatar_dados(dados or {})
    client, cnj = cad_api.client, str(d.get("cnj") or "")

    # Regra 3: classificacao por pedido exige a tela (nao perde dados silenciosamente).
    for campo in CAMPOS_ARQUIVAMENTO_SO_NAVEGADOR:
        if _tem_valor(d.get(campo)):
            return {"sucesso": False, "estado": "NAO_SE_APLICA", "id": None, "pasta": None,
                    "erro": f"Arquivamento com '{campo}' exige grade de pedidos na tela"}

    enviado = False
    try:
        proc = buscar_processo(client, cnj)
        proc_id = proc.get("id")
        if not proc_id:
            return {"sucesso": False, "estado": "FALHOU_ANTES", "id": None, "pasta": None,
                    "erro": f"Processo {cnj} nao encontrado na API para arquivamento"}

        resolver = cad_api.resolver
        status_id = (resolver.resolve_status("Arquivado") if hasattr(resolver, "resolve_status") else None)
        if not status_id:
            status_id = _lookup_id_tela(page, LOOKUP_STATUS, "Arquivado")
        if not status_id:
            return {"sucesso": False, "estado": "FALHOU_ANTES", "id": proc_id, "pasta": proc.get("folder"),
                    "erro": "Status 'Arquivado' nao resolvido"}

        campos: dict[str, str] = {"StatusId": str(status_id)}

        fase_id = (resolver.resolve_fase("Arquivado") if hasattr(resolver, "resolve_fase") else None)
        if not fase_id:
            fase_id = _lookup_id_tela(page, LOOKUP_FASE, "Arquivado")
        if fase_id:
            campos["FaseId"] = str(fase_id)

        # Previsao e resultado (quando informados)
        for chave_br, campo_form, fn_res, url_lk in (
            ("tipo_resultado", "TipoResultadoId", "resolve_result_type", LOOKUP_TIPO_RESULTADO),
            ("resultado", "ResultadoId", "resolve_result", LOOKUP_RESULTADO),
            ("motivo_resultado", "MotivoResultadoId", None, LOOKUP_MOTIVO_RESULTADO),
        ):
            val = d.get(chave_br)
            if _tem_valor(val):
                rid = (getattr(resolver, fn_res)(val) if fn_res and hasattr(resolver, fn_res) else None)
                if not rid:
                    rid = _lookup_id_tela(page, url_lk, str(val))
                if not rid:
                    return {"sucesso": False, "estado": "FALHOU_ANTES", "id": proc_id, "pasta": proc.get("folder"),
                            "erro": f"Campo '{chave_br}'={val!r} nao resolvido para arquivamento HTTP"}
                campos[campo_form] = str(rid)

        # Datas (a data de arquivamento responde por baixa e encerramento)
        data_arq = d.get("data_arquivamento") or d.get("data_encerramento")
        if _tem_valor(data_arq):
            campos["DataBaixa"] = str(data_arq).strip()
            campos["DataEncerramento"] = str(data_arq).strip()
        if _tem_valor(d.get("data_resultado") or d.get("data_julgamento")):
            campos["DataResultado"] = str(d.get("data_resultado") or d.get("data_julgamento")).strip()
        if _tem_valor(d.get("data_sentenca")):
            campos["DataSentenca"] = str(d.get("data_sentenca")).strip()
        if _tem_valor(d.get("motivo_encerramento")):
            campos["MotivoEncerramento"] = str(d.get("motivo_encerramento")).strip()

        # Arquivamento simples: honorarios a favor do escritorio vao no mesmo campo
        # ValorHonorarios.Value do form (conferido ao vivo em 14/12/2026). "Nao" = nao grava valor.
        hon_valor = d.get("valor_honorarios_favor_escritorio") or d.get("valor_honorarios")
        hon_sim = _norm(d.get("honorarios_favor_escritorio") or "sim")
        if _tem_valor(hon_valor) and hon_sim not in ("nao", "n"):
            campos["ValorHonorarios.Value"] = str(hon_valor).strip()

        edit_url = f"{EDIT_URL}/{proc_id}"
        page.goto(edit_url, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_selector("#IsEncerrado", state="attached", timeout=60000)
        faltou = page.evaluate(JS_FILL_ALTERACAO, {"campos": campos, "encerrado": True})
        if faltou:
            return {"sucesso": False, "estado": "FALHOU_ANTES", "id": proc_id, "pasta": proc.get("folder"),
                    "erro": f"Form de alteracao mudou, campos ausentes: {faltou}"}

        body = page.evaluate(JS_SERIALIZE)
        enviado = True
        resp = page.context.request.post(edit_url, data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded", "Referer": edit_url})
        erros = erros_da_resposta(resp.text())
        atrasos = (0.0,) if erros else (_atrasos_pos_post or (0.0,))
        lido = {}
        for espera in atrasos:
            if espera and espera > 0:
                dormir(espera)
            lido = client.get_json(f"Lawsuits/{proc_id}", {"$select": "id,folder,closed,statusId,closingDate"}) or {}
            if lido.get("closed") is True:
                logger.info("[HTTP] Processo %s arquivado (closed=True)", proc_id)
                return {
                    "sucesso": True, "estado": "OK", "id": proc_id,
                    "pasta": lido.get("folder") or proc.get("folder"), "erro": None,
                }
        if erros:
            return {"sucesso": False, "estado": "FALHOU_ANTES", "id": proc_id, "pasta": proc.get("folder"),
                    "erro": "Form nao arquivou o processo: " + "; ".join(erros)}
        return {"sucesso": False, "estado": "INCERTO", "id": proc_id, "pasta": proc.get("folder"),
                "erro": f"Arquivamento enviado (HTTP {resp.status}), mas API nao confirmou closed=True"}
    except Exception as e:
        logger.exception("[HTTP] Falha no arquivamento CNJ=%s", cnj)
        return {"sucesso": False, "estado": "INCERTO" if enviado else "FALHOU_ANTES",
                "id": None, "pasta": None, "erro": f"{type(e).__name__}: {e}"}


# ---------- Decisao via form HTTP (/processos/Processos/Edit/{id}) ----------

LOOKUP_RISCO = BASE + "/config/Riscos/LookupRisco"

# Campos de DECISAO que exigem grade de pedidos ou controles especificos na tela.
CAMPOS_DECISAO_HTTP_SO_NAVEGADOR = (
    "situacao_pedido",
    "valor_deferido_por_pedido",
    "valor_total_deferido",
    "terceirizacao_1",
    "terceirizacao_2",
    "pejotizacao",
    "cobranca_honorarios_sucumbenciais",
    "cobranca_honorarios_contratuais_exito",
    "houve_interposicao_recurso",
    "parte_recorrente",
    "custas",
    "motivo",
)


def _decisao_confirmada(lido: dict, esperados: dict[str, int | str]) -> bool:
    """Confere na leitura GET /Lawsuits/{id} se os campos-chave da decisao gravaram."""
    if not lido or not lido.get("id"):
        return False
    for chave, alvo in esperados.items():
        if chave in ("result", "resultType", "resultReason", "risk"):
            obj = lido.get(chave)
            if not isinstance(obj, dict) or str(obj.get("id")) != str(alvo):
                return False
        elif chave == "phaseId":
            if str(lido.get("phaseId")) != str(alvo):
                return False
        elif chave in ("resultDate", "decisionDate"):
            if not lido.get(chave):
                return False
    return True


def registrar_decisao_http(page, dados: dict, cad_api,
                           _atrasos_pos_post: tuple[float, ...] = (0.0, 2.0, 3.0),
                           _sleep=None) -> dict:
    """Registra decisao via form interno (/processos/Processos/Edit/{id}), cobrindo
    motivo_resultado e justificativas de honorarios que o PATCH da API nao cobre.
    Devolve {sucesso, estado, id, pasta, erro}."""
    import time as _time
    from legalone_api_payload import _achatar_dados, _tem_valor

    dormir = _sleep or _time.sleep
    d = _achatar_dados(dados or {})
    client, cnj = cad_api.client, str(d.get("cnj") or "")

    for campo in CAMPOS_DECISAO_HTTP_SO_NAVEGADOR:
        if _tem_valor(d.get(campo)):
            return {"sucesso": False, "estado": "NAO_SE_APLICA", "id": None, "pasta": None,
                    "erro": f"Decisao com '{campo}' exige tela completa (navegador)"}

    enviado = False
    try:
        proc = buscar_processo(client, cnj)
        proc_id = proc.get("id")
        if not proc_id:
            return {"sucesso": False, "estado": "FALHOU_ANTES", "id": None, "pasta": None,
                    "erro": f"Processo {cnj} nao encontrado na API para decisao"}

        resolver = cad_api.resolver
        campos: dict[str, str] = {}
        esperados: dict[str, int | str] = {}

        for chave_br, campo_form, chave_api, fn_res, url_lk in (
            ("tipo_resultado", "TipoResultadoId", "resultType", "resolve_result_type", LOOKUP_TIPO_RESULTADO),
            ("resultado", "ResultadoId", "result", "resolve_result", LOOKUP_RESULTADO),
            ("motivo_resultado", "MotivoResultadoId", "resultReason", None, LOOKUP_MOTIVO_RESULTADO),
            ("risco", "RiscoId", "risk", "resolve_risk", LOOKUP_RISCO),
            ("fase", "FaseId", "phaseId", "resolve_fase", LOOKUP_FASE),
        ):
            val = d.get(chave_br)
            if chave_br == "fase" and _tem_valor(val):
                val, fn_res = "Decisória", "resolve_fase"  # decisao sempre na fase Decisoria
            if _tem_valor(val):
                rid = (getattr(resolver, fn_res)(val) if fn_res and hasattr(resolver, fn_res) else None)
                if not rid:
                    rid = _lookup_id_tela(page, url_lk, str(val))
                if not rid:
                    return {"sucesso": False, "estado": "FALHOU_ANTES", "id": proc_id, "pasta": proc.get("folder"),
                            "erro": f"Campo '{chave_br}'={val!r} nao resolvido para decisao HTTP"}
                campos[campo_form] = str(rid)
                esperados[chave_api] = str(rid)

        if _tem_valor(d.get("data_resultado") or d.get("data_julgamento")):
            campos["DataResultado"] = str(d.get("data_resultado") or d.get("data_julgamento")).strip()
            esperados["resultDate"] = campos["DataResultado"]
        if _tem_valor(d.get("data_sentenca")):
            campos["DataSentenca"] = str(d.get("data_sentenca")).strip()
            esperados["decisionDate"] = campos["DataSentenca"]
        if _tem_valor(d.get("valor_acordo_condenacao")):
            campos["ValorAcordoCondenacao.Value"] = str(d["valor_acordo_condenacao"]).strip()
        if _tem_valor(d.get("valor_honorarios")):
            campos["ValorHonorarios.Value"] = str(d["valor_honorarios"]).strip()
        if _tem_valor(d.get("justificativa_nao_cobranca_honorarios_sucumbenciais")):
            campos[f"JustifiqueANaoCobrancaDeHonorariosSucumbenciais_ProcessoEntitySchema_p3665_o{proc_id}"] = str(
                d["justificativa_nao_cobranca_honorarios_sucumbenciais"]).strip()
        if _tem_valor(d.get("justificativa_nao_cobranca_honorarios_contratuais")):
            campos[f"JustifiqueANaoCobrancaDeHonorariosContratuaisDeExito_ProcessoEntitySchema_p3667_o{proc_id}"] = str(
                d["justificativa_nao_cobranca_honorarios_contratuais"]).strip()

        if not campos:
            return {"sucesso": False, "estado": "NAO_SE_APLICA", "id": proc_id, "pasta": proc.get("folder"),
                    "erro": "Nenhum campo de decisao preenchido para alteracao HTTP"}

        edit_url = f"{EDIT_URL}/{proc_id}"
        page.goto(edit_url, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_selector('[name="NumeroCNJ"]', state="attached", timeout=60000)
        faltou = page.evaluate(JS_FILL_ALTERACAO, {"campos": campos, "encerrado": False})
        if faltou:
            return {"sucesso": False, "estado": "FALHOU_ANTES", "id": proc_id, "pasta": proc.get("folder"),
                    "erro": f"Form de alteracao mudou, campos ausentes: {faltou}"}

        body = page.evaluate(JS_SERIALIZE)
        enviado = True
        resp = page.context.request.post(edit_url, data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded", "Referer": edit_url})
        erros = erros_da_resposta(resp.text())
        atrasos = (0.0,) if erros else (_atrasos_pos_post or (0.0,))
        select_campos = "id,folder,result,resultType,resultReason,resultDate,decisionDate,risk,phaseId"
        for espera in atrasos:
            if espera and espera > 0:
                dormir(espera)
            lido = client.get_json(f"Lawsuits/{proc_id}", {"$select": select_campos}) or {}
            if (not esperados and not erros and resp.status in (200, 302)) or (
                esperados and _decisao_confirmada(lido, esperados)
            ):
                logger.info("[HTTP] Decisao registrada no processo %s", proc_id)
                return {
                    "sucesso": True, "estado": "OK", "id": proc_id,
                    "pasta": lido.get("folder") or proc.get("folder"), "erro": None,
                }
        if erros:
            return {"sucesso": False, "estado": "FALHOU_ANTES", "id": proc_id, "pasta": proc.get("folder"),
                    "erro": "Form nao gravou decisao: " + "; ".join(erros)}
        return {"sucesso": False, "estado": "INCERTO", "id": proc_id, "pasta": proc.get("folder"),
                "erro": f"Decisao enviada (HTTP {resp.status}), mas API nao confirmou os campos gravados"}
    except Exception as e:
        logger.exception("[HTTP] Falha na decisao CNJ=%s", cnj)
        return {"sucesso": False, "estado": "INCERTO" if enviado else "FALHOU_ANTES",
                "id": None, "pasta": None, "erro": f"{type(e).__name__}: {e}"}


# ---------- Novo Recurso via form HTTP (/processos/recursos/create -> /processos/Recursos/Edit) ----------

RECURSO_CREATE_URL = BASE + "/processos/recursos/create"
RECURSO_EDIT_URL = BASE + "/processos/Recursos/Edit"
LOOKUP_TIPO_RECURSO = BASE + "/config/AcoesRecursosIncidentesProcesso/LookupTipoAcaoRecInc?idTipo=1"
PATCH_RECURSO_CAPA = ("title", "actionTypeId", "distributionDate", "oldNumber")
PATCH_RECURSO_LOCAL = (
    "courtId", "justiceId", "levelId", "stateId", "cityId",
    "jurisdictionId", "courtPanel", "courtPanelNumberText", "procedure",
)


def buscar_recurso(client, cnj_recurso: str, related_lawsuit_id: int | None = None) -> dict:
    """Consulta Appeals pelo CNJ do recurso; prefere o vinculado ao processo de origem."""
    if not cnj_recurso:
        return {}
    safe = str(cnj_recurso).replace("'", "''")
    r = client.get_json("Appeals", {
        "$filter": f"identifierNumber eq '{safe}'",
        "$select": "id,folder,identifierNumber,relatedLitigationId",
        "$top": "10",
    }) or {}
    rows = r.get("value") or []
    if related_lawsuit_id is not None:
        for row in rows:
            if row.get("relatedLitigationId") == related_lawsuit_id:
                return row
    return rows[0] if rows else {}


def completar_recurso_pela_api(client, novo_id, payload: dict) -> list[str]:
    """PATCH de capa e localizacao do recurso recem-criado via API oficial."""
    avisos = []
    for nome, chaves in (("capa", PATCH_RECURSO_CAPA), ("local", PATCH_RECURSO_LOCAL)):
        parte = {k: payload[k] for k in chaves if k in payload}
        if not parte:
            continue
        status, body = client.patch_json(f"Appeals/{novo_id}", parte)
        if not 200 <= status < 300:
            avisos.append(f"Recurso criado, mas PATCH {nome} {sorted(parte)} falhou: HTTP {status} {str(body)[:250]}")
    return avisos


def cadastrar_recurso_http(page, dados: dict, cad_api,
                           _atrasos_pos_post: tuple[float, ...] = (0.0, 2.0, 3.0),
                           _sleep=None) -> dict:
    """Cria novo recurso vinculado ao processo de origem via form interno
    (/processos/recursos/create?MatterLinkId={id}&MatterId={id} -> POST /processos/Recursos/Edit),
    resolvendo Areas (centro de custo) e conferindo em GET /Appeals.
    Devolve {sucesso, estado, id, pasta, erro}."""
    import time as _time
    from legalone_api_payload import _achatar_dados, _tem_valor, build_appeal_payload

    dormir = _sleep or _time.sleep
    d = _achatar_dados(dados or {})
    client = cad_api.client

    cnj_origem = str(d.get("cnj_origem") or d.get("vinculo") or d.get("cnj") or "").strip()
    cnj_recurso = str(d.get("cnj_recurso") or d.get("numero_recurso") or d.get("cnj") or "").strip()
    if not cnj_origem or not cnj_recurso:
        return {"sucesso": False, "estado": "FALHOU_ANTES", "id": None, "pasta": None,
                "erro": "CNJ de origem ou do recurso ausente"}

    enviado = False
    try:
        origem = buscar_processo(client, cnj_origem)
        origem_id = origem.get("id")
        if not origem_id:
            return {"sucesso": False, "estado": "FALHOU_ANTES", "id": None, "pasta": None,
                    "erro": f"Processo de origem {cnj_origem} nao encontrado na API"}

        # Anti-duplicata antes de abrir o form
        if buscar_recurso(client, cnj_recurso, origem_id):
            # BLOQUEADO, nao FALHOU_ANTES: este ultimo cairia no navegador, que criaria o duplicado.
            return {"sucesso": False, "estado": "BLOQUEADO", "id": None, "pasta": None,
                    "erro": f"Recurso {cnj_recurso} ja existe no Legal One"}

        natureza = _norm(d.get("natureza"))
        area = next((a for radical, a in AREA_POR_NATUREZA.items() if radical in natureza), None)
        if not area:
            return {"sucesso": False, "estado": "FALHOU_ANTES", "id": None, "pasta": None,
                    "erro": f"Natureza sem centro de custo conhecido para recurso: {d.get('natureza')!r}"}

        payload = {}
        try:
            payload = build_appeal_payload(
                {**d, "cnj": cnj_recurso},
                cad_api.resolver,
                related_lawsuit_id=origem_id,
                pedidos=cad_api._extrair_pedidos(d) if hasattr(cad_api, "_extrair_pedidos") else [],
                default_status_id=getattr(cad_api, "default_status_id", None),
                default_office_id=getattr(cad_api, "default_office_id", None),
            )
        except Exception:
            payload = {}

        # O form exige cliente e posicao (senao "Campo obrigatorio" x2, achado ao vivo 14/12/2026):
        # herda o cliente principal do processo de origem.
        # ponytail: posicao do recurso = posicao do cliente na origem; mapear Recorrente/Recorrido se precisar.
        parts = client.get_json(f"Lawsuits/{origem_id}/participants") or []
        parts = parts.get("value", []) if isinstance(parts, dict) else parts
        cli = next((p for p in parts if p.get("type") == "Customer" and p.get("isMainParticipant")), None) \
            or next((p for p in parts if p.get("type") == "Customer"), None)
        if not cli or not cli.get("contactId") or not cli.get("positionId"):
            return {"sucesso": False, "estado": "FALHOU_ANTES", "id": None, "pasta": None,
                    "erro": f"Cliente do processo de origem {cnj_origem} nao encontrado para o recurso"}

        campos: dict[str, str] = {
            "NumeroCNJ": cnj_recurso,
            "Cliente.EnvolvidoId": str(cli["contactId"]),
            "Cliente.EnvolvidoText": str(cli.get("contactName") or ""),
            "Cliente.PosicaoEnvolvidoId": str(cli["positionId"]),
            **CUSTOM_FIELDS_FORM,
        }
        con = next((p for p in parts if p.get("type") == "OtherParty" and p.get("isMainParticipant")), None) \
            or next((p for p in parts if p.get("type") == "OtherParty"), None)
        if con and con.get("contactId"):  # o form tambem exige o contrario principal
            campos["Contrario.EnvolvidoId"] = str(con["contactId"])
            campos["Contrario.EnvolvidoText"] = str(con.get("contactName") or "")
        if _tem_valor(d.get("data_distribuicao")):
            campos["DataDistribuicao"] = str(d["data_distribuicao"]).strip()
        num_turma = d.get("numero_turma") or d.get("numero_vara")
        if _tem_valor(num_turma):
            campos["NumeroVaraTurma"] = str(num_turma).strip()
        if _tem_valor(d.get("observacoes")):
            campos["Observacoes"] = str(d["observacoes"]).strip()

        create_url = f"{RECURSO_CREATE_URL}?MatterLinkId={origem_id}&MatterId={origem_id}"
        page.goto(create_url, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_selector('[name="NumeroCNJ"]', state="attached", timeout=60000)
        faltou = page.evaluate(JS_FILL, {"campos": campos, "area": str(area)})
        if faltou:
            return {"sucesso": False, "estado": "FALHOU_ANTES", "id": None, "pasta": None,
                    "erro": f"Form de recurso mudou, campos ausentes: {faltou}"}

        body = page.evaluate(JS_SERIALIZE)
        enviado = True
        resp = page.context.request.post(RECURSO_EDIT_URL, data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded", "Referer": create_url})
        erros = erros_da_resposta(resp.text())
        atrasos = (0.0,) if erros else (_atrasos_pos_post or (0.0,))
        criado = {}
        for espera in atrasos:
            if espera and espera > 0:
                dormir(espera)
            criado = buscar_recurso(client, cnj_recurso, origem_id)
            if criado.get("id"):
                break
        novo_id = criado.get("id")
        if not novo_id:
            if erros:
                return {"sucesso": False, "estado": "FALHOU_ANTES", "id": None, "pasta": None,
                        "erro": "Form nao criou o recurso: " + "; ".join(erros)}
            return {"sucesso": False, "estado": "INCERTO", "id": None, "pasta": None,
                    "erro": f"Recurso enviado (HTTP {resp.status}), mas API nao confirmou criacao"}
    except Exception as e:
        logger.exception("[HTTP] Falha no recurso CNJ=%s", cnj_recurso)
        return {"sucesso": False, "estado": "INCERTO" if enviado else "FALHOU_ANTES",
                "id": None, "pasta": None, "erro": f"{type(e).__name__}: {e}"}

    logger.info("[HTTP] Recurso criado id=%s (vinculo processo %s)", novo_id, origem_id)
    resultado = {"sucesso": True, "estado": "OK", "id": novo_id, "pasta": criado.get("folder"), "erro": None}
    avisos = completar_recurso_pela_api(client, novo_id, payload)
    if avisos:
        resultado["aviso"] = " | ".join(avisos)
    return resultado
