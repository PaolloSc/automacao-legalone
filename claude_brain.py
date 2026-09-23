"""
Claude Brain — Cérebro da automação via OAuth browser login.

Fluxo de autenticação:
1. Se auth.json existe com tokens válidos → usa direto
2. Se não → abre navegador para login OAuth na Anthropic
3. Recebe callback em localhost, troca code por tokens
4. Salva tokens em auth.json para reuso

Faz refresh automático quando o access token expira.
"""

import json
import os
import sys
import time
import logging
import hashlib
import secrets
import base64
import webbrowser
import threading
import requests
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlencode, urlparse, parse_qs
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Caminho padrão para salvar tokens
_DEFAULT_AUTH_PATH = Path.home() / ".claude_brain_auth.json"

# Caminhos adicionais para buscar auth.json existente (compatibilidade)
_AUTH_PATHS = [
    _DEFAULT_AUTH_PATH,
    Path.home() / ".gsd" / "agent" / "auth.json",
]
if os.getenv("APPDATA"):
    _AUTH_PATHS.append(Path(os.getenv("APPDATA")) / "gsd" / "agent" / "auth.json")
if os.getenv("USERPROFILE"):
    _AUTH_PATHS.append(Path(os.getenv("USERPROFILE")) / ".gsd" / "agent" / "auth.json")

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_AUTH_URL = "https://console.anthropic.com/oauth/authorize"
ANTHROPIC_TOKEN_URL = "https://console.anthropic.com/v1/oauth/token"
ANTHROPIC_CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
ANTHROPIC_API_VERSION = "2023-06-01"

CALLBACK_PORT = 19485
REDIRECT_URI = f"http://localhost:{CALLBACK_PORT}/callback"

DEFAULT_MODEL = "claude-haiku-4-5-20251001"

try:
    from pydantic import BaseModel, Field

    class ClassificacaoProcesso(BaseModel):
        """Schema de classificar_processo — mesmos campos do dict legado,
        agora garantidos pelo tool-calling do LangChain (18/08/2026): o
        parse manual de ```json``` na resposta em texto livre falhava
        silenciosamente e caia num fallback generico."""

        tipo_tarefa: str = Field(
            description="CADASTRO_INICIAL, RECURSO, DECISAO, ARQUIVAMENTO ou ATUALIZACAO")
        prioridade: str = Field(description="ALTA, MEDIA ou BAIXA")
        classificacao: str = Field(description="Breve descricao da classificacao")
        campos_obrigatorios_faltando: list[str] = Field(default_factory=list)
        recomendacoes: list[str] = Field(default_factory=list)
        confianca: float = Field(description="0.0 a 1.0")
except ImportError:
    ClassificacaoProcesso = None  # langchain/pydantic nao instalado — usa o parse legado


# ---- Portao Laya (github.com/NandhaKishorM/laya) ----
# Classificador local, 1 forward pass, sem gerar texto. Nao e' um substituto do
# Claude: serve como portao de alta precisao — so' responde quando esta confiante,
# e no resto cai no Claude. Opcional: sem `pip install laya`, vai direto pro Claude.
#
# Medido em 23/09/2026 sobre 32 processos reais (gabarito = tipo_cadastro do Forms):
# com confianca >=0.6 decidiu 8 casos e acertou os 8 — e 7 deles eram classes que
# "chutar CADASTRO_INICIAL" erraria. Acuracia bruta (13/32) e' irrelevante aqui,
# porque so' agimos acima do limite.
LAYA_MIN_CONFIANCA = float(os.getenv("LAYA_MIN_CONFIANCA", "0.6"))

# Whitelist obrigatoria: `dados_processo` carrega `perguntas_forms`, que embute a
# resposta literal do Forms (vazaria o gabarito) e sozinho estoura o contexto do
# modelo. So' passam campos com sinal real sobre a etapa do processo.
_LAYA_CAMPOS = ("fase", "instancia", "procedimento", "tipo_acao", "data_distribuicao",
                "valor_causa", "probabilidade", "grau_probabilidade", "risco",
                "contingencia", "objetos", "pedidos", "descricao_pedidos")

