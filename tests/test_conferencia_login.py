"""Login Microsoft da pagina de conferencia (passo 2): o provedor (Entra) e' simulado; a validacao do token e' real."""
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

import conferencia_login as lg
import conferencia_peticao as cf

TENANT, CLIENT = "11111111-2222-3333-4444-555555555555", "cccccccc-0000-0000-0000-000000000001"
BASE = "http://testserver"
CHAVE_A = rsa.generate_private_key(public_exponent=65537, key_size=2048)   # a do "Entra"
CHAVE_B = rsa.generate_private_key(public_exponent=65537, key_size=2048)   # de um atacante


@pytest.fixture
def c(monkeypatch):
    for k, v in {"ENTRA_TENANT_ID": TENANT, "ENTRA_CLIENT_ID": CLIENT, "ENTRA_CLIENT_SECRET": "segredo-de-teste",
                 "CONFERENCIA_URL": BASE, "CONFERENCIA_SESSAO_KEY": "k" * 40}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("CONFERENCIA_SEM_LOGIN", raising=False)
    monkeypatch.setattr(lg, "_chave", lambda id_token: CHAVE_A.public_key())   # sem rede (JWKS)
    return TestClient(cf.app, follow_redirects=False)


def _claims(nonce_real, **mexe):
    agora = int(time.time())
    base = {"iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "aud": CLIENT, "tid": TENANT, "nonce": nonce_real,
            "iat": agora, "exp": agora + 3600, "preferred_username": "ana@escritorio.com.br", "name": "Ana Teste"}
    base.update(mexe)
    return {k: v for k, v in base.items() if v is not None}


def _entrar(c, monkeypatch, chave=CHAVE_A, alg="RS256", **mexe):
    """Faz /login, le state e nonce da URL do Entra, devolve a resposta do /callback."""
    loc = urlparse(c.get("/login").headers["location"])
    q = parse_qs(loc.query)
    id_token = jwt.encode(_claims(q["nonce"][0], **mexe), chave, algorithm=alg)
    monkeypatch.setattr(lg, "_trocar_codigo", lambda code, verifier: {"id_token": id_token})
    return c.get("/callback", params={"code": "codigo-qualquer", "state": q["state"][0]})


def test_sem_configuracao_de_login_tudo_e_recusado(monkeypatch):
    for k in ("ENTRA_TENANT_ID", "ENTRA_CLIENT_ID", "ENTRA_CLIENT_SECRET", "CONFERENCIA_SESSAO_KEY", "AZURE_TENANT_ID", "CONFERENCIA_SEM_LOGIN"):
        monkeypatch.delenv(k, raising=False)
    cli = TestClient(cf.app, follow_redirects=False)
    assert cli.get("/").status_code == 503 and cli.post("/extrair").status_code == 503
    assert cli.post("/confirmar", json={}).status_code == 503


def test_modo_local_so_liga_de_proposito(monkeypatch):
    for k in ("ENTRA_TENANT_ID", "ENTRA_CLIENT_ID", "ENTRA_CLIENT_SECRET", "CONFERENCIA_SESSAO_KEY", "AZURE_TENANT_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CONFERENCIA_SEM_LOGIN", "1")
    assert TestClient(cf.app, follow_redirects=False).get("/").status_code == 200


def test_sem_sessao_a_pagina_manda_para_o_login_e_a_api_responde_401(c):
    r = c.get("/")
    assert r.status_code == 307 and r.headers["location"] == "login"
    assert c.post("/extrair").status_code == 401 and c.post("/confirmar", json={}).status_code == 401


def test_login_redireciona_ao_entra_do_tenant_com_pkce_state_e_nonce(c):
    r = c.get("/login")
    loc = urlparse(r.headers["location"])
    q = parse_qs(loc.query)
    assert r.status_code == 302 and loc.netloc == "login.microsoftonline.com" and loc.path == f"/{TENANT}/oauth2/v2.0/authorize"
    assert q["client_id"] == [CLIENT] and q["response_type"] == ["code"] and q["redirect_uri"] == [f"{BASE}/callback"]
    assert q["code_challenge_method"] == ["S256"] and len(q["code_challenge"][0]) >= 43
    assert q["state"][0] and q["nonce"][0] and "openid" in q["scope"][0]
    assert "client_secret" not in r.headers["location"]


def test_entrada_valida_abre_a_sessao(c, monkeypatch):
    r = _entrar(c, monkeypatch)
    assert r.status_code == 302 and r.headers["location"] == "."
    assert c.get("/").status_code == 200                       # agora a pagina abre
    assert "httponly" in r.headers["set-cookie"].lower() and "samesite=lax" in r.headers["set-cookie"].lower()


