"""Funções puras que montam o POST de Lawsuit a partir de `dados` extraídos."""
from __future__ import annotations

import re
import unicodedata
from typing import Optional


def _normalize(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return text.lower().strip()


def _data_br_para_iso(value) -> Optional[str]:
    """'16/09/2026' -> '2026-09-16T00:00:00Z'. resultDate e' string ISO
    8601 direta, sem lookup — so precisa converter o formato que o Forms
    manda (DD/MM/AAAA)."""
    if not value:
        return None
    match = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", str(value).strip())
    if not match:
        return None
    dia, mes, ano = match.groups()
    return f"{ano}-{mes}-{dia}T00:00:00Z"


def parse_valor_brl(value) -> Optional[float]:
    """Converte 'R$ 1.234,56' em 1234.56; retorna None se vazio/inválido."""
    if value is None or str(value).strip() == "":
        return None
    texto = str(value)
    match = re.search(r"(\d{1,3}(?:\.\d{3})*,\d{2})", texto)
    if match:
        return float(match.group(1).replace(".", "").replace(",", "."))
    # Sem centavos: so' numero puro ("0", "5000", "R$ 1.500"). Numero solto no meio de um texto
    # nao conta, senao "parcela 3" viraria valor.
    puro = re.fullmatch(r"\s*(?:R\$\s*)?(\d{1,3}(?:\.\d{3})+|\d+)\s*", texto)
    return float(puro.group(1).replace(".", "")) if puro else None


def _doc_cliente(dados: dict) -> str:
    return (
        dados.get("cpf_cliente")
        or dados.get("cnpj_cliente")
        or dados.get("documento_cliente")
        or ""
    )


def _doc_contrario(dados: dict) -> str:
    return (
        dados.get("cpf_contrario")
        or dados.get("cnpj_contrario")
        or dados.get("documento_contrario")
        or ""
    )


# LitigationParticipantPositions (system table real) so tem os termos
# genericos do processo civil — "Reclamado"/"Reclamante" (jargao trabalhista
# que o Forms manda) nao existem la, entao precisam virar Réu/Autor antes de
# resolver o ID.
_POSICAO_TRABALHISTA_PARA_GENERICA = {
    "reclamado": "Réu",
    "reclamante": "Autor",
}


def _normalizar_posicao(posicao: str) -> str:
    chave = _normalize(posicao)
    return _POSICAO_TRABALHISTA_PARA_GENERICA.get(chave, posicao)


# Pares de polo da LitigationParticipantPositions real; chave/valor sem acento.
_PARES_POSICAO = [
    ("Autor", "Réu"), ("Exequente", "Executado"), ("Reclamante", "Reclamada"),
    ("Requerente", "Requerido"), ("Recorrente", "Recorrido"),
]
_POSICAO_OPOSTA = {}
for _a, _b in _PARES_POSICAO:
    _POSICAO_OPOSTA[_normalize(_a)] = _b
    _POSICAO_OPOSTA[_normalize(_b)] = _a


def _posicao_contrario(dados: dict) -> str:
    """O contrario fica no polo oposto ao do cliente."""
    posicao_cliente = _normalizar_posicao(_posicao_cliente(dados))
    return _POSICAO_OPOSTA.get(_normalize(posicao_cliente), posicao_cliente)


def _posicao_cliente(dados: dict) -> str:
    """Mesma regra do bot de navegador (legalone_cadastro.py): sem 'posicao'
    explicita, usa a pista do funcao_rcte; sem pista, o escritorio
    normalmente defende o empregador (Réu)."""
    posicao = dados.get("posicao")
    if posicao:
        return posicao

    funcao_rcte = _normalize(dados.get("funcao_rcte") or "")
    if "reclamado" in funcao_rcte or "reu" in funcao_rcte:
        return "Reclamado"
    if "reclamante" in funcao_rcte or "autor" in funcao_rcte:
        return "Reclamante"
    return "Reclamado"


def build_claims(
    pedidos: list[dict],
    resolver,
    nature_id: Optional[int] = None,
    default_rating_id: Optional[int] = None,
    fora: Optional[list] = None,
) -> list[dict]:
    """Monta claims (LitigationClaimModel). 'pedido' nao e texto livre — a
    API so aceita claim.id de um catalogo restrito por natureza
    (GET /litigationclaimtypename), confirmado ao vivo: pedido sem match no
    catalogo da natureza vira "Nome de pedido selecionado nao pode ser
    utilizado com a natureza selecionada." Sem match, o pedido e' omitido
    (nao quebra o resto do cadastro) e logado pelo resolver.

    'Rating' (claimRatings[].Rating) e obrigatorio na API mas o Forms nao
    da nenhum dado equivalente — so da pra vir de default_rating_id
    (config manual), nao tem como inferir dos dados do pedido.
    """
    claims = []
    for pedido in pedidos or []:
        if not hasattr(resolver, "resolve_claim_type"):
            break
        claim_type_id = resolver.resolve_claim_type(pedido.get("pedido", ""), nature_id)
        if not claim_type_id:
            if fora is not None and pedido.get("pedido"):
                fora.append(pedido["pedido"])  # IA pode inventar nome: quem chama avisa o advogado
            continue

        tipo = _normalize(pedido.get("tipo") or "Exito")
        is_loss = tipo == "perda"
        rating: dict = {"ProbabilityType": "Loss" if is_loss else "Success"}
        # Classificacao e' obrigatoria (400 sem ela, 03/12/2026); 1 = "Principal"
        # (GET /litigationclaimsratingstypes, tabela de sistema).
        rating["Rating"] = {"id": default_rating_id or 1}
        if hasattr(resolver, "resolve_claim_probability"):
            prob_id = resolver.resolve_claim_probability(
                pedido.get("grau", ""), "Loss" if is_loss else "Success"
            )
            if prob_id:
                rating["Probability"] = {"id": prob_id}
        amount = parse_valor_brl(pedido.get("valor"))
        if amount is not None:
            rating["ClaimAmount"] = {"Value": amount}

        claim = {
            "claim": {"id": claim_type_id},
            "contingency": "Passive" if is_loss else "Active",
            "claimRatings": [rating],
        }
        if nature_id:
            claim["natureId"] = nature_id
        claims.append(claim)
    return claims


def _resolve_client_contact_id(dados: dict, resolver) -> Optional[int]:
    doc_cliente = _doc_cliente(dados)
    if doc_cliente:
        return resolver.resolve_contact_id(doc_cliente)
    if dados.get("cliente") and hasattr(resolver, "resolve_contact_by_name"):
        return resolver.resolve_contact_by_name(dados["cliente"])
    return None


def build_participants(dados: dict, resolver) -> list[dict]:
    participants: list[dict] = []

    if dados.get("cliente"):
        contact_id = _resolve_client_contact_id(dados, resolver)
        if contact_id:
            participant = {
                "contactId": contact_id,
                "isMainParticipant": True,
                "type": "Customer",
            }
            position_id = resolver.resolve_posicao(_normalizar_posicao(_posicao_cliente(dados)))
            if position_id:
                participant["positionId"] = position_id
            participants.append(participant)

    doc_contrario = _doc_contrario(dados)
    if dados.get("contrario"):
        contact_id = (
            resolver.resolve_contact_id(doc_contrario) if doc_contrario else None
        ) or (
            resolver.resolve_contact_by_name(dados["contrario"])
            if hasattr(resolver, "resolve_contact_by_name")
            else None
        )
        if contact_id:
            participant = {
                "contactId": contact_id,
                # Central de Solucoes: "contrario principal" e' obrigatorio; no
                # tenant real, False gera "registro nao encontrado ... 'contrario'".
                "isMainParticipant": True,
                "type": "OtherParty",
            }
            position_id = resolver.resolve_posicao(_posicao_contrario(dados))
            if position_id:
                participant["positionId"] = position_id
            participants.append(participant)

    # Advogado responsavel: a API so aceita contactId (nao ha campo userId no
    # LitigationParticipantModel — confirmado ao vivo), e o advogado tambem
    # existe como Contact (nao so como User). Posicao "Responsavel" e fixa
    # para esse tipo de participante, nao depende do caso.
    advogado = dados.get("advogado") or dados.get("advogado_responsavel")
    if advogado and hasattr(resolver, "resolve_contact_by_name"):
        contact_id = resolver.resolve_contact_by_name(advogado)
        if contact_id:
            participant = {
                "contactId": contact_id,
                "isMainParticipant": True,
                "type": "PersonInCharge",
            }
            position_id = resolver.resolve_posicao("Responsável")
            if position_id:
                participant["positionId"] = position_id
            participants.append(participant)

    return participants


def _tem_valor(v) -> bool:
    return v not in (None, "", [], {}) and _normalize(v) not in ("nao localizado", "n/a")


# CNJ NNNNNNN-DD.AAAA.J.TR.OOOO: J diz a justica e TR o tribunal. Na estadual
# TR e a UF em ordem alfabetica (Resolucao CNJ 65/2008).
_JUSTICA_POR_SEGMENTO = {"8": "Justiça Estadual", "5": "Justiça do Trabalho", "4": "Justiça Federal"}
_UF_POR_TR_ESTADUAL = ("AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI "
                       "RJ RN RS RO RR SC SE SP TO").split()


def _q(texto: str) -> str:
    return str(texto).replace("'", "''")


def build_localizacao(dados: dict, resolver) -> dict:
    """Tribunal, justica, instancia, UF, cidade e comarca do processo, como no
    modelo 9192 (0011146-54.2026.5.03.0184). Tudo sai do CNJ + 'comarca'
    ("Betim/MG") + 'instancia' ("1ª"); o que nao resolver fica de fora.
    comarca (jurisdictionId) so vai com UF e justica (a API exige os tres)."""
    m = re.search(r"\d{7}-\d{2}\.\d{4}\.(\d)\.(\d{2})\.\d{4}", str(dados.get("cnj") or ""))
    if not m:
        return {}
    segmento, tr = m.group(1), int(m.group(2))
    out: dict = {}

    justica = resolver.resolve_filtrado("LitigationJustices",
                                        f"name eq '{_JUSTICA_POR_SEGMENTO.get(segmento, '')}'")
    comarca, _, uf = str(dados.get("comarca") or "").partition("/")
    uf = uf.strip()[:2].upper() or (
        _UF_POR_TR_ESTADUAL[tr - 1] if segmento == "8" and 0 < tr <= 27 else "")
    estado = resolver.resolve_filtrado("States", f"stateCode eq '{uf}'") if uf else None

    if segmento == "8" and estado:
        nome_tribunal = ("Tribunal de Justiça do Distrito Federal e dos Territórios" if uf == "DF"
                         else f"Tribunal de Justiça do Estado de {estado['name']}")
    elif segmento in ("4", "5"):
        nome_tribunal = (f"Tribunal Regional {'do Trabalho' if segmento == '5' else 'Federal'} "
                         f"da {tr}ª Região")
    else:
        nome_tribunal = ""
    tribunal = resolver.resolve_filtrado("LitigationCourts", f"name eq '{_q(nome_tribunal)}'") \
        if nome_tribunal else None
    if tribunal:
        out["courtId"] = tribunal["id"]

    if justica:
        out["justiceId"] = justica["id"]
        grau = re.match(r"\s*(\d)", str(dados.get("instancia") or ""))
        if grau:
            nivel = resolver.resolve_filtrado(
                "LitigationLevels", f"name eq '{grau.group(1)}º Grau' and justiceId eq {justica['id']}")
            if nivel:
                out["levelId"] = nivel["id"]
    if estado:
        out["stateId"] = estado["id"]
        comarca = comarca.strip()
        if comarca:
            cidade = resolver.resolve_filtrado(
                "Cities", f"name eq '{_q(comarca)}' and stateId eq {estado['id']}")
            if cidade:
                out["cityId"] = cidade["id"]
            if justica:
                jur = resolver.resolve_filtrado(
                    "LitigationJurisdictions",
                    f"name eq '{_q(comarca)}' and stateId eq {estado['id']} and justiceId eq {justica['id']}")
                if jur:
                    out["jurisdictionId"] = jur["id"]
    return out


def _pedidos(valor) -> list[dict]:
    """Copilot: lista de nomes do catalogo (ou de {pedido, valor}); texto
    vira lista por ';' ou quebra de linha. Nome fora do catalogo e' omitido
    (e logado) pelo build_claims."""
    if isinstance(valor, str):
        valor = re.split(r"[;\n]", valor)
    if not isinstance(valor, list):
        return []
    # O agente copia o prefixo da linha do catalogo ("Trabalhista: Horas Extras").
    prefixo = re.compile(r"^\s*(trabalhista|c[ií]vel|tribut[aá]ria|administrativo|previdenci[aá]ria|ambiental|"
                         r"empresarial|penal|constitucional|fam[ií]lia|criminal|consumidor)\s*:\s*", re.I)
    return [p if isinstance(p, dict) else _pedido_do_texto(prefixo.sub("", str(p)).strip()) for p in valor if p]


def _pedido_do_texto(item: str) -> dict:
    """'Horas extras e reflexos | R$ 10.000,00' -> {pedido, valor} (a pagina de conferencia manda assim)."""
    nome, _, valor = item.partition("|")
    return {"pedido": nome.strip(), **({"valor": valor.strip()} if valor.strip() else {})}


def build_vara_e_procedimento(dados: dict, resolver) -> dict:
    """'2ª Vara Cível de Betim' -> numero 2 + vara 'Vara Cível'; procedimento
    'Procedimento Comum / Ação Ordinária' -> Comum. Ids do static_map (a API
    nao tem tabela para nenhum dos dois)."""
    out: dict = {}
    if not hasattr(resolver, "resolve_court_panel"):
        return out
    m = re.match(r"\s*(\d+)\s*[ªºaoª°.]?\s*(.*)", str(dados.get("vara") or ""))
    numero, nome = (m.group(1), m.group(2)) if m else ("", str(dados.get("vara") or ""))
    palavras = _normalize(nome).split()
    for n in range(len(palavras), 0, -1):  # "vara civel de betim" -> "vara civel"
        panel_id = resolver.resolve_court_panel(" ".join(palavras[:n]))
        if panel_id:
            out["courtPanel"] = {"id": panel_id}
            if numero:
                out["courtPanelNumberText"] = numero
            break
    for nome in str(dados.get("procedimento") or "").split("/"):
        proc_id = resolver.resolve_procedure(re.sub(r"^\s*(procedimento|rito)\s+", "", nome, flags=re.I))
        if proc_id:
            out["procedure"] = {"id": proc_id}
            break
    return out


# GET /customfieldsdefinitions (03/12/2026)
CF_DATA_CITACAO, CF_RESPONSABILIDADE = 3655, 3764


def build_custom_fields(dados: dict, resolver) -> list[dict]:
    # Data da citacao NAO vai: peticao inicial quase nunca tem, e o que o
    # Copilot manda ai costuma ser inventado (03/12/2026). So aparece no e-mail.
    campos = []
    if dados.get("responsabilidade") and hasattr(resolver, "resolve_responsabilidade"):
        item = resolver.resolve_responsabilidade(dados["responsabilidade"])
        if item:
            campos.append({"customFieldId": CF_RESPONSABILIDADE, "listItemIdValue": item})
    return campos


def resumo_da_ia(dados: dict) -> list[tuple[str, str]]:
    """O que o Copilot extraiu para o cadastro, para o advogado conferir no
    e-mail antes de validar: o robo nao tem a peticao para checar."""
    outros = dados.get("outros_dados") if isinstance(dados.get("outros_dados"), dict) else {}
    d = {**{k: v for k, v in outros.items() if _tem_valor(v)},
         **{k: v for k, v in dados.items() if _tem_valor(v)}}
    linhas = [("Pedidos", "; ".join(p.get("pedido") or "" for p in _pedidos(d.get("pedidos")))),
              ("Vara", d.get("vara")), ("Procedimento", d.get("procedimento")),
              ("Responsabilidade", d.get("responsabilidade")),
              ("Data da citação", d.get("data_citacao") and
               f"{d['data_citacao']} (NAO gravada: conferir no mandado e lançar à mão)")]
    return [(k, str(v)) for k, v in linhas if v]


def build_lawsuit_payload(
    dados: dict,
    resolver,
    pedidos: Optional[list[dict]] = None,
    default_status_id: Optional[int] = None,
    default_office_id: Optional[int] = None,
    default_rating_id: Optional[int] = None,
    pedidos_fora: Optional[list] = None,
) -> dict:
    # O Copilot manda valor, contingencia, risco, probabilidade, advogado,
    # procedimento etc. dentro de outros_dados; o nivel de cima ganha quando
    # vier preenchido. Sem isso o processo 9195 (02/12/2026) saiu sem nada disso.
    outros = dados.get("outros_dados") if isinstance(dados.get("outros_dados"), dict) else {}
    dados = {**{k: v for k, v in outros.items() if _tem_valor(v)},
             **{k: v for k, v in dados.items() if _tem_valor(v)}}
    payload: dict = {
        "identifierNumber": dados.get("cnj", ""),
        "type": dados.get("tipo") or "Judicial",
        "folder": dados.get("folder") or dados.get("numero_pasta") or dados.get("cnj", ""),
    }

    titulo = dados.get("titulo") or " x ".join(
        str(dados[k]).strip() for k in ("cliente", "contrario") if dados.get(k))
    if titulo:
        payload["title"] = titulo

    nature_id = resolver.resolve_natureza(dados.get("natureza") or "")
    if nature_id:
        payload["natureId"] = nature_id

    # Lawsuits exige escritorio (Office), nao area — nao ha system table para
    # isso na API, entao vem so de config (LEGALONE_DEFAULT_OFFICE_ID).
    if default_office_id:
        payload["responsibleOfficeId"] = default_office_id
        payload["originOfficeId"] = default_office_id

    # Tipo de acao: o Copilot nao manda o campo; a natureza ("Ação Ordinária")
    # ou o procedimento ("Procedimento Comum / Ação Ordinária") costumam ter o nome.
    candidatos = [dados.get("tipo_acao"), dados.get("Tipo de ação"), dados.get("Tipo de acao"),
                  dados.get("natureza"), *str(dados.get("procedimento") or "").split("/")]
    for nome in filter(None, (str(c).strip() for c in candidatos if c)):
        action_type_id = resolver.resolve_tipo_acao(nome)
        if action_type_id:
            payload["actionTypeId"] = action_type_id
            break

    status_id = None
    if dados.get("status_processo") and hasattr(resolver, "resolve_status"):
        status_id = resolver.resolve_status(dados.get("status_processo"))
    status_id = status_id or default_status_id
    if not status_id and hasattr(resolver, "resolve_status"):
        # Cadastro inicial sem status informado: assume "Ativo".
        status_id = resolver.resolve_status("Ativo")
    if status_id:
        payload["statusId"] = status_id

    if dados.get("fase") and hasattr(resolver, "resolve_fase"):
        phase_id = resolver.resolve_fase(dados.get("fase"))
        if phase_id:
            payload["phaseId"] = phase_id

    amount = parse_valor_brl(dados.get("valor_causa"))
    if amount is not None:
        payload["MonetaryAmountType"] = "Determined"
        payload["monetaryAmount"] = {"value": amount}

    contingencia = _normalize(dados.get("contingencia") or "")
    if contingencia:
        payload["contingency"] = "Passive" if contingencia == "passiva" else "Active"

    probabilidade = _normalize(dados.get("probabilidade") or "")
    if probabilidade:
        payload["probabilityType"] = "Loss" if probabilidade == "perda" else "Success"

    # Reusa a mesma tabela do pedido (/litigationclaimratingprobability) —
    # confirmado ao vivo, o processo tem seu proprio grau de probabilidade
    # (possivel/provavel/remota) independente do dos pedidos. Mesma faixa
    # dupla por probabilityType (Success/Loss) do pedido.
    if dados.get("grau_probabilidade") and hasattr(resolver, "resolve_claim_probability"):
        probability_id = resolver.resolve_claim_probability(
            dados["grau_probabilidade"], "Loss" if probabilidade == "perda" else "Success"
        )
        if probability_id:
            payload["probability"] = {"id": probability_id}

    result_date = _data_br_para_iso(dados.get("data_julgamento"))
    if result_date:
        payload["resultDate"] = result_date

    distribution_date = _data_br_para_iso(dados.get("data_distribuicao"))
    if distribution_date:
        payload["distributionDate"] = distribution_date

    if dados.get("numero_antigo"):
        payload["oldNumber"] = dados["numero_antigo"]

    if dados.get("resultado") and hasattr(resolver, "resolve_result"):
        result_id = resolver.resolve_result(dados["resultado"])
        if result_id:
            payload["result"] = {"id": result_id}

    # risk/resultType/result/resultReason nao tem endpoint GET (confirmado
    # ao vivo) — so resolvem via STATIC_MAP minerado de processos reais.
    if dados.get("risco") and hasattr(resolver, "resolve_risk"):
        risk_id = resolver.resolve_risk(dados["risco"])
        if risk_id:
            payload["risk"] = {"id": risk_id}

    if hasattr(resolver, "resolve_filtrado"):
        payload.update(build_localizacao(dados, resolver))
    if "courtId" not in payload and dados.get("tribunal") and hasattr(resolver, "resolve_tribunal"):
        court_id = resolver.resolve_tribunal(dados["tribunal"])
        if court_id:
            payload["courtId"] = court_id

    participants = build_participants(dados, resolver)
    if participants:
        payload["participants"] = participants

    payload.update(build_vara_e_procedimento(dados, resolver))
    campos = build_custom_fields(dados, resolver)
    if campos:
        payload["customFields"] = campos

    # Pedido sem grau/tipo herda o do processo.
    padrao = {"grau": dados.get("grau_probabilidade"), "tipo": "Perda" if probabilidade == "perda" else "Exito"}
    pedidos = [{**padrao, **{k: v for k, v in p.items() if v}} for p in (pedidos or _pedidos(dados.get("pedidos")))]
    claims = build_claims(pedidos, resolver, nature_id=nature_id, default_rating_id=default_rating_id,
                          fora=pedidos_fora)
    if claims:
        payload["claims"] = claims

    return payload


def build_task_payload(
    tarefa: dict,
    resolver,
    default_office_id: Optional[int] = None,
    default_status_id: int = 0,
    default_type_id: int = 4,
) -> dict:
    """Tarefa (TaskModel) — mesmo vocabulario do bot de navegador
    (legalone_cadastro.py: descricao/envolvido_nome/inicio/conclusao).

    default_type_id=4 ("Diversos") — tipo generico pra revisao/ciencia;
    default_status_id=0 ("Pendente"). Vinculo ao processo NAO vai aqui —
    e' feito depois via POST /Tasks/{id}/Relationships (sem campo pra
    isso em TaskModel).
    """
    payload: dict = {
        "description": tarefa.get("descricao", ""),
        "status": {"id": default_status_id},
        "typeId": default_type_id,
    }
    if default_office_id:
        payload["responsibleOfficeId"] = default_office_id
        payload["originOfficeId"] = default_office_id

    inicio = tarefa.get("inicio")
    if inicio:
        payload["startDateTime"] = inicio.strftime("%Y-%m-%dT%H:%M:%SZ")
    conclusao = tarefa.get("conclusao")
    if conclusao:
        payload["endDateTime"] = conclusao.strftime("%Y-%m-%dT%H:%M:%SZ")

    envolvido = tarefa.get("envolvido_nome")
    if envolvido and hasattr(resolver, "resolve_contact_by_name"):
        contact_id = resolver.resolve_contact_by_name(envolvido)
        if contact_id:
            payload["participants"] = [{
                "contact": {"id": contact_id},
                "isResponsible": True,
                "isExecuter": True,
                "isRequester": True,
            }]

    return payload


def build_appeal_payload(
    dados: dict,
    resolver,
    related_lawsuit_id: int,
    pedidos: Optional[list[dict]] = None,
    default_status_id: Optional[int] = None,
    default_office_id: Optional[int] = None,
    default_rating_id: Optional[int] = None,
) -> dict:
    """Recurso (AppealModel) — reusa quase todo o payload do Lawsuit
    (mesmos participantes/pedidos/campos de previsao), mas:
    - nao tem `originOfficeId` (confirmado ao vivo: a API rejeita essa
      propriedade em Appeal, ao contrario de Lawsuit);
    - precisa do vinculo ao processo de origem via
      `relatedLitigationType`/`relatedLitigationId` — confirmado ao vivo
      que E editavel via POST, apesar da doc oficial dizer "only
      available for GET method" (achado incorreto na spec).
    """
    payload = build_lawsuit_payload(
        dados,
        resolver,
        pedidos=pedidos,
        default_status_id=default_status_id,
        default_office_id=default_office_id,
        default_rating_id=default_rating_id,
    )
    # AppealModel nao tem originOfficeId, natureId nem phaseId (confirmado
    # ao vivo — a "area do direito"/fase pertencem ao Lawsuit de origem,
    # nao ao Recurso).
    payload.pop("originOfficeId", None)
    payload.pop("natureId", None)
    payload.pop("phaseId", None)
    # AppealModel tambem nao tem MonetaryAmountType (tenant real, 21/10/2026).
    payload.pop("MonetaryAmountType", None)
    payload.pop("monetaryAmount", None)
    # A classe do recurso (Agravo, Recurso Ordinario...) vem em tipo_classe_recurso; o
    # construtor do processo so tenta natureza/procedimento. Achado ao vivo em 14/12/2026.
    classe = _achatar_dados(dados).get("tipo_classe_recurso")
    if classe:
        classe_id = resolver.resolve_tipo_acao(str(classe).strip())
        if classe_id:
            payload["actionTypeId"] = classe_id
    payload["relatedLitigationType"] = "Lawsuit"
    payload["relatedLitigationId"] = related_lawsuit_id
    return payload


# Campos de DECISOES que a API oficial nao grava (ou sem catalogo):
# se qualquer um vier preenchido do Copilot, a operacao inteira vai pelo navegador (Regra 3).
CAMPOS_DECISAO_SO_NAVEGADOR = (
    "situacao_pedido",
    "valor_total_deferido",
    "valor_deferido_por_pedido",
    "terceirizacao_1",
    "terceirizacao_2",
    "pejotizacao",
    "motivo",
    "custas",
    "cobranca_honorarios_sucumbenciais",
    "justificativa_nao_cobranca_honorarios_sucumbenciais",
    "cobranca_honorarios_contratuais_exito",
    "justificativa_nao_cobranca_honorarios_contratuais",
    "houve_interposicao_recurso",
    "parte_recorrente",
)


def _achatar_dados(dados: dict) -> dict:
    """Mescla dados['outros_dados'] por baixo do nivel superior (formato Copilot)."""
    dados = dados or {}
    outros = dados.get("outros_dados") if isinstance(dados.get("outros_dados"), dict) else {}
    return {
        **{k: v for k, v in outros.items() if _tem_valor(v)},
        **{k: v for k, v in dados.items() if _tem_valor(v)},
    }


def build_decision_payload(dados: dict, resolver) -> dict:
    """PATCH minimo pra registrar uma decisao num Lawsuit ja cadastrado.
    Aceita as chaves reais do Copilot (incluindo outros_dados): resultado,
    data_resultado/data_julgamento, data_sentenca, valor_acordo_condenacao,
    valor_honorarios, valor_custas, risco e fase."""
    d = _achatar_dados(dados)
    payload: dict = {}

    if d.get("tipo_resultado") and hasattr(resolver, "resolve_result_type"):
        rt_id = resolver.resolve_result_type(d["tipo_resultado"])
        if rt_id:
            payload["resultType"] = {"id": rt_id}

    if d.get("resultado") and hasattr(resolver, "resolve_result"):
        result_id = resolver.resolve_result(d["resultado"])
        if result_id:
            payload["result"] = {"id": result_id}

    if d.get("motivo_resultado") and hasattr(resolver, "resolve_result_reason"):
        reason_id = resolver.resolve_result_reason(d["motivo_resultado"])
        if reason_id:
            payload["resultReason"] = {"id": reason_id}

    result_date = _data_br_para_iso(d.get("data_resultado") or d.get("data_julgamento"))
    if result_date:
        payload["resultDate"] = result_date

    decision_date = _data_br_para_iso(d.get("data_sentenca"))
    if decision_date:
        payload["decisionDate"] = decision_date

    for chave_br, chave_api in (
        ("valor_acordo_condenacao", "amountOfSettlementOrJudgment"),
        ("valor_honorarios", "amountOfLawyersFee"),
        ("valor_custas", "costs"),
    ):
        val = parse_valor_brl(d.get(chave_br))
        if val is not None:
            payload[chave_api] = {"value": val}

    if d.get("risco") and hasattr(resolver, "resolve_risk"):
        risk_id = resolver.resolve_risk(d["risco"])
        if risk_id:
            payload["risk"] = {"id": risk_id}

    if d.get("fase") and hasattr(resolver, "resolve_fase"):
        # Decisao sempre grava a fase Decisoria, qualquer que seja o texto do Forms/Copilot
        # (mesma regra do navegador, decidida em 10/12/2026).
        phase_id = resolver.resolve_fase("Decisória")
        if phase_id:
            payload["phaseId"] = phase_id

    return payload


def cobertura_api_decisao(dados: dict, resolver) -> tuple[bool, list[str], dict]:
    """Predicado de cobertura (Regra 1/3): True so se a API cobrir 100% dos
    campos preenchidos na decisao e o payload nao ficar vazio."""
    d = _achatar_dados(dados)
    payload = build_decision_payload(d, resolver)
    motivos: list[str] = []

    for campo in CAMPOS_DECISAO_SO_NAVEGADOR:
        if _tem_valor(d.get(campo)):
            motivos.append(f"campo nao coberto pela API: {campo}")

    for campo, chave_api in (
        ("tipo_resultado", "resultType"),
        ("resultado", "result"),
        ("motivo_resultado", "resultReason"),
        ("data_resultado", "resultDate"),
        ("data_julgamento", "resultDate"),
        ("data_sentenca", "decisionDate"),
        ("valor_acordo_condenacao", "amountOfSettlementOrJudgment"),
        ("valor_honorarios", "amountOfLawyersFee"),
        ("valor_custas", "costs"),
        ("risco", "risk"),
        ("fase", "phaseId"),
    ):
        if _tem_valor(d.get(campo)) and chave_api not in payload:
            motivos.append(f"nao resolvido para a API: {campo}")

    if not payload:
        motivos.append("payload de decisao vazio")

    return (len(motivos) == 0), motivos, payload


def build_archive_payload(dados: dict, resolver) -> dict:
    """PATCH minimo pra arquivar/dar baixa num Lawsuit ja cadastrado.
    Alinhado as chaves reais do Copilot (data_arquivamento, motivo_resultado/motivo,
    resultado, data_resultado, data_sentenca, valores) mantendo compatibilidade com
    status/data_encerramento/motivo_encerramento. 'closed' fica de fora (rejeitado em PATCH)."""
    d = _achatar_dados(dados)
    payload: dict = build_decision_payload(d, resolver)

    status_nome = d.get("status") or ("Arquivado" if d.get("data_arquivamento") else None)
    if status_nome and hasattr(resolver, "resolve_status"):
        status_id = resolver.resolve_status(status_nome)
        if status_id:
            payload["statusId"] = status_id

    closing_date = _data_br_para_iso(d.get("data_encerramento") or d.get("data_arquivamento"))
    if closing_date:
        payload["closingDate"] = closing_date

    motivo = d.get("motivo_encerramento") or d.get("motivo_resultado") or d.get("motivo")
    if motivo:
        payload["closingReason"] = motivo

    return payload
