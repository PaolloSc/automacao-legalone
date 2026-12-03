"""Etapa "editar contatos": completa (ou cria) Pessoa Fisica / Juridica pela API oficial.

Regras combinadas com o usuario em 27/11/2026:
- CPF/CNPJ nao existe no Legal One: cria o contato (POST /individuals ou /companies).
- Ja existe: COMPLETA SEM APAGAR. So preenche campo vazio; o que diverge vira aviso.
  Telefone, e-mail e endereco novos entram como ADICIONAIS pelas rotas proprias
  (POST .../phones, /emails, /addresses), nunca reenviando as listas no PATCH.
- Endereco vem em texto livre do Forms: `extrair_endereco` separa as partes; sem
  logradouro ou cidade/UF reconhecida, nao grava e avisa.

Por que tanto cuidado com PATCH: neste tenant um PATCH ja zerou campo que nao foi
enviado (despesa 5250, 23/11). Por isso todo PATCH e conferido por GET antes/depois;
campo simples que mudou sem ser pedido e devolvido ao valor antigo, e lista que
encolheu vira aviso.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Callable

from legalone_api_payload import _data_br_para_iso
from legalone_field_resolver import _mascarar_documento, _normalize

logger = logging.getLogger("LEGALONE_CONTATO")

RECURSO = {"PESSOA FISICA": "Individuals", "PESSOA JURIDICA": "Companies"}
LISTAS = ("addresses", "phones", "emails", "customFields")

# Campos personalizados de contato: campo do Forms -> (id PF, id PJ, tipo). Ids vem em
# pares homonimos, um por entidade (conferido nos contatos reais em 27/11/2026). Todo
# contato ja nasce com uma linha vazia por campo; gravar = PATCH nessa linha.
CUSTOM = {
    "data_admissao": (3707, None, "data"),
    "data_desligamento": (3708, None, "data"),
    "data_fundacao": (None, 3712, "data"),
    "responsavel_prospeccao": (3710, 3716, "contato"),
    "empresa_vinculo": (3714, None, "contato"),
    "grupo_empresarial": (None, 3713, "contato"),
    "categoria_cliente": (3718, 3717, "lista"),
    "origem_prospeccao": (3798, 3799, "lista"),
}
REDE_SOCIAL = {"LinkedIn": (3733, 3734), "Instagram": (3736, 3735)}
CHAVE_VALOR = {"data": "dateValue", "contato": "contactIdValue", "lista": "listItemIdValue", "texto": "textValue"}
_VALORES = ("textValue", "booleanValue", "listItemIdValue", "contactIdValue", "dateValue", "currencyValue")
# Tipos do tenant (GET /contactphonetypes e /contactemailtypes, 27/11/2026).
FONE_RESIDENCIAL, FONE_COMERCIAL, FONE_CELULAR = 1, 2, 3
EMAIL_PARTICULAR, EMAIL_COMERCIAL = 1, 2
_GENERO = {"feminino": "Female", "masculino": "Male"}
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_CEP = re.compile(r"\b(\d{5})-?(\d{3})\b")

PROMPT_ENDERECO = (
    "Separe o endereco brasileiro abaixo em JSON com as chaves cep, logradouro, numero, "
    "complemento, bairro, cidade, uf (sigla). Use null no que nao estiver no texto; nao "
    "invente nada. Responda SO o JSON.\n\nEndereco: {texto}"
)


# Campos do Forms PF/PJ que nao existem na API oficial nem em customfieldsdefinitions
# (conferido no OpenAPI v10 e nos 52 customfieldsdefinitions do tenant em 27/11/2026).
CAMPOS_SO_TELA = ("grupos", "classificacoes", "profissao", "identidade_profissional")
_DATA_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _mesmo_valor(atual, novo, eh_data: bool = False) -> bool:
    """Compara valores preservando data ISO (YYYY-MM-DD) sem truncar textos longos."""
    a, b = str(atual or "").strip(), str(novo or "").strip()
    if eh_data or (_DATA_ISO.match(a) and _DATA_ISO.match(b)):
        return a[:10] == b[:10]
    return _normalize(a) == _normalize(b)


def campos_simples(tipo: str, dados: dict) -> dict:
    """Campos do Forms que viram propriedades do PersonModel/CompanyModel."""
    if tipo == "PESSOA FISICA":
        campos = {
            "name": dados.get("nome"),
            "birthDate": _data_br_para_iso(dados.get("data_nascimento")),
            "gender": _GENERO.get(_normalize(dados.get("sexo"))),
            "personStateIdentificationNumber": dados.get("rg"),
            "voterId": dados.get("titulo_eleitor"),
            "workerNumber": dados.get("ctps"),
            "nitPisPasep": dados.get("nit_pis_pasep"),
        }
    else:
        campos = {"name": dados.get("nome") or dados.get("razao_social")}
    return {k: str(v).strip() for k, v in campos.items() if v and str(v).strip()}


def telefones(texto) -> list[str]:
    """'(31) 99999-1234 / 3333-4444' -> digitos de cada numero (com DDD quando veio)."""
    achados = re.findall(r"(?:\+?55\s*)?(?:\(?\d{2}\)?\s*)?\d{4,5}[-\s.]?\d{4}", str(texto or ""))
    return [d[-11:] if len(d) > 11 else d for d in (re.sub(r"\D", "", a) for a in achados)]


def formatar_fone(d: str) -> str:
    if len(d) in (10, 11):
        return f"({d[:2]}) {d[2:-4]}-{d[-4:]}"
    return f"{d[:-4]}-{d[-4:]}"


def tipo_fone(d: str, tipo: str) -> int:
    if len(d) == 11 and d[2] == "9":
        return FONE_CELULAR
    return FONE_RESIDENCIAL if tipo == "PESSOA FISICA" else FONE_COMERCIAL


def extrair_endereco_brain(brain) -> Callable[[str], dict]:
    """Extrator que usa o claude_brain ja configurado do robo."""
    def extrair(texto: str) -> dict:
        resposta = brain.ask(PROMPT_ENDERECO.format(texto=texto))
        m = re.search(r"\{.*\}", resposta or "", re.S)
        return json.loads(m.group(0)) if m else {}
    return extrair


def resolver_cidade(client, cidade: str, uf: str) -> int | None:
    """Cidade pelo nome dentro da UF; compara sem acento ("Sao Paulo" == "São Paulo")."""
    estados = (client.get_json("states", {"$filter": f"stateCode eq '{(uf or '').upper()}'"}) or {}).get("value") or []
    if len(estados) != 1 or not cidade:
        return None
    palavra = max(re.findall(r"[A-Za-zÀ-ÿ]+", cidade), key=len, default="").replace("'", "''")
    linhas = (client.get_json("cities", {"$filter": f"stateId eq {estados[0]['id']} and contains(name,'{palavra}')",
                                         "$top": "30"}) or {}).get("value") or []  # 30 = maximo da API
    iguais = [c for c in linhas if _normalize(c.get("name")) == _normalize(cidade)]
    return iguais[0]["id"] if len(iguais) == 1 else None


def montar_endereco(client, partes: dict, texto: str, tipo: str, principal: bool) -> tuple[dict | None, str | None]:
    cep = _CEP.search(texto or "") or _CEP.search(str(partes.get("cep") or ""))
    cidade_id = resolver_cidade(client, partes.get("cidade") or "", partes.get("uf") or "")
    if not partes.get("logradouro") or not cidade_id:
        return None, f"Endereco nao gravado (faltou logradouro ou cidade/UF reconhecida): {texto!r}"
    corpo = {
        "type": "Residential" if tipo == "PESSOA FISICA" else "Comercial",
        "isMainAddress": principal, "isBillingAddress": principal, "isInvoicingAddress": principal,
        "areaCode": f"{cep.group(1)}-{cep.group(2)}" if cep else None,
        "cityId": cidade_id, "addressLine1": partes["logradouro"],
        "addressNumber": partes.get("numero"), "addressLine2": partes.get("complemento"),
        "neighborhood": partes.get("bairro"),
    }
    return {k: v for k, v in corpo.items() if v is not None}, None


def _contato_por_nome(client, nome: str) -> int | None:
    """Contato com o nome exato (sem caixa/acento); None se nao achar ou se houver mais de um."""
    palavras = sorted({p for p in re.findall(r"[A-Za-zÀ-ÿ]+", nome or "") if len(p) > 2}, key=len, reverse=True)[:3]
    if not palavras:
        return None
    filtro = " and ".join(f"contains(name,'{p.replace(chr(39), chr(39) * 2)}')" for p in palavras)
    linhas = (client.get_json("Contacts", {"$filter": filtro, "$select": "id,name", "$top": "30"}) or {}).get("value") or []
    iguais = [l for l in linhas if _normalize(l.get("name")) == _normalize(nome)]
    return iguais[0]["id"] if len(iguais) == 1 else None


def _opcao(client, campo_id: int, texto: str) -> int | None:
    opcoes = (client.get_json(f"customfieldsdefinitions/{campo_id}/options") or {}).get("value") or []
    iguais = [o for o in opcoes if _normalize(o.get("value")) == _normalize(texto)]
    return iguais[0]["id"] if len(iguais) == 1 else None


def valores_custom(client, tipo: str, dados: dict) -> tuple[dict, list[str]]:
    """{id do campo: (chave do valor, valor, rotulo)} + avisos do que nao deu para resolver."""
    pj = tipo == "PESSOA JURIDICA"
    alvo, avisos = {}, []
    for campo, (id_pf, id_pj, kind) in CUSTOM.items():
        bruto, fid = str(dados.get(campo) or "").strip(), id_pj if pj else id_pf
        if not bruto or not fid:
            continue
        valor = {"data": _data_br_para_iso, "contato": lambda v: _contato_por_nome(client, v),
                 "lista": lambda v: _opcao(client, fid, v)}[kind](bruto)
        if valor is None:
            avisos.append(f"Nao gravei {campo}={bruto!r}: "
                          + {"data": "data fora do formato dd/mm/aaaa", "contato": "contato nao achado (ou mais de um)",
                             "lista": "opcao inexistente no Legal One"}[kind])
        else:
            alvo[fid] = (CHAVE_VALOR[kind], valor, campo)
    for item in re.split(r"[\s,;]+", str(dados.get("rede_social") or "")):
        rede = ("LinkedIn" if "linkedin" in item.lower() else
                "Instagram" if "instagram" in item.lower() or item.startswith("@") else None)
        if rede:
            alvo.setdefault(REDE_SOCIAL[rede][pj], ("textValue", item, rede))
        elif item:
            avisos.append(f"Rede social {item!r} nao e LinkedIn nem Instagram: nao gravada")
    return alvo, avisos


def _valor_custom(linha: dict | None):
    return next((linha[k] for k in _VALORES if linha and linha.get(k) not in (None, "")), None)


def gravar_custom(client, recurso: str, contato: dict, tipo: str, dados: dict, gravados: list) -> list[str]:
    """Preenche so campo personalizado vazio; confere depois que nenhum outro mudou."""
    alvo, avisos = valores_custom(client, tipo, dados)
    linhas = {f.get("customFieldId"): f for f in contato.get("customFields") or []}
    antes = {k: _valor_custom(f) for k, f in linhas.items()}
    escritos = set()
    for fid, (chave, valor, rotulo) in alvo.items():
        atual = antes.get(fid)
        if atual is not None:
            if not _mesmo_valor(atual, valor, eh_data=(chave == "dateValue")):
                avisos.append(f"Mantido {rotulo}: ja preenchido no Legal One, o Copilot trouxe outro valor")
            continue
        if fid in linhas:
            status, body = client.patch_json(f"{recurso}/{contato['id']}/customFields/{linhas[fid]['id']}", {chave: valor})
        else:
            status, body = client.post_json(f"{recurso}/{contato['id']}/customFields", {"customFieldId": fid, chave: valor})
        if 200 <= status < 300:
            gravados.append(rotulo)
            escritos.add(fid)
        else:
            avisos.append(f"Nao gravou {rotulo}: HTTP {status} {str(body)[:200]}")
    if escritos:
        depois = {f.get("customFieldId"): _valor_custom(f) for f in _ler(client, recurso, contato["id"]).get("customFields") or []}
        # ponytail: so avisa; restaurar exigiria saber o tipo de cada linha alterada
        mudou = [k for k, v in antes.items() if k not in escritos and depois.get(k) != v]
        if mudou:
            avisos.append(f"ATENCAO: gravar campos personalizados alterou outros campos {mudou}")
        faltou = [alvo[k][2] for k in escritos if depois.get(k) is None]
        if faltou:
            avisos.append(f"Conferencia: {faltou} nao ficaram gravados")
    return avisos


def _ler(client, recurso: str, contato_id) -> dict:
    j = client.get_json(f"{recurso}/{contato_id}", {"$expand": ",".join(LISTAS)})
    if not j or "id" not in j:
        raise RuntimeError(f"Nao deu para ler {recurso}/{contato_id} pela API")
    return j


def _buscar(client, recurso: str, doc_mascarado: str) -> dict | None:
    j = client.get_json(recurso, {"$filter": f"identificationNumber eq '{doc_mascarado}'", "$select": "id"})
    if "value" not in (j or {}):
        raise RuntimeError("API indisponivel para procurar o CPF/CNPJ")
    achados = j["value"]
    if len(achados) > 1:
        raise RuntimeError(f"Mais de um contato com o documento {doc_mascarado}")
    return achados[0] if achados else None


def _patch_conferido(client, recurso: str, antes: dict, patch: dict) -> tuple[list[str], list[str]]:
    """PATCH so com `patch`; confere por GET que nada mais mudou (e desfaz se mudou).
    Retorna (campos_confirmados, avisos)."""
    status, body = client.patch_json(f"{recurso}/{antes['id']}", patch)
    if not 200 <= status < 300:
        return [], [f"PATCH {sorted(patch)} falhou: HTTP {status} {str(body)[:200]}"]
    depois = _ler(client, recurso, antes["id"])
    avisos = []
    mudou = {k: antes[k] for k, v in antes.items()
             if k not in patch and k not in LISTAS and not isinstance(v, (list, dict)) and depois.get(k) != v}
    if mudou:
        status, _ = client.patch_json(f"{recurso}/{antes['id']}", mudou)
        avisos.append(f"PATCH alterou campos nao pedidos {sorted(mudou)}; "
                      + ("restaurados" if 200 <= status < 300 else f"RESTAURACAO FALHOU (HTTP {status})"))
    for lista in LISTAS:
        if len(depois.get(lista) or []) < len(antes.get(lista) or []):
            avisos.append(f"ATENCAO: PATCH reduziu {lista} de {len(antes[lista])} para {len(depois[lista])}")
    nao_gravou = [k for k, v in patch.items() if not _mesmo_valor(depois.get(k), v)]
    if nao_gravou:
        avisos.append(f"Conferencia: {sorted(nao_gravou)} nao ficaram gravados")
    confirmados = sorted(k for k in patch if k not in nao_gravou)
    return confirmados, avisos


def atualizar_contato(client, dados: dict, extrair_endereco: Callable[[str], dict] | None = None,
                      ignorar_aviso_campos_http: bool = False, contato_id: int | None = None) -> dict:
    """Completa ou cria o contato do Forms PF/PJ.

    Retorna {sucesso, id, criado, gravados: [...], avisos: [...], erro}. sucesso=False so
    quando nada foi feito (documento invalido, API fora, criacao recusada).
    """
    tipo = _normalize(dados.get("tipo_entidade")).upper()
    if contato_id and tipo not in RECURSO:  # parte do processo: o documento diz o tipo
        tipo = "PESSOA JURIDICA" if len(re.sub(r"\D", "", str(dados.get("cnpj") or ""))) == 14 else "PESSOA FISICA"
    recurso = RECURSO.get(tipo)
    doc = re.sub(r"\D", "", str(dados.get("cpf") if tipo == "PESSOA FISICA" else dados.get("cnpj") or ""))
    if contato_id:
        return _completar_parte(client, dados, extrair_endereco, ignorar_aviso_campos_http, contato_id, tipo, doc)
    if not recurso or len(doc) != (11 if tipo == "PESSOA FISICA" else 14):
        return {"sucesso": False, "erro": f"{tipo or 'Tipo'} sem CPF/CNPJ valido no Copilot: {doc!r}"}
    mascarado = _mascarar_documento(doc)
    simples = campos_simples(tipo, dados)
    gravados, avisos, criado = [], [], False

    try:
        achado = _buscar(client, recurso, mascarado)
        if achado:
            contato = _ler(client, recurso, achado["id"])
        else:
            if not simples.get("name"):
                return {"sucesso": False, "erro": f"Contato {mascarado} nao existe e o Copilot nao trouxe o nome"}
            status, body = client.post_json(recurso, {**simples, "identificationNumber": mascarado})
            novo = body.get("id") if isinstance(body, dict) else None
            if not (200 <= status < 300 and novo):
                return {"sucesso": False, "erro": f"API nao criou {recurso}: HTTP {status} {str(body)[:200]}"}
            criado, contato = True, _ler(client, recurso, novo)
            gravados.append(f"contato criado (id {novo})")
    except RuntimeError as e:
        return {"sucesso": False, "erro": str(e)}

    return _completar(client, dados, extrair_endereco, ignorar_aviso_campos_http,
                      tipo, recurso, contato, criado, gravados, avisos)


def _completar_parte(client, dados, extrair_endereco, ignorar_aviso_campos_http, contato_id, tipo, doc) -> dict:
    """Contato ja ligado ao processo: le pelo id (nunca procura por CPF nem cria,
    para nao duplicar). Documento diferente do contato = pessoa errada: nao mexe."""
    recurso = RECURSO[tipo]
    try:
        contato = _ler(client, recurso, contato_id)
    except RuntimeError:
        outro = RECURSO["PESSOA JURIDICA" if tipo == "PESSOA FISICA" else "PESSOA FISICA"]
        try:
            contato, recurso = _ler(client, outro, contato_id), outro
            tipo = next(t for t, r in RECURSO.items() if r == outro)
        except RuntimeError as e:
            return {"sucesso": False, "erro": str(e)}
    atual = re.sub(r"\D", "", contato.get("identificationNumber") or "")
    if doc and atual and atual != doc:
        return {"sucesso": False, "erro": f"CPF/CNPJ da peticao ({_mascarar_documento(doc)}) difere do contato "
                                          f"{contato_id} ({contato['identificationNumber']}): pode ser outra pessoa, nada gravado"}
    gravados, avisos = [], []
    if doc and not atual and len(doc) == (11 if tipo == "PESSOA FISICA" else 14):
        ok, avisos_patch = _patch_conferido(client, recurso, contato, {"identificationNumber": _mascarar_documento(doc)})
        avisos += avisos_patch
        if ok:
            gravados.append(f"CPF/CNPJ {_mascarar_documento(doc)}")
            contato = _ler(client, recurso, contato_id)
    return _completar(client, dados, extrair_endereco, ignorar_aviso_campos_http,
                      tipo, recurso, contato, False, gravados, avisos)


def _completar(client, dados, extrair_endereco, ignorar_aviso_campos_http,
               tipo, recurso, contato, criado, gravados, avisos) -> dict:
    simples = campos_simples(tipo, dados)
    cid = contato["id"]
    if not criado:
        vazios = {k: v for k, v in simples.items() if not contato.get(k)}
        divergentes = [k for k, v in simples.items()
                       if contato.get(k) and not _mesmo_valor(contato[k], v)]
        avisos += [f"Mantido {k}={contato[k]!r} (Copilot trouxe {simples[k]!r})" for k in divergentes]
        if vazios:
            confirmados, avisos_patch = _patch_conferido(client, recurso, contato, vazios)
            avisos += avisos_patch
            if confirmados:
                gravados.append(f"campos preenchidos: {confirmados}")

    def adicionar(lista: str, corpo: dict, rotulo: str):
        status, body = client.post_json(f"{recurso}/{cid}/{lista}", corpo)
        if 200 <= status < 300:
            gravados.append(rotulo)
        else:
            avisos.append(f"Nao gravou {rotulo}: HTTP {status} {str(body)[:200]}")

    existentes = {re.sub(r"\D", "", p.get("number") or "")[-8:] for p in contato.get("phones") or []}
    for d in telefones(dados.get("telefone")):
        if d[-8:] not in existentes:
            adicionar("phones", {"number": formatar_fone(d), "typeId": tipo_fone(d, tipo),
                                 "isMainPhone": not existentes}, f"telefone {formatar_fone(d)}")
            existentes.add(d[-8:])

    # O 1o e-mail do contato tem de ser principal, de cobranca E de faturamento
    # (400 do Legal One, testado ao vivo 27/11); os seguintes entram sem nenhum.
    emails = {(e.get("email") or "").lower() for e in contato.get("emails") or []}
    for e in dict.fromkeys(x.lower() for x in _EMAIL.findall(str(dados.get("email") or ""))):
        if e not in emails:
            primeiro = not emails
            adicionar("emails", {"email": e, "isMainEmail": primeiro, "isBillingEmail": primeiro,
                                 "isInvoicingEmail": primeiro,
                                 "typeId": EMAIL_PARTICULAR if tipo == "PESSOA FISICA" else EMAIL_COMERCIAL},
                      f"e-mail {e}")
            emails.add(e)

    texto = str(dados.get("endereco_alternativo") or "").strip()
    if texto:
        partes = {}
        try:
            partes = (extrair_endereco(texto) if extrair_endereco else {}) or {}
        except Exception as e:
            avisos.append(f"Nao consegui separar o endereco: {e}")
        corpo, aviso = montar_endereco(client, partes, texto, tipo, not contato.get("addresses"))
        if aviso:
            avisos.append(aviso)
        else:
            cep_novo = re.sub(r"\D", "", corpo.get("areaCode") or "")
            num_novo = str(corpo.get("addressNumber") or "").strip()
            log_novo = _normalize(corpo.get("addressLine1") or "")
            ja_existe = any(
                (cep_novo and re.sub(r"\D", "", a.get("areaCode") or "") == cep_novo
                 and str(a.get("addressNumber") or "").strip() == num_novo)
                or (not cep_novo and _normalize(a.get("addressLine1") or "") == log_novo
                    and str(a.get("addressNumber") or "").strip() == num_novo)
                for a in contato.get("addresses") or []
            )
            if ja_existe:
                avisos.append("Endereco do Copilot ja cadastrado (mesmo CEP/logradouro e numero)")
            else:
                adicionar("addresses", corpo, f"endereco {corpo['addressLine1']}, {corpo.get('addressNumber') or 's/n'}")

    avisos += gravar_custom(client, recurso, contato, tipo, dados, gravados)

    for campo in CAMPOS_SO_TELA:
        if ignorar_aviso_campos_http and campo != "classificacoes":
            continue
        val = str(dados.get(campo) or "").strip()
        if val:
            if campo == "classificacoes":
                avisos.append(
                    f"Campo classificacoes={val!r} nao e editavel pela API oficial nem pela tela de edicao "
                    "(derivado automaticamente no Legal One)"
                )
            else:
                avisos.append(
                    f"Campo {campo}={val!r} nao existe na API oficial do Legal One — "
                    "preencher pelo form interno ou manualmente na tela"
                )

    for a in avisos:
        logger.warning("[CONTATO] %s", a)
    logger.info("[CONTATO] %s %s: %s", recurso, cid, "; ".join(gravados) or "nada novo")
    return {"sucesso": True, "id": cid, "criado": criado, "gravados": gravados, "avisos": avisos, "erro": None,
            "tipo": tipo}


PARTES = (("contato_cliente", "Customer", "cliente"), ("contato_contrario", "OtherParty", "contrario"))


def completar_partes(client, lawsuit_id, dados: dict, extrair_endereco=None, completar_tela=None) -> list[str]:
    """Qualificacao das partes que o Copilot tirou da peticao (contato_cliente /
    contato_contrario) completa os contatos principais JA LIGADOS ao processo,
    depois do cadastro. Completa sem apagar; devolve linhas para o e-mail.
    completar_tela(tipo, id, dados) -> {gravados, avisos}: campos so de tela."""
    outros = dados.get("outros_dados") if isinstance(dados.get("outros_dados"), dict) else {}
    pendentes = [(dados.get(k) or outros.get(k), t, r) for k, t, r in PARTES
                 if isinstance(dados.get(k) or outros.get(k), dict)]
    if not pendentes:
        return []
    participantes = (client.get_json(f"Lawsuits/{lawsuit_id}/participants") or {}).get("value") or []
    linhas = []
    for qualif, tipo_part, rotulo in pendentes:
        cid = next((p.get("contactId") for p in participantes
                    if p.get("type") == tipo_part and p.get("isMainParticipant")), None)
        if not cid:
            linhas.append(f"Contato do {rotulo}: nao achei o {rotulo} principal no processo, qualificacao nao gravada")
            continue
        r = atualizar_contato(client, qualif, extrair_endereco, bool(completar_tela), contato_id=cid)
        if not r["sucesso"]:
            linhas.append(f"Contato do {rotulo}: {r['erro']}")
            continue
        if completar_tela and any(str(qualif.get(k) or "").strip() for k in CAMPOS_SO_TELA):
            rt = completar_tela(r["tipo"], cid, qualif) or {}
            r["gravados"] += rt.get("gravados") or []
            r["avisos"] += rt.get("avisos") or []
        linhas += [f"Contato do {rotulo}: gravado {g}" for g in r["gravados"]]
        linhas += [f"Contato do {rotulo}: {a}" for a in r["avisos"]]
    return linhas
