"""Testes unitarios (offline) de legalone_http_contato: grupos, profissao e identidade profissional."""
from urllib.parse import parse_qsl, urlencode

import legalone_http_contato as hc


FORM_PF = urlencode([
    ("Id", "28576"),
    ("Nome", "Fulana de Tal"),
    ("ProfissaoId", ""),
    ("ProfissaoText", ""),
    ("TipoIdentidadeId", ""),
    ("TipoIdentidadeText", ""),
    ("IdentidadeProfissional", ""),
    ("TipoIdentidadeHasUF", "False"),
    ("TipoIdentidadeUFId", ""),
    ("TipoIdentidadeUFText", ""),
    ("GruposList.Index", "g1"),
    ("GruposList[g1]._Index", "GruposList[g1]"),
    ("GruposList[g1].Id", "3980"),
    ("GruposList[g1].TipoContato", "1"),
    ("GruposList[g1].UrlLookup", "/config/GruposContato/LookupGrupoContatoPessoaFisica"),
    ("GruposList[g1].GrupoContatoId", "10"),
    ("GruposList[g1].GrupoContatoText", "Colaborador"),
])

FORM_PJ = urlencode([
    ("Id", "3"),
    ("RazaoSocial", "Empresa Exemplo LTDA"),
])

GRUPOS_PF = [
    {"Id": 8, "Value": "Cliente"},
    {"Id": 10, "Value": "Colaborador"},
    {"Id": 14, "Value": "Parceiro"},
    {"Id": 18, "Value": "Potencial Cliente"},
]
GRUPOS_PJ = GRUPOS_PF + [{"Id": 7, "Value": "Sindicato"}]
PROFISSOES = [{"Id": 1, "Value": "Advogado"}, {"Id": 10, "Value": "Advogada"}]
TIPOS_ID = [
    {"Id": 1, "Value": "OAB", "HasUF": True},
    {"Id": 2, "Value": "CREA", "HasUF": True},
    {"Id": 5, "Value": "CPF", "HasUF": False},
]
UFS = [{"Id": 11, "Value": "Minas Gerais"}, {"Id": 26, "Value": "São Paulo"}]


class Resp:
    def __init__(self, text="", json_data=None, status=200):
        self._t, self._j, self.status, self.ok = text, json_data, status, status < 400

    def text(self):
        return self._t

    def json(self):
        return self._j


class FakeRequest:
    def __init__(self, html_depois="", post_status=302):
        self.posts = []
        self.html_depois = html_depois
        self.post_status = post_status

    def get(self, url, params=None, headers=None):
        term = ((params or {}).get("term") or "").lower()
        if url.endswith("LookupGrupoContatoPessoaFisica"):
            rows = [r for r in GRUPOS_PF if term in r["Value"].lower()]
            return Resp(json_data={"Rows": rows})
        if url.endswith("LookupGrupoContatoPessoaJuridica"):
            rows = [r for r in GRUPOS_PJ if term in r["Value"].lower()]
            return Resp(json_data={"Rows": rows})
        if url.endswith("LookupProfissao"):
            rows = [r for r in PROFISSOES if term in r["Value"].lower()]
            return Resp(json_data={"Rows": rows})
        if url.endswith("LookupIdentidadeProfissional"):
            rows = [r for r in TIPOS_ID if term in r["Value"].lower()]
            return Resp(json_data={"Rows": rows})
        if url.endswith("LookupUF"):
            rows = [r for r in UFS if term in r["Value"].lower()]
            return Resp(json_data={"Rows": rows})
        return Resp(text=self.html_depois)

    def post(self, url, data=None, headers=None, max_redirects=None):
        self.posts.append((url, parse_qsl(data, keep_blank_values=True)))
        return Resp(status=self.post_status)


class FakePage:
    def __init__(self, req, form_qs):
        self.context = type("C", (), {"request": req})()
        self._form_qs = form_qs
        self.url = ""

    def goto(self, url, **kwargs):
        self.url = url

    def wait_for_selector(self, *a, **k):
        pass

    def evaluate(self, js):
        return self._form_qs


