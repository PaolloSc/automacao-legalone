"""Campos de contato fora da API oficial pelo form interno do Legal One.

A API oficial cobre dados basicos, telefones, e-mails, enderecos e os 15
customFields de PF/PJ (`legalone_api_contato.py`). Restam 3 campos editaveis
que existem apenas no form web interno (`/contatos/Pessoas/Edit/{id}` e
`/contatos/Empresas/Edit/{id}`):
  - `grupos` (`GruposList[guid]`, PF e PJ)
  - `profissao` (`ProfissaoId` / `ProfissaoText`, PF)
  - `identidade_profissional` (`TipoIdentidade*` + `IdentidadeProfissional`, PF)

Regra conservadora: nunca sobrescreve campo ja preenchido nem duplica grupo;
se nao houver nada novo a gravar, nao faz POST.
"""
from __future__ import annotations

import logging
import re
import unicodedata
import uuid
from urllib.parse import parse_qsl, urlencode

logger = logging.getLogger("LEGALONE_HTTP_CONTATO")

BASE = "https://carvalhofurtadoadv.novajus.com.br"
PF_EDIT_URL = BASE + "/contatos/Pessoas/Edit/{}"
PJ_EDIT_URL = BASE + "/contatos/Empresas/Edit/{}"

LOOKUP_GRUPO_PF = BASE + "/config/GruposContato/LookupGrupoContatoPessoaFisica"
LOOKUP_GRUPO_PJ = BASE + "/config/GruposContato/LookupGrupoContatoPessoaJuridica"
LOOKUP_PROFISSAO = BASE + "/contatos/Pessoas/LookupProfissao"
LOOKUP_IDENTIDADE = BASE + "/contatos/Pessoas/LookupIdentidadeProfissional"
LOOKUP_UF = BASE + "/config/UF/LookupUF"