# Instrucoes em ingles citando as chaves do estado entre crases — e' o formato dos
# presets do laya, e cobriu mais casos que a versao em portugues com a mesma precisao.
_LAYA_PERGUNTAS = {
    "tipo": {
        "type": "choice",
        "instructions": "What stage is the lawsuit in, given `fase`, `instancia` and `pedidos`?",
        "criteria": {
            "CADASTRO_INICIAL": "a new lawsuit, not yet registered, recently filed, trial phase",
            "RECURSO": "judgment was issued and a party appealed; appellate phase, second instance",
            "DECISAO": "a judgment or appellate decision was issued, there is a result to record",
            "ARQUIVAMENTO": "case closed, archived, final and unappealable",
        },
    },
}
# ponytail: sem ATUALIZACAO — o schema do Claude tem esse 5o tipo, mas ele nao
# apareceu em nenhum dos 32 casos medidos, entao nao ha como escrever um criterio
# honesto pra ele. Teto: se um processo de atualizacao chegar, o Laya nao tem o
# rotulo e pode responder outra coisa. Adicionar quando aparecer no log real.
_laya_router = None  # None = ainda nao tentou; False = indisponivel


def preaquecer_laya() -> bool:
    """Carrega o modelo fora do laco de processamento.

    Sem isso, o primeiro processo do dia paga ~57 s de carga dentro do fluxo de
    e-mail. Devolve True se o portao esta pronto. Seguro chamar varias vezes.
    """
    _classificar_com_laya({"fase": "Conhecimento"})
    return bool(_laya_router)


def _classificar_com_laya(dados_processo: dict) -> Optional[dict]:
    """Classifica o tipo de tarefa via Laya.

    Devolve None — e o chamador cai no Claude — quando o laya nao esta instalado,
    a predicao falha, nao ha campo de sinal, o rotulo e' desconhecido, ou a
    confianca fica abaixo de LAYA_MIN_CONFIANCA.
    """
    global _laya_router
    if _laya_router is None:
        try:
            from laya import Router
            _laya_router = Router()
        except Exception as e:
            logger.info(f"[LAYA] Indisponivel, usando Claude: {e}")
            _laya_router = False
    if not _laya_router:
        return None

    estado = {c: str(dados_processo[c])[:300] for c in _LAYA_CAMPOS if dados_processo.get(c)}
    if not estado:
        return None

    try:
        # model fixo: sem isso o Router manda texto PT sem acento pro checkpoint
        # 'english', que a doc do pacote mede ~21 pontos pior em nao-ingles.
        resposta = _laya_router.predict(estado, _LAYA_PERGUNTAS, model="multilingual")
        tipo = resposta["answers"]["tipo"]
        escolha, confianca = tipo["choice"], float(tipo["confidence"])
    except Exception as e:
        logger.warning(f"[LAYA] Erro na predicao, usando Claude: {e}")
        return None

    if escolha not in _LAYA_PERGUNTAS["tipo"]["criteria"]:
        logger.warning(f"[LAYA] Rotulo fora do vocabulario ({escolha!r}), usando Claude")
        return None
    if confianca < LAYA_MIN_CONFIANCA:
        logger.info(f"[LAYA] Confianca {confianca:.0%} < {LAYA_MIN_CONFIANCA:.0%}, usando Claude")
        return None

    logger.info(f"[LAYA] {escolha} (confianca {confianca:.0%}) — Claude dispensado")
    return {
        "tipo_tarefa": escolha,
        # Laya so' classifica a etapa. Prioridade/campos faltando/recomendacoes sao
        # exclusivos do Claude e hoje so' alimentam log — por isso o portao pode
        # devolver os defaults sem perder nada a jusante.
        "prioridade": "MEDIA",
        "classificacao": f"Laya (local): {escolha}",
        "campos_obrigatorios_faltando": [],
        "recomendacoes": [],
        "confianca": confianca,
    }


