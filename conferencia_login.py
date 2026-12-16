"""Login com a conta Microsoft do escritorio para a pagina de conferencia (passo 2).

Fluxo "authorization code" com PKCE no servidor, contra o Entra ID do proprio tenant (single-tenant):
  GET /login     -> manda para o Entra
  GET /callback  -> troca o codigo, VALIDA o id_token (assinatura RS256 pela JWKS do tenant, aud, iss, tid,
                    exp, nonce) e abre a sessao (cookie assinado, HttpOnly, SameSite=Lax, 8 h)
  GET /sair      -> encerra
Falha FECHADA: sem ENTRA_* e CONFERENCIA_SESSAO_KEY configurados, tudo e' recusado (503). So' o modo local
de teste (CONFERENCIA_SEM_LOGIN=1, definido de proposito) dispensa o login.

.env: ENTRA_TENANT_ID (ou AZURE_TENANT_ID), ENTRA_CLIENT_ID, ENTRA_CLIENT_SECRET, CONFERENCIA_URL (endereco publico
da pagina, sem barra final: o redirect URI registrado no Entra e' CONFERENCIA_URL + /callback),
CONFERENCIA_SESSAO_KEY (segredo aleatorio, 32+ caracteres). Registro do app: docs/conferencia_entra.md.
Quem entra: qualquer usuario do tenant (Q11); para restringir, "Atribuicao de usuario necessaria" no app corporativo.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

import jwt
import requests
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer

router = APIRouter()
COOKIE_SESSAO, COOKIE_TENTATIVA = "conferencia_sessao", "conferencia_tentativa"
SESSAO_SEGUNDOS = 8 * 3600
TENTATIVA_SEGUNDOS = 600
ENTRA = "https://login.microsoftonline.com"
_jwks: dict = {}


class ErroLogin(Exception):
    pass


def _cfg() -> dict | None:
    c = {"tenant": os.getenv("ENTRA_TENANT_ID") or os.getenv("AZURE_TENANT_ID", ""),
         "client": os.getenv("ENTRA_CLIENT_ID", ""), "secret": os.getenv("ENTRA_CLIENT_SECRET", ""),
         "base": os.getenv("CONFERENCIA_URL", "").rstrip("/"), "chave": os.getenv("CONFERENCIA_SESSAO_KEY", "")}
    return c if all(c.values()) and len(c["chave"]) >= 32 else None


def _selo(cfg: dict, salt: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(cfg["chave"], salt=salt)


def _ler(cfg: dict, valor: str | None, salt: str, max_age: int) -> dict | None:
    try:
        return _selo(cfg, salt).loads(valor or "", max_age=max_age)
    except BadSignature:  # inclui assinatura vencida e lixo
        return None


def _cookie(resp, cfg: dict, nome: str, valor: str, max_age: int):
    resp.set_cookie(nome, valor, max_age=max_age, httponly=True, samesite="lax", secure=cfg["base"].startswith("https"))


def exigir_usuario(request: Request) -> dict:
    """Dependencia das rotas protegidas: devolve {email, nome} ou recusa."""
    if os.getenv("CONFERENCIA_SEM_LOGIN") == "1":
        return {"email": "local@teste", "nome": "Modo local"}
    cfg = _cfg()
    if not cfg:
        raise HTTPException(503, "login nao configurado: o servico nao atende sem ele")
    u = _ler(cfg, request.cookies.get(COOKIE_SESSAO), "sessao", SESSAO_SEGUNDOS)
    if not u:
        if request.url.path == "/":   # relativo: funciona tambem atras de um prefixo do Caddy
            raise HTTPException(307, headers={"Location": "login"})
        raise HTTPException(401, "entre com a conta Microsoft do escritorio")
    return u


@router.get("/login")
def login():
    cfg = _cfg()
    if not cfg:
        raise HTTPException(503, "login nao configurado")
    verifier, state, nonce = (secrets.token_urlsafe(48), secrets.token_urlsafe(24), secrets.token_urlsafe(24))
    desafio = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    from urllib.parse import urlencode
    url = f"{ENTRA}/{cfg['tenant']}/oauth2/v2.0/authorize?" + urlencode({
        "client_id": cfg["client"], "response_type": "code", "redirect_uri": f"{cfg['base']}/callback",
        "response_mode": "query", "scope": "openid profile email", "state": state, "nonce": nonce,
        "code_challenge": desafio, "code_challenge_method": "S256"})
    resp = RedirectResponse(url, 302)
    _cookie(resp, cfg, COOKIE_TENTATIVA, _selo(cfg, "tentativa").dumps(
        {"state": state, "nonce": nonce, "verifier": verifier}), TENTATIVA_SEGUNDOS)
    return resp


def _trocar_codigo(code: str, verifier: str) -> dict:
    cfg = _cfg()
    r = requests.post(f"{ENTRA}/{cfg['tenant']}/oauth2/v2.0/token", timeout=15, data={
        "client_id": cfg["client"], "client_secret": cfg["secret"], "grant_type": "authorization_code",
        "code": code, "redirect_uri": f"{cfg['base']}/callback", "code_verifier": verifier})
    if r.status_code != 200 or "id_token" not in r.json():
        raise ErroLogin("o Entra recusou o codigo")  # sem repassar o corpo: pode ter detalhe interno
    return r.json()


def _chave(id_token: str):
    tenant = _cfg()["tenant"]
    cli = _jwks.setdefault(tenant, jwt.PyJWKClient(f"{ENTRA}/{tenant}/discovery/v2.0/keys"))
    return cli.get_signing_key_from_jwt(id_token).key


def _validar(id_token: str, nonce: str, cfg: dict) -> dict:
    claims = jwt.decode(id_token, _chave(id_token), algorithms=["RS256"], audience=cfg["client"],
                        issuer=f"{ENTRA}/{cfg['tenant']}/v2.0", options={"require": ["exp", "iat", "iss", "aud"]})
    if claims.get("tid") != cfg["tenant"]:
        raise ErroLogin("token de outro tenant")
    if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        raise ErroLogin("nonce diferente")
    return claims


@router.get("/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = ""):
    cfg = _cfg()
    if not cfg:
        raise HTTPException(503, "login nao configurado")
    if error:
        raise HTTPException(400, "o login foi recusado pela Microsoft")  # nao repete o texto que veio na URL
    t = _ler(cfg, request.cookies.get(COOKIE_TENTATIVA), "tentativa", TENTATIVA_SEGUNDOS)
    if not t or not code or not hmac.compare_digest(t["state"], state):
        raise HTTPException(400, "tentativa de login invalida ou vencida: comece de novo")
    try:
        claims = _validar(_trocar_codigo(code, t["verifier"])["id_token"], t["nonce"], cfg)
    except (ErroLogin, jwt.PyJWTError, requests.RequestException):
        raise HTTPException(403, "nao foi possivel validar a sua conta Microsoft")
    resp = RedirectResponse(".", 302)
    _cookie(resp, cfg, COOKIE_SESSAO, _selo(cfg, "sessao").dumps(
        {"email": claims.get("preferred_username") or claims.get("email") or "", "nome": claims.get("name") or ""}), SESSAO_SEGUNDOS)
    resp.delete_cookie(COOKIE_TENTATIVA)
    return resp


@router.get("/sair")
def sair():
    resp = RedirectResponse(".", 302)
    resp.delete_cookie(COOKIE_SESSAO)
    return resp