def test_parse_identidade_profissional():
    assert hc.parse_identidade_profissional("OAB/MG 123456") == {"tipo": "OAB", "uf": "MG", "numero": "123456"}
    assert hc.parse_identidade_profissional("CREA-SP 99887/D") == {"tipo": "CREA", "uf": "SP", "numero": "99887/D"}
    assert hc.parse_identidade_profissional("CRM 55443 MG") == {"tipo": "CRM", "uf": "MG", "numero": "55443"}
    assert hc.parse_identidade_profissional("12345") == {"tipo": "", "uf": "", "numero": "12345"}


def test_pf_preenche_grupos_profissao_e_identidade_sem_duplicar_grupo_existente():
    html_pos = (
        '<input name="ProfissaoId" value="10" />'
        '<input name="IdentidadeProfissional" value="123456" />'
        '<input name="GruposList[x].GrupoContatoId" value="8" />'
        '<input name="GruposList[y].GrupoContatoId" value="14" />'
    )
    req = FakeRequest(html_depois=html_pos)
    page = FakePage(req, FORM_PF)
    r = hc.completar_contato_http(page, "PESSOA FISICA", 28576, {
        "grupos": "Colaborador; Cliente; Parceiro",
        "profissao": "Advogada",
        "identidade_profissional": "OAB/MG 123456",
    })
    assert r["estado"] == "OK"
    assert len(req.posts) == 1
    url, pares = req.posts[0]
    assert url.endswith("/contatos/Pessoas/Edit/28576")
    d = dict(pares)
    assert d["ProfissaoId"] == "10" and d["ProfissaoText"] == "Advogada"
    assert d["TipoIdentidadeId"] == "1" and d["TipoIdentidadeText"] == "OAB"
    assert d["IdentidadeProfissional"] == "123456"
    assert d["TipoIdentidadeHasUF"] == "True"
    assert d["TipoIdentidadeUFId"] == "11" and d["TipoIdentidadeUFText"] == "Minas Gerais"
    grupo_ids = [v for k, v in pares if k.endswith(".GrupoContatoId")]
    # Colaborador (10) ja existia; so adiciona Cliente (8) e Parceiro (14)
    assert grupo_ids == ["10", "8", "14"]
    assert any("grupos" in g for g in r["gravados"])
    assert any("profissao" in g for g in r["gravados"])
    assert any("identidade" in g for g in r["gravados"])


def test_nao_sobrescreve_profissao_nem_identidade_ja_preenchidas():
    form_cheio = urlencode([
        ("Id", "28576"),
        ("Nome", "Fulana"),
        ("ProfissaoId", "1"),
        ("ProfissaoText", "Advogado"),
        ("IdentidadeProfissional", "99999"),
        ("GruposList.Index", "g1"),
        ("GruposList[g1].GrupoContatoId", "8"),
    ])
    req = FakeRequest()
    page = FakePage(req, form_cheio)
    r = hc.completar_contato_http(page, "PESSOA FISICA", 28576, {
        "grupos": "Cliente",
        "profissao": "Advogada",
        "identidade_profissional": "OAB/MG 123456",
    })
    assert r["estado"] == "OK"
    assert req.posts == []  # nada novo -> nenhum POST
    assert any("profissao" in a.lower() for a in r["avisos"])
    assert any("identidade" in a.lower() for a in r["avisos"])


def test_pj_adiciona_grupo_sindicato_em_empresas_edit():
    html_pos = '<input name="GruposList[z].GrupoContatoId" value="7" />'
    req = FakeRequest(html_depois=html_pos)
    page = FakePage(req, FORM_PJ)
    r = hc.completar_contato_http(page, "PESSOA JURIDICA", 3, {"grupos": "Sindicato"})
    assert r["estado"] == "OK"
    assert len(req.posts) == 1
    url, pares = req.posts[0]
    assert url.endswith("/contatos/Empresas/Edit/3")
    assert [v for k, v in pares if k.endswith(".GrupoContatoId")] == ["7"]
    assert [v for k, v in pares if k.endswith(".TipoContato")] == ["2"]


def test_grupo_desconhecido_gera_aviso_sem_postar():
    req = FakeRequest()
    page = FakePage(req, FORM_PJ)
    r = hc.completar_contato_http(page, "PESSOA JURIDICA", 3, {"grupos": "Grupo Inexistente"})
    assert r["estado"] == "OK"
    assert req.posts == []
    assert any("Grupo Inexistente" in a for a in r["avisos"])