def _find_auth_file() -> Optional[Path]:
    """Encontra auth.json existente."""
    for p in _AUTH_PATHS:
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                # Aceita formato antigo (anthropic.type=oauth) ou novo (access_token direto)
                if "access_token" in data or (
                    isinstance(data.get("anthropic"), dict)
                    and data["anthropic"].get("access")
                ):
                    return p
            except (json.JSONDecodeError, KeyError):
                continue
    return None


def _generate_pkce() -> tuple[str, str]:
    """Gera code_verifier e code_challenge para PKCE."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


class _OAuthCallbackHandler(BaseHTTPRequestHandler):
    """Handler HTTP para receber callback OAuth."""

    auth_code: Optional[str] = None
    error: Optional[str] = None

    def do_GET(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)

        if parsed.path == "/callback":
            if "code" in params:
                _OAuthCallbackHandler.auth_code = params["code"][0]
                self._respond(200, "Login realizado com sucesso! Pode fechar esta aba.")
            elif "error" in params:
                _OAuthCallbackHandler.error = params.get("error_description", params["error"])[0]
                self._respond(400, f"Erro no login: {_OAuthCallbackHandler.error}")
            else:
                self._respond(400, "Resposta inesperada do servidor OAuth.")
        else:
            self._respond(404, "Not found")

    def _respond(self, code: int, message: str):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Claude Brain Auth</title>
<style>body{{font-family:system-ui;display:flex;justify-content:center;align-items:center;
height:100vh;margin:0;background:#f5f5f5}}
.card{{background:white;padding:2rem;border-radius:8px;box-shadow:0 2px 8px rgba(0,0,0,.1);
text-align:center;max-width:400px}}</style></head>
<body><div class="card"><h2>{'&#10004; ' if code == 200 else '&#10006; '}{message}</h2></div></body></html>"""
        self.wfile.write(html.encode("utf-8"))

    def log_message(self, format, *args):
        pass  # Silencia logs do HTTP server


def _oauth_browser_login() -> dict:
    """
    Abre navegador para login OAuth, recebe callback, retorna tokens.

    Returns:
        dict com access_token, refresh_token, expires_in
    """
    import sys
    if not sys.stdin.isatty():
        # Servidor headless (systemd): não há como abrir navegador nem receber callback
        raise RuntimeError(
            "Login OAuth interativo indisponível (sem TTY) — defina ANTHROPIC_API_KEY no .env"
        )
    verifier, challenge = _generate_pkce()
    state = secrets.token_urlsafe(32)

    # Reset handler state
    _OAuthCallbackHandler.auth_code = None
    _OAuthCallbackHandler.error = None

    # Inicia servidor local para callback
    server = HTTPServer(("127.0.0.1", CALLBACK_PORT), _OAuthCallbackHandler)
    server.timeout = 120  # 2 min timeout

    auth_params = urlencode({
        "response_type": "code",
        "client_id": ANTHROPIC_CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "scope": "user:inference",
    })

    auth_url = f"{ANTHROPIC_AUTH_URL}?{auth_params}"

    print("\n" + "=" * 60)
    print("  CLAUDE BRAIN — Autenticacao OAuth")
    print("=" * 60)
    print(f"\n  Abrindo navegador para login...")
    print(f"  Se nao abrir automaticamente, acesse:")
    print(f"  {auth_url}")
    print(f"\n  Aguardando callback em localhost:{CALLBACK_PORT}...")
    print("=" * 60 + "\n")

    webbrowser.open(auth_url)

    # Aguarda callback (bloqueia até receber request ou timeout)
    while _OAuthCallbackHandler.auth_code is None and _OAuthCallbackHandler.error is None:
        server.handle_request()

    server.server_close()

    if _OAuthCallbackHandler.error:
        raise RuntimeError(f"OAuth login falhou: {_OAuthCallbackHandler.error}")

    if not _OAuthCallbackHandler.auth_code:
        raise RuntimeError("OAuth login: timeout sem receber callback")

    # Troca code por tokens
    logger.info("[CLAUDE BRAIN] Trocando auth code por tokens...")
    resp = requests.post(
        ANTHROPIC_TOKEN_URL,
        json={
            "grant_type": "authorization_code",
            "code": _OAuthCallbackHandler.auth_code,
            "redirect_uri": REDIRECT_URI,
            "client_id": ANTHROPIC_CLIENT_ID,
            "code_verifier": verifier,
        },
        headers={"Content-Type": "application/json"},
        timeout=30,
    )

    if resp.status_code != 200:
        raise RuntimeError(
            f"Falha ao trocar code por token: {resp.status_code} {resp.text}"
        )

    return resp.json()