@pytest.mark.parametrize("mexe", [
    {"aud": "outro-app"},                                      # token emitido para outro aplicativo
    {"tid": "99999999-0000-0000-0000-000000000000"},           # outro tenant
    {"iss": "https://login.microsoftonline.com/99999999-0000-0000-0000-000000000000/v2.0"},
    {"exp": int(time.time()) - 10},                            # expirado
    {"nonce": "reaproveitado"},                                # nonce de outra tentativa
    {"exp": None},                                             # sem exp
], ids=["aud", "tid", "iss", "expirado", "nonce", "sem-exp"])
def test_token_invalido_nao_abre_sessao(c, monkeypatch, mexe):
    assert _entrar(c, monkeypatch, **mexe).status_code == 403
    assert c.get("/").status_code == 307


def test_token_assinado_por_outra_chave_e_recusado(c, monkeypatch):
    assert _entrar(c, monkeypatch, chave=CHAVE_B).status_code == 403


def test_ataque_de_confusao_de_algoritmo_e_recusado(c, monkeypatch):
    """HS256 assinado com a chave publica como segredo: so' RS256 vale."""
    from cryptography.hazmat.primitives import serialization
    import base64, hashlib, hmac, json
    publica = CHAVE_A.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    loc = urlparse(c.get("/login").headers["location"]); q = parse_qs(loc.query)
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    corpo = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()) + "." + b64(json.dumps(_claims(q["nonce"][0])).encode())
    forjado = corpo + "." + b64(hmac.new(publica, corpo.encode(), hashlib.sha256).digest())   # a PyJWT nem deixa montar isto
    monkeypatch.setattr(lg, "_trocar_codigo", lambda code, verifier: {"id_token": forjado})
    assert c.get("/callback", params={"code": "x", "state": q["state"][0]}).status_code == 403


def test_state_falso_ou_sem_tentativa_previa_e_recusado(c, monkeypatch):
    monkeypatch.setattr(lg, "_trocar_codigo", lambda *a: pytest.fail("nao devia trocar o codigo"))
    assert c.get("/callback", params={"code": "x", "state": "qualquer"}).status_code == 400   # sem cookie de tentativa
    c.get("/login")
    assert c.get("/callback", params={"code": "x", "state": "diferente"}).status_code == 400
    assert c.get("/callback", params={"error": "access_denied", "error_description": "negado"}).status_code == 400


def test_falha_na_troca_do_codigo_nao_derruba(c, monkeypatch):
    q = parse_qs(urlparse(c.get("/login").headers["location"]).query)
    def quebra(code, verifier):
        raise lg.ErroLogin("o Entra recusou o codigo")
    monkeypatch.setattr(lg, "_trocar_codigo", quebra)
    assert c.get("/callback", params={"code": "x", "state": q["state"][0]}).status_code == 403


def test_cookie_de_sessao_forjado_ou_vencido_nao_vale(c, monkeypatch):
    c.cookies.set("conferencia_sessao", "forjado.assim.nao")
    assert c.post("/extrair").status_code == 401
    c.cookies.clear()
    _entrar(c, monkeypatch)
    monkeypatch.setattr(lg, "SESSAO_SEGUNDOS", -1)             # tudo que foi emitido ja' venceu
    assert c.post("/extrair").status_code == 401


def test_sair_encerra_a_sessao(c, monkeypatch):
    _entrar(c, monkeypatch)
    assert c.get("/").status_code == 200
    assert c.get("/sair").status_code == 302
    assert c.get("/").status_code == 307


def test_o_usuario_logado_chega_na_extracao(c, monkeypatch):
    _entrar(c, monkeypatch)
    # sem corpo/parametros validos: 422 (e nao 401) prova que a autenticacao passou
    assert c.post("/extrair").status_code == 422


def test_o_servidor_le_o_env_na_partida_para_o_login_funcionar(monkeypatch, tmp_path):
    """uvicorn nao carrega o .env: sem isto o login via 503 em producao mesmo com tudo configurado."""
    import os
    env = tmp_path / ".env"
    env.write_text("CONFERENCIA_VARIAVEL_TESTE=carregada\n", encoding="utf-8")
    monkeypatch.delenv("CONFERENCIA_VARIAVEL_TESTE", raising=False)
    monkeypatch.setattr(cf, "ENV", env)
    with TestClient(cf.app):                       # 'with' dispara a partida do servidor
        assert os.environ.get("CONFERENCIA_VARIAVEL_TESTE") == "carregada"
    monkeypatch.delenv("CONFERENCIA_VARIAVEL_TESTE", raising=False)


def test_os_testes_nao_carregam_o_env_real(monkeypatch):
    """TestClient sem 'with' nao dispara a partida: os testes seguem hermeticos mesmo com .env real na maquina."""
    import os
    monkeypatch.delenv("ENTRA_CLIENT_SECRET", raising=False)
    TestClient(cf.app).get("/login")
    assert "ENTRA_CLIENT_SECRET" not in os.environ