XHR_HEADERS = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json, text/javascript, */*"}
JS_SERIALIZE_CONTATO = (
    "() => { const f = document.querySelector('form[action*=\"/Edit/\"]'); "
    "return f ? new URLSearchParams(new FormData(f)).toString() : ''; }"
)

UF_SIGLAS = {
    "AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas", "BA": "Bahia",
    "CE": "Ceará", "DF": "Distrito Federal", "ES": "Espírito Santo", "GO": "Goiás",
    "MA": "Maranhão", "MT": "Mato Grosso", "MS": "Mato Grosso do Sul", "MG": "Minas Gerais",
    "PA": "Pará", "PB": "Paraíba", "PR": "Paraná", "PE": "Pernambuco", "PI": "Piauí",
    "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte", "RS": "Rio Grande do Sul",
    "RO": "Rondônia", "RR": "Roraima", "SC": "Santa Catarina", "SP": "São Paulo",
    "SE": "Sergipe", "TO": "Tocantins",
}
CAMPOS_HTTP_CONTATO = ("grupos", "profissao", "identidade_profissional")


def _norm(texto) -> str:
    s = unicodedata.normalize("NFKD", str(texto or ""))
    return " ".join("".join(c for c in s if not unicodedata.combining(c)).lower().split())


def parse_grupos(bruto) -> list[str]:
    if not bruto:
        return []
    itens = bruto if isinstance(bruto, (list, tuple)) else re.split(r"[;,\n]+", str(bruto))
    vistos, out = set(), []
    for item in itens:
        t = str(item or "").strip()
        if t and _norm(t) not in vistos:
            vistos.add(_norm(t))
            out.append(t)
    return out


def parse_identidade_profissional(texto: str) -> dict:
    """Extrai {tipo, uf, numero} de strings como 'OAB/MG 123456', 'CREA-SP 99887/D' ou 'CRM 55443 MG'."""
    t = " ".join(str(texto or "").strip().split())
    if not t:
        return {"tipo": "", "uf": "", "numero": ""}
    tipo, uf = "", ""
    m_tipo = re.match(r"^(OAB|CREA|CRM|CRO|CPF)\b[\s/\-:]*", t, re.I)
    if m_tipo:
        tipo = m_tipo.group(1).upper()
        t = t[m_tipo.end():].strip()
    # UF no inicio (ex: "MG 123456" ou "SP-99887/D")
    m_uf_ini = re.match(r"^([A-Za-z]{2})\b[\s/\-:]+(.+)$", t)
    if m_uf_ini and m_uf_ini.group(1).upper() in UF_SIGLAS:
        uf = m_uf_ini.group(1).upper()
        t = m_uf_ini.group(2).strip()
    else:
        # UF no final (ex: "55443 MG" ou "55443/MG")
        m_uf_fim = re.match(r"^(.+?)[\s/\-:]+([A-Za-z]{2})$", t)
        if m_uf_fim and m_uf_fim.group(2).upper() in UF_SIGLAS:
            uf = m_uf_fim.group(2).upper()
            t = m_uf_fim.group(1).strip()
    return {"tipo": tipo, "uf": uf, "numero": t}


def _lookup_rows(req, url: str, term: str = "", page_size: int = 100) -> list[dict]:
    r = req.get(url, params={"term": term, "pageIndex": "1", "pageSize": str(page_size)}, headers=XHR_HEADERS)
    if not r.ok:
        return []
    return (r.json() or {}).get("Rows") or []


def _buscar_exato(req, url: str, nome: str, term: str | None = None) -> dict | None:
    rows = _lookup_rows(req, url, term if term is not None else nome)
    alvo = _norm(nome)
    iguais = [x for x in rows if _norm(x.get("Value")) == alvo]
    return iguais[0] if len(iguais) == 1 else None


def _campos_grupo(tipo_contato: str, url_lookup: str, grupo_id: int, grupo_nome: str) -> list[tuple]:
    g = str(uuid.uuid4())
    p = f"GruposList[{g}]"
    return [
        ("GruposList.Index", g),
        (f"{p}._Index", p),
        (f"{p}.Id", ""),
        (f"{p}.TipoContato", tipo_contato),
        (f"{p}.UrlLookup", url_lookup),
        (f"{p}.GrupoContatoId", str(grupo_id)),
        (f"{p}.GrupoContatoText", grupo_nome),
    ]


def _substituir_campo(pares: list[tuple], chave: str, valor: str) -> list[tuple]:
    achou = False
    out = []
    for k, v in pares:
        if k == chave:
            out.append((k, valor))
            achou = True
        else:
            out.append((k, v))
    if not achou:
        out.append((chave, valor))
    return out


def _confirmado_no_html(html_txt: str, valor_id: str, valor_texto: str = "") -> bool:
    """Confere persistencia tanto em <input value="..."> quanto no JSON inline do lookup Novajus."""
    if f'value="{valor_id}"' in html_txt:
        return True
    if re.search(rf'"Id"\s*:\s*{re.escape(str(valor_id))}\b', html_txt):
        if not valor_texto or valor_texto in html_txt:
            return True
    return False


def completar_contato_http(page, tipo: str, contato_id: int, dados: dict) -> dict:
    """Completa grupos, profissao e identidade_profissional pelo form interno.

    Retorna {estado: 'OK' | 'ERRO', gravados: [...], avisos: [...]}."""
    eh_pf = str(tipo or "").upper() == "PESSOA FISICA"
    edit_url = (PF_EDIT_URL if eh_pf else PJ_EDIT_URL).format(contato_id)
    lookup_grupo = LOOKUP_GRUPO_PF if eh_pf else LOOKUP_GRUPO_PJ
    tipo_contato = "1" if eh_pf else "2"
    url_lookup_rel = lookup_grupo.replace(BASE, "")

    req = page.context.request
    gravados, avisos = [], []

    grupos_desejados = parse_grupos(dados.get("grupos"))
    prof_desejada = str(dados.get("profissao") or "").strip() if eh_pf else ""
    ident_desejada = str(dados.get("identidade_profissional") or "").strip() if eh_pf else ""
    if not (grupos_desejados or prof_desejada or ident_desejada):
        return {"estado": "OK", "gravados": [], "avisos": []}

    try:
        page.goto(edit_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector('form[action*="/Edit/"]', timeout=20000)
        qs = page.evaluate(JS_SERIALIZE_CONTATO)
        if not qs:
            return {"estado": "ERRO", "gravados": [], "avisos": [f"Form de edicao vazio em {edit_url}"]}
        pares = parse_qsl(qs, keep_blank_values=True)
        atual = dict(pares)

        alterou = False
        grupos_adicionados = []
        prof_gravada = None
        ident_gravada = None

        # 1. Grupos (PF e PJ)
        if grupos_desejados:
            existentes = {v for k, v in pares if k.endswith(".GrupoContatoId") and v}
            catalogo = _lookup_rows(req, lookup_grupo, "")
            por_norm = {_norm(r.get("Value")): r for r in catalogo if r.get("Id")}
            for nome_g in grupos_desejados:
                row = por_norm.get(_norm(nome_g))
                if not row:
                    avisos.append(f"Grupo {nome_g!r} nao encontrado no Legal One")
                    continue
                gid = str(row["Id"])
                if gid in existentes:
                    continue
                pares.extend(_campos_grupo(tipo_contato, url_lookup_rel, row["Id"], row["Value"]))
                existentes.add(gid)
                grupos_adicionados.append((gid, row["Value"]))
                alterou = True

        # 2. Profissao (PF)
        if prof_desejada:
            if atual.get("ProfissaoId"):
                if _norm(atual.get("ProfissaoText")) != _norm(prof_desejada):
                    avisos.append(
                        f"Mantida profissao={atual.get('ProfissaoText')!r} (Copilot trouxe {prof_desejada!r})"
                    )
            else:
                row = _buscar_exato(req, LOOKUP_PROFISSAO, prof_desejada)
                if not row:
                    avisos.append(f"Profissao {prof_desejada!r} nao encontrada no Legal One")
                else:
                    pares = _substituir_campo(pares, "ProfissaoId", str(row["Id"]))
                    pares = _substituir_campo(pares, "ProfissaoText", row["Value"])
                    prof_gravada = (str(row["Id"]), row["Value"])
                    alterou = True

        # 3. Identidade profissional (PF)
        if ident_desejada:
            if atual.get("IdentidadeProfissional"):
                if _norm(atual.get("IdentidadeProfissional")) != _norm(parse_identidade_profissional(ident_desejada)["numero"]):
                    avisos.append(
                        f"Mantida identidade profissional={atual.get('IdentidadeProfissional')!r} "
                        f"(Copilot trouxe {ident_desejada!r})"
                    )
            else:
                parsed = parse_identidade_profissional(ident_desejada)
                if not parsed["numero"]:
                    avisos.append(f"Identidade profissional invalida: {ident_desejada!r}")
                else:
                    pares = _substituir_campo(pares, "IdentidadeProfissional", parsed["numero"])
                    if parsed["tipo"]:
                        row_t = _buscar_exato(req, LOOKUP_IDENTIDADE, parsed["tipo"], term="")
                        if row_t:
                            has_uf = bool(row_t.get("HasUF"))
                            pares = _substituir_campo(pares, "TipoIdentidadeId", str(row_t["Id"]))
                            pares = _substituir_campo(pares, "TipoIdentidadeText", row_t["Value"])
                            pares = _substituir_campo(pares, "TipoIdentidadeHasUF", "True" if has_uf else "False")
                            if has_uf and parsed["uf"]:
                                nome_uf = UF_SIGLAS.get(parsed["uf"], parsed["uf"])
                                row_uf = _buscar_exato(req, LOOKUP_UF, nome_uf, term="")
                                if row_uf:
                                    pares = _substituir_campo(pares, "TipoIdentidadeUFId", str(row_uf["Id"]))
                                    pares = _substituir_campo(pares, "TipoIdentidadeUFText", row_uf["Value"])
                                else:
                                    avisos.append(f"UF {parsed['uf']!r} nao encontrada para identidade profissional")
                        else:
                            avisos.append(f"Tipo de identidade profissional {parsed['tipo']!r} nao encontrado")
                    ident_gravada = parsed["numero"]
                    alterou = True

        if not alterou:
            return {"estado": "OK", "gravados": [], "avisos": avisos}

        resp = req.post(
            edit_url,
            data=urlencode(pares),
            max_redirects=0,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Referer": edit_url},
        )
        if resp.status >= 400:
            return {"estado": "ERRO", "gravados": [], "avisos": avisos + [f"POST {edit_url} falhou: HTTP {resp.status}"]}

        # Releitura para confirmar persistencia
        pos_html = req.get(edit_url).text()
        if grupos_adicionados:
            confirmados = [nome for gid, nome in grupos_adicionados if _confirmado_no_html(pos_html, gid, nome)]
            faltaram = [nome for gid, nome in grupos_adicionados if not _confirmado_no_html(pos_html, gid, nome)]
            if confirmados:
                gravados.append(f"grupos: {confirmados}")
            if faltaram:
                avisos.append(f"Conferencia: grupos {faltaram} nao confirmados apos salvar")
        if prof_gravada:
            if _confirmado_no_html(pos_html, prof_gravada[0], prof_gravada[1]):
                gravados.append(f"profissao: {prof_gravada[1]}")
            else:
                avisos.append(f"Conferencia: profissao {prof_gravada[1]!r} nao confirmada apos salvar")
        if ident_gravada:
            if ident_gravada in pos_html:
                gravados.append(f"identidade profissional: {ident_desejada}")
            else:
                avisos.append(f"Conferencia: identidade profissional {ident_desejada!r} nao confirmada apos salvar")

        logger.info("[HTTP-CONTATO] %s %s: %s", tipo, contato_id, "; ".join(gravados) or "nada confirmado")
        return {"estado": "OK", "gravados": gravados, "avisos": avisos}
    except Exception as e:
        logger.exception("[HTTP-CONTATO] Falha ao completar %s %s", tipo, contato_id)
        return {"estado": "ERRO", "gravados": gravados, "avisos": avisos + [f"Form interno de contato falhou: {type(e).__name__}: {e}"]}