class ClaudeBrain:
    """
    Cerebro IA da automacao — usa Claude via OAuth token.

    Uso:
        brain = ClaudeBrain()
        resposta = brain.ask("Classifique este processo: ...")
    """

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        max_tokens: int = 4096,
        temperature: float = 0.3,
        auth_path: Optional[str] = None,
    ):
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature

        self._api_url = ANTHROPIC_API_URL

        # DeepSeek como cérebro — endpoint Anthropic-compatible (api-docs.deepseek.com)
        self._deepseek_key = os.getenv("DEEPSEEK_API_KEY", "")
        if self._deepseek_key:
            self.model = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-pro")
            self._api_url = "https://api.deepseek.com/anthropic/v1/messages"
            self._api_key = self._deepseek_key
            self._auth_path = None
            self._access_token = ""
            self._refresh_token = ""
            self._expires = 0
            logger.info(f"[CLAUDE BRAIN] Usando DeepSeek (DEEPSEEK_API_KEY) — modelo: {self.model}")
            return

        # ANTHROPIC_API_KEY dispensa OAuth (essencial em servidor headless,
        # onde o refresh token compartilhado com outra máquina é revogado)
        self._api_key = os.getenv("ANTHROPIC_API_KEY", "")
        if self._api_key:
            self._auth_path = None
            self._access_token = ""
            self._refresh_token = ""
            self._expires = 0
            logger.info("[CLAUDE BRAIN] Usando ANTHROPIC_API_KEY (sem OAuth).")
            logger.info(f"[CLAUDE BRAIN] Inicializado — modelo: {self.model}")
            return

        # Tenta encontrar auth.json existente
        path = Path(auth_path) if auth_path else _find_auth_file()

        if path and path.exists():
            self._auth_path = path
            self._load_tokens()
        else:
            # Nenhum token salvo → login via navegador
            logger.info("[CLAUDE BRAIN] Nenhum token encontrado. Iniciando login via navegador...")
            token_data = _oauth_browser_login()
            self._auth_path = Path(auth_path) if auth_path else _DEFAULT_AUTH_PATH
            self._access_token = token_data["access_token"]
            self._refresh_token = token_data.get("refresh_token", "")
            self._expires = int(time.time() * 1000) + token_data.get("expires_in", 3600) * 1000
            self._save_tokens()
            logger.info("[CLAUDE BRAIN] Login OAuth concluido. Tokens salvos.")

        logger.info(f"[CLAUDE BRAIN] Inicializado — modelo: {self.model}")

    def _load_tokens(self):
        """Carrega tokens do auth.json (suporta formato antigo e novo)."""
        data = json.loads(self._auth_path.read_text(encoding="utf-8"))

        # Formato novo (direto)
        if "access_token" in data:
            self._access_token = data["access_token"]
            self._refresh_token = data.get("refresh_token", "")
            self._expires = data.get("expires", 0)
            return

        # Formato antigo (anthropic.type=oauth)
        anthropic = data.get("anthropic", {})
        if anthropic.get("type") == "oauth":
            self._access_token = anthropic["access"]
            self._refresh_token = anthropic["refresh"]
            self._expires = anthropic.get("expires", 0)
            return

        raise ValueError("auth.json nao contem tokens OAuth validos")

    def _save_tokens(self):
        """Salva tokens no auth.json."""
        # Se arquivo existe, tenta preservar formato
        if self._auth_path.exists():
            try:
                data = json.loads(self._auth_path.read_text(encoding="utf-8"))
                if "anthropic" in data and isinstance(data["anthropic"], dict):
                    data["anthropic"]["access"] = self._access_token
                    data["anthropic"]["refresh"] = self._refresh_token
                    data["anthropic"]["expires"] = self._expires
                    self._auth_path.write_text(
                        json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
                    )
                    return
            except (json.JSONDecodeError, KeyError):
                pass

        # Formato novo
        data = {
            "access_token": self._access_token,
            "refresh_token": self._refresh_token,
            "expires": self._expires,
        }
        self._auth_path.parent.mkdir(parents=True, exist_ok=True)
        self._auth_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def _is_expired(self) -> bool:
        return time.time() * 1000 >= (self._expires - 60_000)

    def _refresh_access_token(self):
        """Renova access token via refresh token. Se falhar, tenta re-login via navegador."""
        if self._api_key:
            return
        logger.info("[CLAUDE BRAIN] Renovando access token...")
        try:
            resp = requests.post(
                ANTHROPIC_TOKEN_URL,
                json={
                    "grant_type": "refresh_token",
                    "refresh_token": self._refresh_token,
                    "client_id": ANTHROPIC_CLIENT_ID,
                },
                headers={"Content-Type": "application/json"},
                timeout=30,
            )
            if resp.status_code == 200:
                body = resp.json()
                self._access_token = body["access_token"]
                self._refresh_token = body.get("refresh_token", self._refresh_token)
                self._expires = int(time.time() * 1000) + body.get("expires_in", 3600) * 1000
                self._save_tokens()
                logger.info("[CLAUDE BRAIN] Token renovado com sucesso")
                return
            else:
                logger.warning(f"[CLAUDE BRAIN] Refresh falhou ({resp.status_code}). Tentando re-login...")
        except requests.RequestException as e:
            logger.warning(f"[CLAUDE BRAIN] Erro no refresh: {e}. Tentando re-login...")

        # Fallback: re-login via navegador
        token_data = _oauth_browser_login()
        self._access_token = token_data["access_token"]
        self._refresh_token = token_data.get("refresh_token", "")
        self._expires = int(time.time() * 1000) + token_data.get("expires_in", 3600) * 1000
        self._save_tokens()

    def _get_headers(self) -> dict:
        if self._api_key:
            return {
                "x-api-key": self._api_key,
                "anthropic-version": ANTHROPIC_API_VERSION,
                "Content-Type": "application/json",
            }
        if self._is_expired():
            self._refresh_access_token()
        return {
            "Authorization": f"Bearer {self._access_token}",
            "anthropic-version": ANTHROPIC_API_VERSION,
            "Content-Type": "application/json",
        }

    def send_message(
        self,
        messages: list[dict],
        system: Optional[str] = None,
        model: Optional[str] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> dict:
        modelo = model or self.model
        if self._deepseek_key and not modelo.startswith("deepseek"):
            modelo = self.model
        payload = {
            "model": modelo,
            "max_tokens": max_tokens or self.max_tokens,
            "temperature": temperature if temperature is not None else self.temperature,
            "messages": messages,
        }
        if system:
            payload["system"] = system

        headers = self._get_headers()

        try:
            resp = requests.post(
                self._api_url, json=payload, headers=headers, timeout=120,
            )

            if resp.status_code == 401:
                logger.warning("[CLAUDE BRAIN] 401 — tentando refresh...")
                self._refresh_access_token()
                headers = self._get_headers()
                resp = requests.post(
                    self._api_url, json=payload, headers=headers, timeout=120,
                )

            if resp.status_code == 429:
                max_attempts = 5
                for attempt in range(1, max_attempts + 1):
                    # Backoff exponencial: 30s, 60s, 120s, 240s, 480s
                    backoff_default = 30 * (2 ** (attempt - 1))
                    retry_after = int(resp.headers.get("retry-after", backoff_default))
                    logger.warning(
                        f"[CLAUDE BRAIN] 429 rate limit — aguardando {retry_after}s "
                        f"({attempt}/{max_attempts})"
                    )
                    time.sleep(retry_after)
                    resp = requests.post(
                        self._api_url, json=payload, headers=self._get_headers(), timeout=120,
                    )
                    if resp.status_code != 429:
                        break

            resp.raise_for_status()
            return resp.json()

        except requests.RequestException as e:
            logger.error(f"[CLAUDE BRAIN] Erro na chamada: {e}")
            raise

    def ask(
        self,
        prompt: str,
        system: Optional[str] = None,
        model: Optional[str] = None,
    ) -> str:
        messages = [{"role": "user", "content": prompt}]
        response = self.send_message(messages, system=system, model=model)
        content = response.get("content", [])
        return "".join(
            block.get("text", "") for block in content if block.get("type") == "text"
        )

    def _chat_model_langchain(self):
        """Modelo LangChain equivalente ao provedor ja' escolhido no __init__.

        So' cobre os dois casos com chave estatica (DeepSeek e Anthropic
        direto) — o fluxo OAuth (sem DEEPSEEK_API_KEY/ANTHROPIC_API_KEY) nao
        tem integracao pronta no LangChain pra o access_token com refresh
        que essa classe implementa; nesse caso quem chama cai pro parse
        legado (18/08/2026).
        """
        if self._deepseek_key:
            from langchain_deepseek import ChatDeepSeek
            # deepseek-v4-pro (default de self.model) roda em "thinking mode",
            # que a API do DeepSeek recusa com tool_choice forcado — structured
            # output exige isso. deepseek-chat e' o modelo sem thinking,
            # confirmado ao vivo que aceita tool-calling (18/08/2026).
            modelo_structured = os.getenv("DEEPSEEK_MODEL_STRUCTURED", "deepseek-chat")
            return ChatDeepSeek(model=modelo_structured, api_key=self._deepseek_key,
                                 temperature=self.temperature)
        if self._api_key:
            from langchain_anthropic import ChatAnthropic
            return ChatAnthropic(model=self.model, api_key=self._api_key,
                                  temperature=self.temperature)
        return None

    def classificar_processo(self, dados_processo: dict) -> dict:
        laya = _classificar_com_laya(dados_processo)
        if laya is not None:
            return laya
        if ClassificacaoProcesso is not None:
            try:
                modelo = self._chat_model_langchain()
            except ImportError:
                modelo = None
            if modelo is not None:
                return self._classificar_processo_structured(modelo, dados_processo)
        return self._classificar_processo_legado(dados_processo)

    def _classificar_processo_structured(self, modelo, dados_processo: dict) -> dict:
        system = ("Voce e um assistente juridico especializado em direito do "
                   "trabalho brasileiro. Classifique processos e recomende "
                   "acoes para cadastro no sistema LegalOne.")
        prompt = (
            "Analise os seguintes dados de processo extraidos de um "
            "formulario Microsoft Forms e classifique para cadastro no "
            "LegalOne:\n\n```json\n"
            + json.dumps(dados_processo, ensure_ascii=False, indent=2, default=str)
            + "\n```\n\nClassifique o tipo de tarefa, prioridade, e liste "
              "campos obrigatorios que estao faltando."
        )
        try:
            estruturado = modelo.with_structured_output(ClassificacaoProcesso).invoke(
                [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
            )
            return estruturado.model_dump()
        except Exception as e:
            logger.warning(f"[CLAUDE BRAIN] Structured output falhou, usando parse legado: {e}")
            return self._classificar_processo_legado(dados_processo)

    def _classificar_processo_legado(self, dados_processo: dict) -> dict:
        system = """Voce e um assistente juridico especializado em direito do trabalho brasileiro.
Sua funcao e classificar processos e recomendar acoes para cadastro no sistema LegalOne.

Responda SEMPRE em JSON valido com a seguinte estrutura:
{
    "tipo_tarefa": "CADASTRO_INICIAL|RECURSO|DECISAO|ARQUIVAMENTO|ATUALIZACAO",
    "prioridade": "ALTA|MEDIA|BAIXA",
    "classificacao": "breve descricao da classificacao",
    "campos_obrigatorios_faltando": ["lista de campos que faltam"],
    "recomendacoes": ["lista de acoes recomendadas"],
    "confianca": 0.0 a 1.0
}"""

        prompt = f"""Analise os seguintes dados de processo extraidos de um formulario Microsoft Forms
e classifique para cadastro no LegalOne:

```json
{json.dumps(dados_processo, ensure_ascii=False, indent=2, default=str)}
```

Classifique o tipo de tarefa, prioridade, e liste campos obrigatorios que estao faltando."""

        resposta_texto = self.ask(prompt, system=system)

        try:
            texto = resposta_texto.strip()
            if "```json" in texto:
                texto = texto.split("```json")[1].split("```")[0].strip()
            elif "```" in texto:
                texto = texto.split("```")[1].split("```")[0].strip()
            return json.loads(texto)
        except (json.JSONDecodeError, IndexError):
            logger.warning("[CLAUDE BRAIN] Resposta nao e JSON valido, retornando raw")
            return {
                "tipo_tarefa": "GENERICO",
                "prioridade": "MEDIA",
                "classificacao": resposta_texto[:500],
                "campos_obrigatorios_faltando": [],
                "recomendacoes": [],
                "confianca": 0.5,
                "raw_response": resposta_texto,
            }

    def analisar_pagina(self, html_ou_texto: str, instrucao: str) -> str:
        system = """Voce e um assistente de automacao web especializado no sistema LegalOne.
Analise o conteudo da pagina e forneca orientacoes precisas sobre como proceder.
Seja direto e especifico — o resultado sera usado por codigo de automacao."""

        prompt = f"""Instrucao: {instrucao}

Conteudo da pagina:
{html_ou_texto[:8000]}"""

        return self.ask(prompt, system=system)

    def decidir_acao(self, contexto: str, opcoes: list[str]) -> int:
        opcoes_fmt = "\n".join(f"{i}. {op}" for i, op in enumerate(opcoes))
        system = "Responda APENAS com o numero da opcao escolhida (0, 1, 2, ...). Nada mais."
        prompt = f"""Contexto: {contexto}

Opcoes disponiveis:
{opcoes_fmt}

Qual opcao e a mais adequada? Responda apenas o numero."""

        resposta = self.ask(prompt, system=system).strip()

        try:
            idx = int(resposta.split()[0].strip("."))
            if 0 <= idx < len(opcoes):
                return idx
        except (ValueError, IndexError):
            pass

        logger.warning(f"[CLAUDE BRAIN] Resposta inesperada: {resposta}, usando opcao 0")
        return 0


# ---- Instancia global singleton ----
_instance: Optional[ClaudeBrain] = None


def get_brain(**kwargs) -> ClaudeBrain:
    """Retorna instancia singleton do ClaudeBrain."""
    global _instance
    if _instance is None:
        _instance = ClaudeBrain(**kwargs)
    return _instance


# ---- Teste rapido ----
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    brain = ClaudeBrain()
    print("Token carregado. Testando...")
    resposta = brain.ask("Diga 'OK' se voce esta funcionando.")
    print(f"Resposta: {resposta}")
