"""
Automação Completa: Outlook + Microsoft Forms + LegalOne
Monitora emails do Forms e cadastra automaticamente no LegalOne
"""

import asyncio
import logging
import sys
import threading
import concurrent.futures
import os
import re
import smtplib
import subprocess
import traceback
import unicodedata
from html import escape as _html_escape
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from dotenv import load_dotenv
import requests

# Forçar encoding UTF-8 no stdout/stderr em Windows (evita UnicodeEncodeError em prints)
import sys as _sys
if _sys.platform == "win32":
    try:
        _sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        _sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

# Carrega variáveis do .env antes de qualquer import que use os.getenv
load_dotenv()
try:
    from outlook_monitor import OutlookMonitor as OutlookMonitorDesktop
    OUTLOOK_DESKTOP_DISPONIVEL = True
except ImportError:
    OutlookMonitorDesktop = None
    OUTLOOK_DESKTOP_DISPONIVEL = False

try:
    from outlook_monitor_graph import OutlookMonitorGraph
    OUTLOOK_GRAPH_DISPONIVEL = True
except ImportError:
    OutlookMonitorGraph = None
    OUTLOOK_GRAPH_DISPONIVEL = False
from utils.log_formatter import setup_logging
from config_automacao import LOGGING_CONFIG, FORMS_TIPOS
import equipe

from legalone_cadastro import LegalOneCadastro, _titulo_pt
from forms_mapping import TIPO_TAREFA_POR_CADASTRO as TIPO_TAREFA_TRABALHISTA
from forms_mapping import detectar_tipo_cadastro as detectar_tipo_trabalhista

try:
    import forms_mapping_civel
    CIVEL_DISPONIVEL = True
except Exception as _civel_err:
    CIVEL_DISPONIVEL = False
    forms_mapping_civel = None

try:
    from claude_brain import ClaudeBrain, preaquecer_laya
    CLAUDE_BRAIN_DISPONIVEL = True
except Exception as _brain_err:
    CLAUDE_BRAIN_DISPONIVEL = False

# Configurar logging com novo sistema.
# Sob pytest o log NAO vai para o arquivo de producao: as fixtures (ALFA/BETA/GAMA,
# pipeline mockado) escreviam '[QA] CNPJ INVALIDO' e '[OK] PROCESSO CADASTRADO!' no
# automacao_legalone.log e faziam a rodada de teste parecer cadastro real — em
# 30/07 isso me levou a dar como cadastrado um processo que tinha falhado.
_sob_teste = 'pytest' in sys.modules or 'PYTEST_CURRENT_TEST' in os.environ
logger, formatter = setup_logging(
    verbosity=LOGGING_CONFIG.get('nivel', 'NORMAL'),
    log_file=None if _sob_teste else LOGGING_CONFIG.get('arquivo_geral', 'automacao_legalone.log'),
    show_empty_fields=LOGGING_CONFIG.get('mostrar_campos_vazios', False)
)


def escolher_cadastro() -> str:
    """Decide o backend de cadastro: 'http' (form interno da tela, flag
    LEGALONE_CADASTRO_HTTP), 'api' se a flag da API estiver ligada, senao 'browser'."""
    if os.getenv("LEGALONE_CADASTRO_HTTP", "").strip().lower() in ("1", "true", "sim"):
        return "http"
    from config_automacao import LEGALONE_API_CONFIG
    return "api" if LEGALONE_API_CONFIG.get("use_api") else "browser"


def cnj_valido(cnj) -> bool:
    """CNJ so serve pro cadastro se tiver os 20 digitos da numeracao unica.

    O teste antigo era `if not cnj`, e em 11/08/2026 passou o CNJ '. . .' —
    o '...' do menu do Forms, raspado da tela porque a sessao tinha expirado.
    Com dados vazios o ciclo foi ate o LegalOne, nao cadastrou nada e ainda
    mandou e-mail de sucesso. Texto de pagina nao chega a 20 digitos.
    """
    return len(re.sub(r'\D', '', str(cnj or ''))) == 20


def _id_opcional(valor):
    if valor in (None, ""):
        return None
    return int(valor)


def aviso_monitoramento_descartado(dados_processo: dict | None) -> dict | None:
    """Aviso para o e-mail quando o LegalOne descartou o monitoramento ao salvar.

    O bot clica em 'solicitar' e loga sucesso, mas o selo final do recurso e'
    'Monitoramento não solicitado' (CNJ que o tribunal nao conhece / fora da
    consulta publica). Sem este aviso, ninguem fica sabendo que o recurso nasceu
    sem monitoramento. So' dispara para NAO_SOLICITADO — DESCONHECIDO nao alarma.
    """
    dados = dados_processo or {}
    if dados.get('monitoramento_selo') != 'NAO_SOLICITADO':
        return None
    cnj = dados.get('cnj') or 'N/A'
    pasta = dados.get('numero_pasta') or 'N/A'
    return {
        'prefixo_assunto': '[SEM MONITORAMENTO] ',
        'html': (
            '<div style="margin-top:12px;padding:12px;border-left:4px solid #cc0000;'
            'background:#fdecec;color:#8b0000;"><strong>⚠ Monitoramento NÃO SOLICITADO</strong>'
            f'<p>O recurso do CNJ {cnj} (pasta {pasta}) foi criado, mas o LegalOne descartou '
            'o pedido de monitoramento ao salvar — em geral o tribunal não reconhece o número '
            'ou o processo não está na consulta pública.</p>'
            '<p><strong>Ação necessária:</strong> abra o recurso no LegalOne, entre em '
            '<em>Ir para edição</em> e solicite o monitoramento manualmente (ou confirme o CNJ).</p></div>'
        ),
        'texto': (
            f'ATENÇÃO: monitoramento NÃO SOLICITADO — o LegalOne descartou o pedido do CNJ {cnj} '
            f'(pasta {pasta}). Solicite manualmente na edição do recurso.\n'
        ),
    }


def rotulos_email_sucesso(
    dados_processo: dict | None,
    pasta_existente: str | None = None,
) -> dict:
    """Assunto/titulo/verbo do e-mail OK conforme o tipo da tarefa.

    Decisao e cadastro inicial nao podem sair com o mesmo '[OK CADASTRO]':
    o log de 10/08 (CNJ 0013231) mostrou DECISOES → DECISAO no Forms e o
    e-mail ainda dizia 'cadastro concluido' com Pasta N/A.
    """
    dados = dados_processo or {}
    cnj = dados.get('cnj') or 'N/A'
    pasta = dados.get('numero_pasta') or 'N/A'
    tipo = (
        dados.get('tipo_tarefa_identificada')
        or dados.get('tipo_cadastro_canonico')
        or ''
    )
    tipo_u = str(tipo).strip().upper()

    if pasta_existente:
        return {
            'titulo': f"ℹ️ Já cadastrado — nada a fazer ({pasta_existente})",
            'verbo': 'Já cadastrado, nada a fazer',
            'assunto': f"[JA CADASTRADO] CNJ {cnj} — nada a fazer ({pasta_existente})",
            'tipo_label': 'Já cadastrado',
        }

    if tipo_u in ('DECISAO', 'DECISOES', 'DECISÕES'):
        return {
            'titulo': '✅ Decisão registrada',
            'verbo': 'Decisão registrada',
            'assunto': f"[OK DECISAO] Pasta {pasta} — CNJ {cnj} — decisão registrada",
            'tipo_label': 'Decisão',
        }
    if 'ARQUIV' in tipo_u:
        return {
            'titulo': '✅ Arquivamento concluído',
            'verbo': 'Arquivamento concluído',
            'assunto': f"[OK ARQUIVAMENTO] Pasta {pasta} — CNJ {cnj} — arquivamento concluído",
            'tipo_label': 'Arquivamento',
        }
    if tipo_u in ('RECURSO', 'RECURSO_CIVEL'):
        return {
            'titulo': '✅ Recurso registrado',
            'verbo': 'Recurso registrado',
            'assunto': f"[OK RECURSO] Pasta {pasta} — CNJ {cnj} — recurso registrado",
            'tipo_label': 'Recurso',
        }
    return {
        'titulo': '✅ Cadastro concluído',
        'verbo': 'Cadastro concluído',
        'assunto': f"[OK CADASTRO] Pasta {pasta} — CNJ {cnj} — cadastro concluído",
        'tipo_label': 'Cadastro inicial',
    }


LEGALONE_HOME = 'https://firm.legalone.com.br/home'


def _link_do_processo(dados_processo: dict) -> str:
    """Botao 'Abrir no Legal One' do card. Sempre devolve uma URL valida (o card recusa
    OpenUrl vazio): o processo quando ha id e modelo em LEGALONE_PROCESSO_URL, senao a home."""
    modelo = os.getenv('LEGALONE_PROCESSO_URL', '')
    pid = dados_processo.get('legalone_api_id')
    return modelo.format(id=pid) if modelo and pid else LEGALONE_HOME


def _montar_payload_teams_validacao(
    dados_processo: dict, advogado_nome: str, advogado_email: str, maria_email: str
) -> dict:
    """Payload pro fluxo do Power Automate que posta o Adaptive Card
    Validei/Nao validei pro advogado e, no clique, avisa a Maria — ver
    docs/FLUXO_TEAMS_VALIDACAO.md. Puro — a chamada HTTP fica em
    _notificar_teams_sucesso."""
    return {
        'cnj': dados_processo.get('cnj', 'N/A'),
        'pasta': dados_processo.get('numero_pasta') or 'N/A',
        'cliente': dados_processo.get('cliente') or dados_processo.get('autor') or 'N/A',
        'contrario': dados_processo.get('contrario') or dados_processo.get('reu') or 'N/A',
        'advogado_nome': advogado_nome,
        'advogado_email': advogado_email,
        'maria_email': maria_email,
        'link': _link_do_processo(dados_processo),
    }


def detectar_tipo_forms_pelo_assunto(subject: str | None) -> dict:
    """Escolhe o mapeador/natureza default a partir do assunto do e-mail."""
    subject_norm = str(subject or "").lower()
    for cfg in FORMS_TIPOS:
        if cfg["assunto_filtro"].lower() in subject_norm:
            return cfg
    # Fallback: trabalhista
    return {
        "assunto_filtro": "Cadastro de processos NOVOS LegalOne trabalhista",
        "modulo_mapeamento": "forms_mapping",
        "natureza_default": "Trabalhista",
    }


class AutomacaoLegalOne:
    """Orquestra todo o fluxo de automação"""

    DESTINATARIO_ERRO_PADRAO = 'seu_email@exemplo.com'

    def __init__(self, config=None):
        self.config = {
            'outlook': {
                'assunto_filtro': [cfg["assunto_filtro"] for cfg in FORMS_TIPOS],
                'remetente_filtro': 'microsoft',  # Forms manda de forms.mail.microsoft (sem .com)
                'intervalo_checagem': 300,
                'fonte_email': os.getenv('EMAIL_SOURCE', 'auto'),
            },
            'legalone': {
                'username': os.getenv('LEGALONE_USERNAME', 'seu_email@exemplo.com'),
                'password': os.getenv('LEGALONE_PASSWORD', ''),
            },
            'modo_automatico': True,
        }

        # Merge config personalizado (suporta dicionarios aninhados)
        if config:
            for key, value in config.items():
                if isinstance(value, dict) and key in self.config:
                    self.config[key].update(value)
                else:
                    self.config[key] = value

        # Armazena o formatter para uso posterior
        global formatter
        self.formatter = formatter

        self.skip_email = self.config.get('skip_email', False)
        self.monitor_outlook = None
        # Uma instancia so' de LegalOneApiCadastro pra rodada inteira: o
        # client (token OAuth) e o FieldResolver (cache de catalogos)
        # ficam vivos entre processos, em vez de recriar tudo a cada um
        # (token novo + GETs de catalogo repetidos), o que multiplicava
        # o consumo de cota da API por ~2,3x sem necessidade.
        self._cad_api = None

        if not self.skip_email:
            self.email_mode = self._resolver_modo_email(self.config.get('outlook'))
            if self.email_mode == 'graph':
                if not OUTLOOK_GRAPH_DISPONIVEL:
                    raise RuntimeError("Modo Graph API selecionado, mas outlook_monitor_graph não está disponível.")
                faltando = self._validar_graph_envs()
                if faltando:
                    raise RuntimeError(
                        "Modo Graph API selecionado, mas faltam variáveis de ambiente: "
                        + ', '.join(faltando)
                    )
            else:
                if not OUTLOOK_DESKTOP_DISPONIVEL:
                    raise RuntimeError("Modo Desktop selecionado, mas pywin32 não está instalado. Instale com: pip install pywin32")

            monitor_class = OutlookMonitorGraph if self.email_mode == 'graph' else OutlookMonitorDesktop
            self.monitor_outlook = monitor_class(
                assunto_filtro=self.config['outlook']['assunto_filtro'],
                remetente_filtro=self.config['outlook']['remetente_filtro'],
                intervalo_checagem=self.config['outlook']['intervalo_checagem']
            )
        else:
            self.email_mode = None

        agentql_api_key = os.getenv("AGENTQL_API_KEY", "")
        env_flag = os.getenv("LEGALONE_USE_AGENTQL")
        if env_flag is None:
            use_agentql = bool(agentql_api_key)
        else:
            use_agentql = env_flag.strip().lower() in ("1", "true", "yes", "y")

        self.legalone = LegalOneCadastro(
            username=self.config['legalone']['username'],
            password=self.config['legalone']['password'],
            use_agentql=use_agentql,
            agentql_api_key=agentql_api_key,
        )

        self.stats = {
            'emails_recebidos': 0,
            'processos_cadastrados': 0,
            'erros': 0,
            'inicio': datetime.now()
        }

        # --- Event loop persistente em thread dedicada ---
        # O Playwright async precisa que o event loop permaneça vivo entre
        # chamadas para que os objetos (browser, context, page) não fiquem
        # vinculados a um loop morto.
        self._async_loop = asyncio.new_event_loop()
        self._async_thread = threading.Thread(
            target=self._async_loop.run_forever,
            daemon=True,
            name="forms-async-loop",
        )
        self._async_thread.start()

        # --- Claude Brain (cérebro IA) ---
        self.brain = None
        if CLAUDE_BRAIN_DISPONIVEL:
            try:
                self.brain = ClaudeBrain()
                logger.info(f"{formatter.SYMBOLS['star']} Claude Brain ativo — IA como cérebro da automação")
                # Carrega o Laya aqui, fora do laço: senão o primeiro processo do dia
                # pagaria ~57 s de carga do modelo no meio do fluxo de e-mail.
                if preaquecer_laya():
                    logger.info("[LAYA] Portão local pronto — dispensa o Claude quando confiante")
            except Exception as e:
                logger.warning(f"[BRAIN] Claude Brain indisponível: {e}")
        
        logger.info(f"{formatter.SYMBOLS['star']} Automação LegalOne Inicializada")
        logger.info(f"{formatter.SYMBOLS['arrow']} Nível de log: {LOGGING_CONFIG.get('nivel', 'NORMAL')}")
        logger.info(f"{formatter.SYMBOLS['arrow']} Fonte de emails: {'Graph API' if self.email_mode == 'graph' else 'Outlook Desktop (COM)'}")

    @staticmethod
    def _resolver_modo_email(config_outlook):
        """Define se o monitor de emails será desktop (COM) ou Graph API."""
        modo = str((config_outlook or {}).get('fonte_email') or os.getenv('EMAIL_SOURCE') or 'auto').strip().lower()

        if modo in {'graph', 'api', 'cloud'}:
            return 'graph'
        if modo in {'desktop', 'outlook', 'com'}:
            return 'desktop'

        graph_envs = [
            os.getenv('AZURE_TENANT_ID'),
            os.getenv('AZURE_CLIENT_ID'),
            os.getenv('AZURE_CLIENT_SECRET'),
            os.getenv('GRAPH_USER_EMAIL'),
        ]
        return 'graph' if all(graph_envs) else 'desktop'

    @staticmethod
    def _validar_graph_envs():
        faltando = [
            nome for nome in (
                'AZURE_TENANT_ID',
                'AZURE_CLIENT_ID',
                'AZURE_CLIENT_SECRET',
                'GRAPH_USER_EMAIL',
            ) if not os.getenv(nome)
        ]
        return faltando

    @staticmethod
    def _normalizar_chave_campo(valor):
        if valor is None:
            return ''
        texto = unicodedata.normalize('NFKD', str(valor))
        texto = ''.join(ch for ch in texto if not unicodedata.combining(ch))
        texto = texto.lower().strip()
        texto = ''.join(ch if ch.isalnum() else ' ' for ch in texto)
        return ' '.join(texto.split())

    @classmethod
    def _valor_outro_dado_valido(cls, valor):
        valor_norm = cls._normalizar_chave_campo(valor)
        if not valor_norm:
            return False
        marcadores_invalidos = (
            'nenhuma resposta fornecida',
            'texto multilinha',
            'texto de linha unica',
            'texto linha unica',
            'requer resposta',
            'obrigatoria',
            'opcao unica',
            'multipla escolha',
        )
        return not any(marcador in valor_norm for marcador in marcadores_invalidos)

    @classmethod
    def _obter_outro_dado(cls, dados_processo, *aliases, permitir_parcial=True):
        outros = (dados_processo or {}).get('outros_dados') or {}
        if not isinstance(outros, dict) or not outros:
            return None

        aliases_norm = [
            cls._normalizar_chave_campo(alias)
            for alias in aliases
            if cls._normalizar_chave_campo(alias)
        ]
        if not aliases_norm:
            return None

        for chave, valor in outros.items():
            if not cls._valor_outro_dado_valido(valor):
                continue
            chave_norm = cls._normalizar_chave_campo(chave)
            if chave_norm in aliases_norm:
                return valor

        if not permitir_parcial:
            return None

        for chave, valor in outros.items():
            if not cls._valor_outro_dado_valido(valor):
                continue
            chave_norm = cls._normalizar_chave_campo(chave)
            if any(
                chave_norm.startswith(alias_norm)
                or alias_norm in chave_norm
                for alias_norm in aliases_norm
            ):
                return valor

        return None

    _CNPJ_RE = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/\d{4}-?\d{2}\b")

    @staticmethod
    def _cnpj_dv_ok(cnpj: str) -> bool:
        """Valida os dígitos verificadores de um CNPJ."""
        nums = [int(c) for c in re.sub(r"\D", "", cnpj)]
        if len(nums) != 14 or len(set(nums)) == 1:
            return False
        for n_dig, pesos in (
            (12, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]),
            (13, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]),
        ):
            resto = sum(d * p for d, p in zip(nums[:n_dig], pesos)) % 11
            if nums[n_dig] != (0 if resto < 2 else 11 - resto):
                return False
        return True

    # BrasilAPI limita a poucas consultas por minuto (429). O mesmo CNPJ reaparece a
    # cada reprocessamento do mesmo email — cache por processo ja' derruba o grosso.
    # ponytail: cache em memoria; se o 429 voltar, e' hora de espacar as chamadas.
    @staticmethod
    @lru_cache(maxsize=256)
    def _consultar_receita_cached(num: str):
        return requests.get(f"https://brasilapi.com.br/api/cnpj/v1/{num}", timeout=15)

    @staticmethod
    def _descartar_contrato_fora_do_cadastro(dados_processo: dict) -> None:
        """Recurso, decisao e arquivamento nao carregam contrato de honorario: o agente Copilot as
        vezes preenche (ex.: Hon - 0000080/001) e o valor nao pode seguir para o Legal One."""
        for chave in ("contrato_honorarios", "negociacao_contrato"):
            dados_processo.pop(chave, None)
        outros = dados_processo.get("outros_dados")
        if isinstance(outros, dict):
            outros.pop("contrato_honorarios", None)

    @staticmethod
    def _falta_contrato_honorarios(dados_processo: dict, tipo_tarefa: str) -> bool:
        if tipo_tarefa not in ("GENERICO", "CADASTRO_INICIAL"):
            return False
        valor = (dados_processo.get('negociacao_contrato') or dados_processo.get('contrato_honorarios')
                 or (dados_processo.get('outros_dados') if isinstance(dados_processo.get('outros_dados'), dict) else {}).get('contrato_honorarios'))
        return not str(valor or '').strip()

    def _validar_cnpjs(self, dados_processo: dict) -> None:
        """CNPJ inválido/placeholder vira warning no QA e no email de conferência (não aborta)."""
        vistos = set()
        # list(): o warning insere '_qa_warnings' no próprio dict durante a iteração
        for campo, valor in list(dados_processo.items()):
            if not isinstance(valor, str):
                continue
            for cnpj in self._CNPJ_RE.findall(valor):
                if cnpj in vistos:
                    continue
                vistos.add(cnpj)
                if not self._cnpj_dv_ok(cnpj):
                    aviso = f"CNPJ INVÁLIDO em '{campo}': {cnpj} — conferir o CNPJ real e corrigir no LegalOne"
                    dados_processo.setdefault('_qa_warnings', []).append(aviso)
                    logger.warning(f"[QA] ⚠ {aviso}")
                else:
                    self._conferir_cnpj_receita(campo, valor, cnpj, dados_processo)

    _STOPWORDS_RAZAO = {
        'LTDA', 'SA', 'S.A', 'S/A', 'ME', 'EPP', 'EIRELI', 'CIA',
        'DE', 'DO', 'DA', 'DOS', 'DAS', 'E', 'EM', 'COMERCIO', 'SERVICOS',
    }

    @classmethod
    def _tokens_razao(cls, texto: str) -> set[str]:
        return {
            t for t in re.split(r"\W+", texto.upper())
            if len(t) >= 3 and t not in cls._STOPWORDS_RAZAO and not t.isdigit()
        }

    def _conferir_cnpj_receita(self, campo: str, valor: str, cnpj: str, dados_processo: dict) -> None:
        """Consulta o CNPJ na Receita (BrasilAPI) e alerta se não existir ou a razão social não bater."""
        num = re.sub(r"\D", "", cnpj)
        try:
            resp = self._consultar_receita_cached(num)
        except requests.RequestException as e:
            logger.warning(f"[QA] Receita indisponível para CNPJ {cnpj}: {e}")
            return
        if resp.status_code == 404:
            aviso = f"CNPJ {cnpj} em '{campo}' NÃO consta na Receita Federal — conferir o CNPJ real"
            dados_processo.setdefault('_qa_warnings', []).append(aviso)
            logger.warning(f"[QA] ⚠ {aviso}")
            return
        if resp.status_code != 200:
            logger.warning(f"[QA] Receita retornou {resp.status_code} para CNPJ {cnpj} — conferência pulada")
            return
        razao = (resp.json().get('razao_social') or '').strip()
        if not razao:
            return
        # ponytail: comparação por interseção de palavras; trocar por fuzzy match se der falso alarme
        if self._tokens_razao(razao) & self._tokens_razao(valor):
            logger.info(f"[QA] ✅ CNPJ {cnpj} confere na Receita: {razao}")
        else:
            aviso = (
                f"CNPJ {cnpj} em '{campo}' pertence a '{razao}' na Receita — "
                f"não confere com o nome informado"
            )
            dados_processo.setdefault('_qa_warnings', []).append(aviso)
            logger.warning(f"[QA] ⚠ {aviso}")

    def _get_cad_api(self):
        """Instancia (uma vez so') o cadastro via API LegalOne. Reaproveitado
        entre processos: o token OAuth (valido ~1h) e os catalogos de
        sistema (natureza, status, tipo de acao, etc.) ficam em cache no
        client/resolver, em vez de serem buscados de novo a cada processo."""
        if self._cad_api is None:
            from config_automacao import LEGALONE_API_CONFIG as _api_cfg
            from legalone_api_cadastro import LegalOneApiCadastro

            self._cad_api = LegalOneApiCadastro(
                default_status_id=_id_opcional(_api_cfg.get("default_status_id")),
                default_office_id=_id_opcional(_api_cfg.get("default_office_id")),
            )
        return self._cad_api

    def _destinatarios_erro(self) -> list[str]:
        bruto = (
            os.getenv('LEGALONE_ERROR_EMAIL_TO')
            or os.getenv('ERROR_NOTIFICATION_EMAILS')
            or self.DESTINATARIO_ERRO_PADRAO
        )
        destinos = []
        for item in str(bruto).replace(';', ',').split(','):
            email = item.strip()
            if email:
                destinos.append(email)
        return destinos or [self.DESTINATARIO_ERRO_PADRAO]

    @staticmethod
    def _email_do_respondente(email_data: dict | None) -> str | None:
        """E-mail de quem preencheu o Forms, para a confirmacao de sucesso.

        So' entra no e-mail de SUCESSO: quando da' erro, quem precisa agir e'
        quem cuida do bot, nao quem respondeu o formulario. O Forms so' diz o
        nome ("nova resposta de Fulano"), entao o e-mail sai do equipe.py —
        que devolve None se o nome for ambiguo, e ai' ninguem extra e' avisado.
        """
        nome = (email_data or {}).get('respondente')
        if not nome:
            return None
        try:
            from equipe import resolver
            achado = resolver(nome)
        except Exception as e:
            logger.warning(f"[EMAIL-OK] respondente '{nome}' nao resolvido: {e}")
            return None
        if not achado:
            logger.info(f"[EMAIL-OK] respondente '{nome}' ambiguo/desconhecido — sem copia")
            return None
        return achado[1]

    @staticmethod
    def _cc_sucesso(email_data: dict | None, dados_processo: dict | None) -> list[str]:
        """CC do e-mail de sucesso: trabalhista sempre copia a Monica."""
        dados = dados_processo or {}
        email = email_data or {}
        origem = ' '.join(str(v or '') for v in (
            dados.get('natureza'),
            email.get('assunto_detectado'),
            email.get('subject'),
        )).lower()
        if 'trabalhista' not in origem:
            return []
        from equipe import EQUIPE
        monica = EQUIPE.get('Mônica Furtado Pinheiro Chagas')
        return [monica] if monica else []

    def _montar_notificacao_erro(self, email_data: dict | None, dados_processo: dict | None) -> dict:
        email_data = email_data or {}
        dados_processo = dados_processo or {}

        cnj = dados_processo.get('cnj', 'N/A')
        motivo = (
            dados_processo.get('motivo_falha_legalone')
            or dados_processo.get('erro')
            or dados_processo.get('motivo')
            or 'N/A'
        )
        assunto_original = email_data.get('subject', 'N/A')
        remetente_original = email_data.get('sender', 'N/A')
        link = email_data.get('forms_link', 'N/A')
        timestamp = datetime.now().strftime('%d/%m/%Y %H:%M:%S')
        contexto = dados_processo.get('contexto', 'processamento')
        detalhe_extra = dados_processo.get('traceback') or dados_processo.get('detalhes') or ''
        destinatarios = self._destinatarios_erro()

        corpo_texto = (
            "Falha no cadastro automático - LegalOne\n\n"
            f"Data/Hora: {timestamp}\n"
            f"Contexto: {contexto}\n"
            f"CNJ: {cnj}\n"
            f"Motivo: {motivo}\n"
            f"Email origem: {assunto_original}\n"
            f"Remetente origem: {remetente_original}\n"
            f"Link Forms: {link}\n"
        )
        if detalhe_extra:
            corpo_texto += f"\nDetalhes:\n{detalhe_extra}\n"

        corpo_html = f"""
<html><body>
<h2 style="color:#cc0000;">Falha no cadastro automático - LegalOne</h2>
<table border="1" cellpadding="6" cellspacing="0" style="border-collapse:collapse;font-family:Arial,sans-serif;font-size:14px;">
  <tr><th align="left">Data/Hora</th><td>{timestamp}</td></tr>
  <tr><th align="left">Contexto</th><td>{contexto}</td></tr>
  <tr><th align="left">CNJ</th><td>{cnj}</td></tr>
  <tr><th align="left">Motivo</th><td>{motivo}</td></tr>
  <tr><th align="left">Email origem</th><td>{assunto_original}</td></tr>
  <tr><th align="left">Remetente origem</th><td>{remetente_original}</td></tr>
  <tr><th align="left">Link Forms</th><td><a href="{link}">{link}</a></td></tr>
</table>
"""
        if detalhe_extra:
            corpo_html += (
                "<p><strong>Detalhes:</strong></p>"
                f"<pre style=\"white-space:pre-wrap;font-family:Consolas,monospace;font-size:12px;\">{detalhe_extra}</pre>"
            )
        corpo_html += """
<p style="font-size:12px;color:#666;">Este email foi gerado automaticamente pela automação LegalOne.</p>
</body></html>
"""

        return {
            'cnj': cnj,
            'subject': f"[ERRO CADASTRO] CNJ {cnj} - falha na automação LegalOne",
            'text': corpo_texto,
            'html': corpo_html,
            'to': destinatarios,
        }

    def processar_email(self, email_data):
        """Processa email recebido"""
        try:
            self.stats['emails_recebidos'] += 1

            if email_data.get('dados_contrato'):
                from contrato_pendente import responder
                d = email_data['dados_contrato']
                ok = responder(str(d['cnj']).strip(), str(d['contrato']))
                logger.info(f"[CONTRATO] Financeiro respondeu {d['cnj']} -> {d['contrato']} "
                            f"({'registrado; a troca sai no proximo ciclo' if ok else 'ignorada: sem pendencia ou ja corrigido'}).")
                return

            if email_data.get('dados_validacao'):
                self.legalone.concluir_tarefa_validacao(email_data['dados_validacao'])
                return

            if email_data.get('dados_correcao'):
                logger.info("\n[CORRECAO] Email de correcao (Teams 'Nao validei') — criando tarefa...")
                self.legalone.criar_tarefa_correcao(email_data['dados_correcao'])
                return

            logger.info("\n" + "="*80)
            logger.info("[EMAIL] NOVO EMAIL!")
            logger.info("="*80)
            logger.info(f"Assunto: {email_data['subject']}")
            logger.info(f"De: {email_data['sender']}")
            logger.info("="*80)
            if not email_data.get('dados_diretos'):
                # O Forms foi extinto (03/12/2026): so' o Copilot traz dados.
                logger.warning("[IGNORADO] E-mail sem dados do Copilot — nada a cadastrar")
                return

            # Detecta qual Forms chegou (trabalhista, cível, etc.) pelo assunto
            cfg_forms = detectar_tipo_forms_pelo_assunto(email_data.get('subject'))
            modulo_mapeamento = cfg_forms['modulo_mapeamento']
            natureza_default = cfg_forms['natureza_default']
            logger.info(f"[FORMS] Natureza detectada pelo assunto: {natureza_default} ({modulo_mapeamento})")

            logger.info("\n[COPILOT] Usando dados extraídos pelo Copilot Studio...")
            dados_processo = email_data['dados_diretos']
            # Garante estrutura mínima esperada pelo restante do pipeline
            if 'outros_dados' not in dados_processo:
                dados_processo['outros_dados'] = {}
            # Campos extras do Copilot (além dos 10 base) vão pra outros_dados
            # pra que forms_mapping.py e LegalOneCadastro consigam processar
            _campos_base = {
                'cnj', 'cliente', 'contrario', 'natureza', 'tribunal',
                'comarca', 'instancia', 'posicao', 'fase', 'tipo_cadastro',
                'outros_dados',
            }
            for chave, valor in list(dados_processo.items()):
                if chave not in _campos_base and valor:
                    dados_processo['outros_dados'][chave] = valor

            # ----- START missing field mapping -----
            # Ensure required fields are present at top level for LegalOneCadastro
            if not dados_processo.get('cliente'):
                dados_processo['cliente'] = self._obter_outro_dado(
                    dados_processo,
                    'Cliente principal',
                    'Cliente',
                )
            if not dados_processo.get('contrario'):
                dados_processo['contrario'] = self._obter_outro_dado(
                    dados_processo,
                    'Contrário principal',
                    'Contrario principal',
                    'Parte contrária',
                    'Parte contraria',
                    'Contrário',
                    'Contrario',
                )
            if not dados_processo.get('posicao'):
                dados_processo['posicao'] = self._obter_outro_dado(
                    dados_processo,
                    'Posição',
                    'Posicao',
                    'Posição nos autos',
                    'Posicao nos autos',
                    permitir_parcial=False,
                )
            if not dados_processo.get('negociacao_contrato'):
                dados_processo['negociacao_contrato'] = self._obter_outro_dado(
                    dados_processo,
                    'Negociação de contrato de honorários',
                    'Negociacao de contrato de honorarios',
                    'Negociação honorários',
                    'Negociacao honorarios',
                    'contrato_honorarios',  # chave do Copilot/fila (vem dentro de outros_dados)
                )
            if not dados_processo.get('data_baixa'):
                dados_processo['data_baixa'] = self._obter_outro_dado(
                    dados_processo,
                    'Data da baixa',
                    'Data de baixa',
                    'Baixa',
                )
            if not dados_processo.get('centro_custo'):
                dados_processo['centro_custo'] = self._obter_outro_dado(
                    dados_processo,
                    'Centro de custo',
                )
            if not dados_processo.get('datacloud_configurado'):
                dados_processo['datacloud_configurado'] = self._obter_outro_dado(
                    dados_processo,
                    'Datacloud configurado',
                )
            if not dados_processo.get('natureza'):
                dados_processo['natureza'] = self._obter_outro_dado(
                    dados_processo,
                    'Natureza do processo',
                    'Natureza',
                    'Natureza da ação',
                    'Natureza da acao',
                    'Natureza juridica',
                    'Natureza jurídica',
                    'Tipo da ação',
                    'Tipo da acao',
                )
            # Se o Forms não trouxe natureza, usa a natureza default da config
            # pelo assunto do e-mail (trabalhista/cível/etc.)
            if not dados_processo.get('natureza') and natureza_default:
                dados_processo['natureza'] = natureza_default
            if not dados_processo.get('status_processo'):
                dados_processo['status_processo'] = self._obter_outro_dado(
                    dados_processo,
                    'Status do processo',
                    'Status',
                    'Situação do processo',
                    'Situação',
                    'Situacao do processo',
                    'Situacao',
                )
            # Documento do cliente/empresa (ajuda o fluxo de "Adicionar contato" no popup)
            documento_cliente = (
                self._obter_outro_dado(
                    dados_processo,
                    'CPF do cliente',
                    'CPF do Cliente',
                    'CNPJ do cliente',
                    'CNPJ Cliente',
                    'CNPJ da empresa',
                    'CNPJ da Empresa',
                    'CPF/CNPJ do cliente',
                    'CPF/CNPJ Cliente',
                )
            )
            documento_contrario = (
                self._obter_outro_dado(
                    dados_processo,
                    'CPF do contrário',
                    'CPF do contrario',
                    'CPF do Contrário',
                    'CNPJ do contrário',
                    'CNPJ do contrario',
                    'CNPJ Contrário',
                    'CNPJ Contrario',
                    'CPF/CNPJ do contrário',
                    'CPF/CNPJ do contrario',
                )
            )

            if 'documento_cliente' not in dados_processo:
                dados_processo['documento_cliente'] = documento_cliente
            if 'documento_contrario' not in dados_processo:
                dados_processo['documento_contrario'] = documento_contrario

            if 'cpf_cliente' not in dados_processo and documento_cliente:
                digitos = ''.join(ch for ch in str(documento_cliente) if ch.isdigit())
                if len(digitos) == 11:
                    dados_processo['cpf_cliente'] = documento_cliente
            if 'cnpj_cliente' not in dados_processo:
                digitos = ''.join(ch for ch in str(documento_cliente or '') if ch.isdigit())
                dados_processo['cnpj_cliente'] = documento_cliente if len(digitos) == 14 else None

            if 'cpf_contrario' not in dados_processo and documento_contrario:
                digitos = ''.join(ch for ch in str(documento_contrario) if ch.isdigit())
                if len(digitos) == 11:
                    dados_processo['cpf_contrario'] = documento_contrario
            if 'cnpj_contrario' not in dados_processo:
                digitos = ''.join(ch for ch in str(documento_contrario or '') if ch.isdigit())
                dados_processo['cnpj_contrario'] = documento_contrario if len(digitos) == 14 else None
            # ----- END missing field mapping -----

            # Nomes de partes vem do Forms em CAIXA ALTA — LegalOne salva o
            # texto literal. Padroniza pra norma do portugues (maiuscula so
            # na inicial) antes de qualquer campo/contato ser preenchido.
            for _campo_nome in ('cliente', 'contrario', 'autor', 'reu'):
                if dados_processo.get(_campo_nome):
                    dados_processo[_campo_nome] = _titulo_pt(dados_processo[_campo_nome])

            # Forms civel de Pessoa Fisica/Juridica nao tem CNJ: e' a etapa de
            # editar contatos, nao cadastro de processo.
            # O Copilot escreve "Pessoa Física"; o resto do fluxo de contato compara sem acento.
            from legalone_field_resolver import _normalize
            tipo_entidade = _normalize(dados_processo.get('tipo_entidade')).upper()
            if tipo_entidade in ('PESSOA FISICA', 'PESSOA JURIDICA'):
                dados_processo['tipo_entidade'] = tipo_entidade
                self._processar_contato(email_data, dados_processo)
                return

            if not cnj_valido(dados_processo.get('cnj')):
                logger.error(
                    f"[ERRO] CNJ inválido ou ausente: "
                    f"{dados_processo.get('cnj')!r} (esperado 20 dígitos)"
                )
                if email_data.get('forms_link'):
                    logger.error(f"   Verifique: {email_data['forms_link']}")
                self.stats['erros'] += 1
                email_data.update(_erro='CNJ ausente ou invalido', _definitivo=True)
                self.salvar_log_erro(
                    email_data,
                    {
                        **(dados_processo or {}),
                        'erro': (dados_processo or {}).get('erro_extracao')
                                or 'CNJ ausente ou inválido na extração',
                        'contexto': 'extracao_copilot',
                    },
                )
                return

            # Mostra resumo simples
            logger.info(f"✅ Processo extraído: CNJ {dados_processo.get('cnj', 'N/A')}")

            # CNPJ de teste/inválido não pode entrar silenciosamente no cadastro
            self._validar_cnpjs(dados_processo)

            # --- INTELIGÊNCIA DE CLASSIFICAÇÃO (Claude Brain) ---
            tipo_tarefa = "GENERICO"
            classificacao_ia = None

            if self.brain:
                try:
                    logger.info("\n🧠 Claude Brain analisando processo...")
                    classificacao_ia = self.brain.classificar_processo(dados_processo)
                    tipo_tarefa = classificacao_ia.get('tipo_tarefa', 'GENERICO')
                    prioridade = classificacao_ia.get('prioridade', 'MEDIA')
                    confianca = classificacao_ia.get('confianca', 0)

                    logger.info(f"[BRAIN] Tipo: {tipo_tarefa} | Prioridade: {prioridade} | Confiança: {confianca:.0%}")
                    logger.info(f"[BRAIN] {classificacao_ia.get('classificacao', '')}")

                    faltando = classificacao_ia.get('campos_obrigatorios_faltando', [])
                    if faltando:
                        logger.warning(f"[BRAIN] Campos faltando: {', '.join(faltando)}")

                    for rec in classificacao_ia.get('recomendacoes', []):
                        logger.info(f"[BRAIN] 💡 {rec}")

                except Exception as e:
                    logger.warning(f"[BRAIN] Erro na classificação IA: {e} — usando fallback regras")

            # O tipo escolhido no Forms manda mais que o palpite da IA: e' resposta
            # do usuario, nao inferencia. A comparacao por string crua aqui casava
            # 'DECISÃO' contra o valor real 'DECISÕES' e nunca batia — decisao caia
            # em GENERICO e ia parar no fluxo de cadastro inicial.
            # Escolhe o detector correto conforme o mapeador usado na extração.
            if modulo_mapeamento == 'forms_mapping_civel' and CIVEL_DISPONIVEL:
                detectar_tipo_cadastro = forms_mapping_civel.detectar_tipo_cadastro
                tipo_tarefa_por_cadastro = forms_mapping_civel.TIPO_TAREFA_POR_CADASTRO
            else:
                detectar_tipo_cadastro = detectar_tipo_trabalhista
                tipo_tarefa_por_cadastro = TIPO_TAREFA_TRABALHISTA

            canonico = detectar_tipo_cadastro(dados_processo.get('tipo_cadastro'))
            if canonico:
                tipo_tarefa = tipo_tarefa_por_cadastro[canonico]
                dados_processo['tipo_cadastro_canonico'] = canonico
                logger.info(f"\n[REGRAS] Identificado pelo Forms: {canonico} → {tipo_tarefa}")
            elif tipo_tarefa == "GENERICO":
                fase = str(dados_processo.get('fase', '')).upper()
                if 'RECURSAL' in fase:
                    tipo_tarefa = "RECURSO"
                elif 'DECISÓRIA' in fase or 'DECISORIA' in fase:
                    tipo_tarefa = "DECISAO"
                elif 'ARQUIVADO' in fase:
                    tipo_tarefa = "ARQUIVAMENTO"
                logger.info(
                    f"\n[REGRAS] Sem tipo_cadastro reconhecido "
                    f"(bruto: {dados_processo.get('tipo_cadastro')!r}, fase: {fase}) → {tipo_tarefa}"
                )

            # Adiciona classificação aos dados para uso no LegalOne
            dados_processo['tipo_tarefa_identificada'] = tipo_tarefa
            if classificacao_ia:
                dados_processo['classificacao_ia'] = classificacao_ia
            # -------------------------------------

            if tipo_tarefa not in ("GENERICO", "CADASTRO_INICIAL"):
                self._descartar_contrato_fora_do_cadastro(dados_processo)

            # Contrato de honorario no cadastro inicial: se o advogado nao soube, cadastra com o
            # contrato coringa (Pro bono) e fica PENDENTE ate o Financeiro informar o certo
            # (contrato_pendente.py; regra do usuario, 09/12/2026, substitui a de 28/10).
            if self._falta_contrato_honorarios(dados_processo, tipo_tarefa):
                from contrato_pendente import PROVISORIO
                dados_processo['contrato_honorarios'] = PROVISORIO
                dados_processo['negociacao_contrato'] = PROVISORIO
                dados_processo['_contrato_provisorio'] = True
                logger.warning(f"[CONTRATO] Sem contrato no pedido: cadastrando com o provisorio {PROVISORIO} (pendente).")

            # Modo manual: pede confirmação
            if not self.config['modo_automatico']:
                logger.info("\n[AVISO]  MODO MANUAL")
                resposta = input("Cadastrar no LegalOne? (s/n): ").strip().lower()
                if resposta != 's':
                    logger.info("[ERRO] Cancelado pelo usuário")
                    return

            # Cadastra via cadeia de canais (docs/DECISAO_ARQUITETURA_HIBRIDA.md)
            logger.info("\n[INICIO] Cadastrando no LegalOne...")
            from legalone_canais import EstadoCanal, ResultadoCanal, conferir_pos_escrita_api, erro_decisao_nao_gravada, executar_operacao

            modo_cadastro = (escolher_cadastro()
                             if tipo_tarefa in ("GENERICO", "CADASTRO_INICIAL") else "browser")
            cad_api = self._get_cad_api() if modo_cadastro in ("http", "api") else None
            api_client = cad_api.client if (cad_api and getattr(cad_api.client, "configured", False)) else None
            if api_client is None:
                try:
                    _c = self._get_cad_api().client
                    if getattr(_c, "configured", False):
                        api_client = _c
                except Exception:
                    api_client = None

            def _canal_http(d):
                if not self.legalone.garantir_sessao_ativa():
                    return ResultadoCanal(estado=EstadoCanal.FALHOU_ANTES, canal="http",
                                          erro="Sessao headless indisponivel")
                from legalone_http_cadastro import cadastrar_processo_http
                rh = cadastrar_processo_http(self.legalone.page, d, self._get_cad_api())
                est = EstadoCanal(rh.get("estado") or (
                    "OK" if rh["sucesso"] else ("BLOQUEADO" if rh.get("bloqueado") else "FALHOU_ANTES")
                ))
                avisos = [rh["aviso"]] if rh.get("aviso") else []
                return ResultadoCanal(
                    estado=est, canal="http", id=rh.get("id"), pasta=rh.get("pasta"),
                    erro=rh.get("erro"), avisos=avisos, payload=rh.get("payload"),
                    conferido_api=(est == EstadoCanal.OK),
                )

            def _canal_api(d):
                ra = self._get_cad_api().cadastrar_processo(d)
                if ra["sucesso"]:
                    return ResultadoCanal(estado=EstadoCanal.OK, canal="api", id=ra.get("id"), conferido_api=True)
                return ResultadoCanal(estado=EstadoCanal.FALHOU_ANTES, canal="api", erro=ra.get("erro"))

            def _canal_api_decisao(d):
                if not api_client:
                    return ResultadoCanal(estado=EstadoCanal.NAO_SE_APLICA, canal="api",
                                          erro="API nao configurada")
                from legalone_api_payload import cobertura_api_decisao
                from legalone_http_cadastro import buscar_processo
                cad_dec = self._get_cad_api()
                cobre, motivos, _ = cobertura_api_decisao(d, cad_dec.resolver)
                if not cobre:
                    return ResultadoCanal(estado=EstadoCanal.NAO_SE_APLICA, canal="api",
                                          erro="; ".join(motivos))
                try:
                    proc = buscar_processo(api_client, d.get("cnj"))
                except Exception as e_b:
                    return ResultadoCanal(estado=EstadoCanal.FALHOU_ANTES, canal="api", erro=str(e_b))
                if not proc.get("id"):
                    return ResultadoCanal(estado=EstadoCanal.FALHOU_ANTES, canal="api",
                                          erro="Processo nao encontrado na API para registrar decisao")
                ra = cad_dec.atualizar_decisao(proc["id"], d)
                if ra["sucesso"]:
                    conf = conferir_pos_escrita_api(api_client, "DECISAO", d)
                    return ResultadoCanal(
                        estado=EstadoCanal.OK, canal="api", id=proc["id"],
                        pasta=proc.get("folder"), avisos=conf.get("avisos") or [],
                        conferido_api=bool(conf.get("conferido")),
                    )
                est = EstadoCanal(ra.get("estado") or "FALHOU_ANTES")
                return ResultadoCanal(estado=est, canal="api", erro=ra.get("erro"))

            def _canal_http_decisao(d):
                if not api_client:
                    return ResultadoCanal(estado=EstadoCanal.NAO_SE_APLICA, canal="http",
                                          erro="API nao configurada")
                if not self.legalone.garantir_sessao_ativa():
                    return ResultadoCanal(estado=EstadoCanal.FALHOU_ANTES, canal="http",
                                          erro="Sessao headless indisponivel")
                from legalone_http_cadastro import registrar_decisao_http
                rh = registrar_decisao_http(self.legalone.page, d, self._get_cad_api())
                est = EstadoCanal(rh.get("estado") or ("OK" if rh["sucesso"] else "FALHOU_ANTES"))
                return ResultadoCanal(
                    estado=est, canal="http", id=rh.get("id"), pasta=rh.get("pasta"),
                    erro=rh.get("erro"), conferido_api=(est == EstadoCanal.OK),
                )

            def _canal_http_arquivamento(d):
                if not api_client:
                    return ResultadoCanal(estado=EstadoCanal.NAO_SE_APLICA, canal="http",
                                          erro="API nao configurada")
                if not self.legalone.garantir_sessao_ativa():
                    return ResultadoCanal(estado=EstadoCanal.FALHOU_ANTES, canal="http",
                                          erro="Sessao headless indisponivel")
                from legalone_http_cadastro import arquivar_processo_http
                rh = arquivar_processo_http(self.legalone.page, d, self._get_cad_api())
                est = EstadoCanal(rh.get("estado") or ("OK" if rh["sucesso"] else "FALHOU_ANTES"))
                return ResultadoCanal(
                    estado=est, canal="http", id=rh.get("id"), pasta=rh.get("pasta"),
                    erro=rh.get("erro"), conferido_api=(est == EstadoCanal.OK),
                )

            def _canal_http_recurso(d):
                if not api_client:
                    return ResultadoCanal(estado=EstadoCanal.NAO_SE_APLICA, canal="http",
                                          erro="API nao configurada")
                if not self.legalone.garantir_sessao_ativa():
                    return ResultadoCanal(estado=EstadoCanal.FALHOU_ANTES, canal="http",
                                          erro="Sessao headless indisponivel")
                from legalone_http_cadastro import cadastrar_recurso_http
                rh = cadastrar_recurso_http(self.legalone.page, d, self._get_cad_api())
                est = EstadoCanal(rh.get("estado") or ("OK" if rh["sucesso"] else "FALHOU_ANTES"))
                avisos = [rh["aviso"]] if rh.get("aviso") else []
                return ResultadoCanal(
                    estado=est, canal="http", id=rh.get("id"), pasta=rh.get("pasta"),
                    erro=rh.get("erro"), avisos=avisos, conferido_api=(est == EstadoCanal.OK),
                )

            def _canal_navegador(d):
                ok_nav = bool(self.legalone.cadastrar_processo(d))
                if ok_nav and tipo_tarefa == "DECISAO" and api_client is not None:
                    # O navegador diz "salvou" mesmo quando o Legal One recusou (ex.: resultado
                    # antes da distribuicao). Confere pela API se a decisao realmente ficou.
                    erro_dec = erro_decisao_nao_gravada(api_client, d)
                    if erro_dec:
                        return ResultadoCanal(estado=EstadoCanal.FALHOU_ANTES, canal="navegador", erro=erro_dec)
                if ok_nav:
                    return ResultadoCanal(estado=EstadoCanal.OK, canal="navegador")
                return ResultadoCanal(estado=EstadoCanal.FALHOU_ANTES, canal="navegador",
                                      erro=getattr(self.legalone, "last_error_reason", None))

            cadeia = []
            if modo_cadastro == "http":
                cadeia.append(("http", _canal_http))
            elif modo_cadastro == "api":
                cadeia.append(("api", _canal_api))
            elif tipo_tarefa == "DECISAO" and api_client is not None:
                cadeia.append(("api", _canal_api_decisao))
                cadeia.append(("http", _canal_http_decisao))
            elif tipo_tarefa == "ARQUIVAMENTO" and api_client is not None:
                cadeia.append(("http", _canal_http_arquivamento))
            elif tipo_tarefa in ("RECURSO", "RECURSO_CIVEL") and api_client is not None:
                cadeia.append(("http", _canal_http_recurso))
            cadeia.append(("navegador", _canal_navegador))

            res_canal = executar_operacao(tipo_tarefa, dados_processo, canais=cadeia, client=api_client)
            sucesso = res_canal.estado == EstadoCanal.OK

            if res_canal.estado in (EstadoCanal.BLOQUEADO, EstadoCanal.INCERTO):
                self.stats['erros'] += 1
                logger.error(f"\n[ERRO] [{res_canal.estado.value}] {res_canal.erro}")
                email_data['_erro'] = str(res_canal.erro or res_canal.estado.value)[:300]
                if res_canal.estado == EstadoCanal.BLOQUEADO:
                    email_data['_definitivo'] = True
                self.salvar_log_erro(email_data, {
                    **dados_processo, 'motivo_falha_legalone': res_canal.erro})
                return

            if sucesso:
                if res_canal.canal in ("http", "api"):
                    logger.info("[%s] Cadastro OK id=%s%s", res_canal.canal.upper(), res_canal.id,
                                " (reconciliado)" if res_canal.reconciliado else "")
                    dados_processo["legalone_api_id"] = res_canal.id
                    dados_processo["numero_pasta"] = res_canal.pasta or dados_processo.get("numero_pasta")
                    self.legalone._ja_cadastrado_nada_a_fazer = False
                    self._completar_partes(res_canal.id, dados_processo, api_client)
                elif api_client and not getattr(self.legalone, '_ja_cadastrado_nada_a_fazer', False):
                    conf = conferir_pos_escrita_api(api_client, tipo_tarefa, dados_processo)
                    if conf.get("id") and not dados_processo.get("legalone_api_id"):
                        dados_processo["legalone_api_id"] = conf["id"]
                    if conf.get("pasta") and not dados_processo.get("numero_pasta"):
                        dados_processo["numero_pasta"] = conf["pasta"]
                    for av in conf.get("avisos") or []:
                        logger.warning("[CONFERENCIA-API] %s", av)
                        dados_processo.setdefault('_qa_warnings', []).append(av)
                for av in res_canal.avisos:
                    dados_processo.setdefault('_qa_warnings', []).append(av)
                # Ciclo ok sem cadastro novo: o processo ja existia e nada foi mexido.
                # Nao conta como cadastrado nem diz que cadastrou — log honesto.
                pasta_existente = (
                    getattr(self.legalone, '_pasta_existente', None)
                    if getattr(self.legalone, '_ja_cadastrado_nada_a_fazer', False) else None
                )
                if pasta_existente:
                    self.stats['processos_ja_cadastrados'] = (
                        self.stats.get('processos_ja_cadastrados', 0) + 1)
                    logger.info(f"\n[OK] JA CADASTRADO — nada a fazer (pasta: {pasta_existente})")
                else:
                    self.stats['processos_cadastrados'] += 1
                    tipo_ok = (
                        dados_processo.get('tipo_tarefa_identificada') or ''
                    ).upper()
                    if tipo_ok == 'DECISAO':
                        logger.info(
                            f"\n[OK] DECISAO REGISTRADA!"
                            f" (pasta: {dados_processo.get('numero_pasta') or 'N/A'})"
                        )
                    elif 'ARQUIV' in tipo_ok:
                        logger.info("\n[OK] ARQUIVAMENTO CONCLUIDO!")
                    elif tipo_ok in ('RECURSO', 'RECURSO_CIVEL'):
                        logger.info("\n[OK] RECURSO REGISTRADO!")
                    else:
                        logger.info("\n[OK] PROCESSO CADASTRADO!")
                self.salvar_log_sucesso(email_data, dados_processo)
                email_data['_ok'] = {'id': dados_processo.get('legalone_api_id') or pasta_existente}
                try:
                    self._enviar_email_sucesso(email_data, dados_processo)
                except Exception as _e_ok:
                    logger.warning(f"[EMAIL-OK] Falha ao enviar email de sucesso: {_e_ok}")
                # 'Ja cadastrado, nada a fazer' nao e' cadastro novo — nao gera
                # tarefa de revisao nem notificacao pra ninguem.
                if not getattr(self.legalone, '_ja_cadastrado_nada_a_fazer', False):
                    try:
                        self.legalone.criar_tarefas_pos_cadastro(dados_processo)
                    except Exception as _e_tarefa:
                        logger.warning(f"[TAREFA] Falha ao criar tarefas de revisao/aviso: {_e_tarefa}")
                    if dados_processo.get('_contrato_provisorio'):
                        try:
                            from contrato_pendente import registrar
                            registrar(dados_processo)
                            self._pedir_contrato_ao_financeiro(dados_processo)
                        except Exception as _e_pend:
                            logger.warning(f"[CONTRATO] Falha ao registrar a pendencia: {_e_pend}")
                    try:
                        self._avisar_canal_cadastro(dados_processo)
                    except Exception as _e_aviso:
                        logger.warning(f"[AVISO-CANAL] Falha ao avisar o canal: {_e_aviso}")
                    try:
                        self._notificar_teams_sucesso(dados_processo)
                    except Exception as _e_teams:
                        logger.warning(f"[TEAMS] Falha ao notificar Teams: {_e_teams}")
            else:
                self.stats['erros'] += 1
                logger.error("\n[ERRO] FALHA NO CADASTRO!")
                dados_erro = dict(dados_processo)
                motivo_legalone = getattr(self.legalone, 'last_error_reason', None)
                if motivo_legalone:
                    logger.error(f"[LEGALONE] Motivo provável da falha: {motivo_legalone}")
                    dados_erro['motivo_falha_legalone'] = motivo_legalone
                email_data['_erro'] = str(motivo_legalone or 'cadastro falhou; ver log do robo')[:300]
                self.salvar_log_erro(email_data, dados_erro)

        except Exception as e:
            self.stats['erros'] += 1
            logger.error(f"\n[ERRO] ERRO: {e}")
            logger.exception(e)
            email_data['_erro'] = str(e)[:300]
            self.salvar_log_erro(
                email_data,
                {
                    'erro': str(e),
                    'contexto': 'processar_email',
                    'traceback': traceback.format_exc(),
                },
            )

    def _completar_partes(self, lawsuit_id, dados_processo, api_client=None) -> None:
        """Qualificacao das partes que veio com o cadastro do processo completa os
        contatos de cliente e contrario. Falha aqui nunca desfaz o cadastro: vira linha no e-mail."""
        from legalone_api_contato import completar_partes, extrair_endereco_brain
        from legalone_http_contato import completar_contato_http

        def tela(tipo, cid, d):
            if not self.legalone.garantir_sessao_ativa():
                return {"avisos": ["Sessao headless indisponivel: profissao/grupos nao gravados"]}
            return completar_contato_http(self.legalone.page, tipo, cid, d)

        try:
            linhas = completar_partes(api_client or self._get_cad_api().client, lawsuit_id, dados_processo,
                                      extrair_endereco_brain(self.brain) if getattr(self, 'brain', None) else None,
                                      tela)
        except Exception as e:
            logger.exception("[CONTATO] Falha ao completar as partes do processo %s", lawsuit_id)
            linhas = [f"Contatos das partes nao completados: {type(e).__name__}: {e}"]
        for linha in linhas:
            logger.info("[CONTATO] %s", linha)
            dados_processo.setdefault('_qa_warnings', []).append(linha)

    def _processar_contato(self, email_data, dados):
        """Etapa 'editar contatos' (Forms PF/PJ): API oficial + form interno para campos so-tela."""
        from legalone_api_contato import atualizar_contato, extrair_endereco_brain
        from legalone_http_contato import CAMPOS_HTTP_CONTATO, completar_contato_http

        if not dados.get('nome'):
            dados['nome'] = self._obter_outro_dado(
                dados, 'Razão social', 'Razao social', 'Nome empresarial', 'Nome da empresa', 'Nome')
        if dados.get('nome'):
            dados['nome'] = _titulo_pt(dados['nome'])
        extrator = extrair_endereco_brain(self.brain) if self.brain else None
        tem_so_tela = any(str(dados.get(c) or '').strip() for c in CAMPOS_HTTP_CONTATO)
        r = atualizar_contato(
            self._get_cad_api().client, dados, extrator,
            ignorar_aviso_campos_http=tem_so_tela,
        )
        if not r['sucesso']:
            self.stats['erros'] += 1
            logger.error(f"\n[ERRO] [CONTATO] {r['erro']}")
            email_data['_erro'] = str(r['erro'])[:300]
            self.salvar_log_erro(email_data, {**dados, 'motivo_falha_legalone': r['erro']})
            return
        if tem_so_tela and r.get('id'):
            if self.legalone and self.legalone.garantir_sessao_ativa():
                rh = completar_contato_http(
                    self.legalone.page, dados.get('tipo_entidade', ''), r['id'], dados
                )
                r['gravados'].extend(rh.get('gravados') or [])
                r['avisos'].extend(rh.get('avisos') or [])
            else:
                pendentes = [c for c in CAMPOS_HTTP_CONTATO if str(dados.get(c) or '').strip()]
                r['avisos'].append(
                    f"Sessao headless indisponivel para preencher campos so-tela ({', '.join(pendentes)})"
                )
        logger.info(f"\n[OK] CONTATO {'CRIADO' if r['criado'] else 'ATUALIZADO'} (id {r['id']})")
        nome = dados.get('nome') or dados.get('cpf') or dados.get('cnpj')
        linhas = [f"Contato: {nome} (id {r['id']})",
                  "", "Gravado:", *(f"- {g}" for g in r['gravados'] or ['nada novo']),
                  "", "Avisos (nada foi apagado ou sobrescrito):", *(f"- {a}" for a in r['avisos'] or ['nenhum'])]
        texto = "\n".join(linhas)
        destinatarios = list(self._destinatarios_erro())
        respondente = self._email_do_respondente(email_data)
        if respondente and respondente.lower() not in {d.lower() for d in destinatarios}:
            destinatarios.append(respondente)
        self._enviar_notificacao({
            'cnj': 'N/A',
            'subject': f"[OK CONTATO] {nome} — {'criado' if r['criado'] else 'atualizado'}"
                       + (f" ({len(r['avisos'])} aviso(s))" if r['avisos'] else ""),
            'text': texto, 'html': "<pre>" + _html_escape(texto) + "</pre>",
            'to': destinatarios, 'cc': [],
        })

    def salvar_log_sucesso(self, email_data, dados_processo):
        """Salva log de sucesso"""
        try:
            with open('processos_cadastrados.log', 'a', encoding='utf-8') as f:
                f.write("\n" + "="*80 + "\n")
                f.write(f"Data: {datetime.now().isoformat()}\n")
                f.write(f"Email: {email_data['subject']}\n")
                f.write(f"CNJ: {dados_processo.get('cnj', 'N/A')}\n")
                f.write(f"Autor: {dados_processo.get('autor', 'N/A')}\n")
                f.write(f"Réu: {dados_processo.get('reu', 'N/A')}\n")
                f.write("Status: SUCESSO\n")
                f.write("="*80 + "\n")
        except Exception as e:
            logger.error(f"Erro ao salvar log: {e}")

    def salvar_log_erro(self, email_data, dados_processo):
        """Salva log de erro e envia email de notificação"""
        email_data = email_data or {}
        dados_processo = dados_processo or {}
        try:
            with open('processos_erro.log', 'a', encoding='utf-8') as f:
                f.write("\n" + "="*80 + "\n")
                f.write(f"Data: {datetime.now().isoformat()}\n")
                f.write(f"Email: {email_data.get('subject', 'N/A')}\n")
                f.write(f"Fonte: {'Copilot' if email_data.get('dados_diretos') else 'Forms'}\n")
                f.write(f"Link: {email_data.get('forms_link', 'N/A')}\n")
                f.write(f"Dados: {dados_processo}\n")
                f.write("Status: ERRO\n")
                f.write("="*80 + "\n")
        except Exception as e:
            logger.error(f"Erro ao salvar log: {e}")

        self._enviar_email_erro(email_data, dados_processo)

    # ------------------------------------------------------------------
    # Notificação de erros por email (Microsoft Graph API)
    # ------------------------------------------------------------------
    _graph_token: str | None = None
    _graph_token_expires: datetime = datetime.min.replace(tzinfo=timezone.utc)

    def _graph_obter_token(self) -> str | None:
        """Obtém token client_credentials para envio de email via Graph."""
        tenant = os.getenv('AZURE_TENANT_ID')
        client_id = os.getenv('AZURE_CLIENT_ID')
        client_secret = os.getenv('AZURE_CLIENT_SECRET')
        if not all([tenant, client_id, client_secret]):
            return None
        agora = datetime.now(timezone.utc)
        if self._graph_token and agora < self._graph_token_expires:
            return self._graph_token
        try:
            url = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
            resp = requests.post(url, data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
                "scope": "https://graph.microsoft.com/.default",
            }, timeout=30)
            resp.raise_for_status()
            body = resp.json()
            AutomacaoLegalOne._graph_token = body["access_token"]
            AutomacaoLegalOne._graph_token_expires = agora + timedelta(
                seconds=body.get("expires_in", 3500) - 60
            )
            return AutomacaoLegalOne._graph_token
        except Exception as e:
            logger.error(f"[EMAIL-ERRO] Falha ao obter token Graph: {e}")
            return None

    def _enviar_email_erro_graph(self, notificacao: dict) -> tuple[bool, str]:
        token = self._graph_obter_token()
        remetente = os.getenv('GRAPH_USER_EMAIL')
        if not token or not remetente:
            return False, "Credenciais Graph ausentes"

        payload = {
            "message": {
                "subject": notificacao['subject'],
                "body": {"contentType": "HTML", "content": notificacao['html']},
                "toRecipients": [
                    {"emailAddress": {"address": destino}}
                    for destino in notificacao['to']
                ],
            },
            "saveToSentItems": False,
        }
        if notificacao.get('cc'):
            payload["message"]["ccRecipients"] = [
                {"emailAddress": {"address": copia}}
                for copia in notificacao['cc']
            ]

        try:
            url = f"https://graph.microsoft.com/v1.0/users/{remetente}/sendMail"
            logger.debug(f"[GRAPH] POST {url} | destinatarios: {notificacao['to']} | assunto: {notificacao['subject']}")
            resp = requests.post(
                url,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=payload,
                timeout=30,
            )
            logger.debug(f"[GRAPH] Response: status={resp.status_code} headers={dict(resp.headers)} body={resp.text[:500]}")
            if resp.status_code == 202:
                return True, f"Enviado via Graph (de={remetente})"
            return False, f"Graph retornou {resp.status_code}: {resp.text[:300]}"
        except Exception as e:
            return False, f"Falha no Graph: {e}"

    def _pedir_contrato_ao_financeiro(self, dados_processo: dict, recusado: str = '') -> None:
        """Contrato ausente: POST no fluxo 'Pedir contrato ao Financeiro' (Teams). So age com
        FLUXO_PEDIR_CONTRATO_URL; falha aqui nunca derruba nada. 1 aviso por tentativa de cadastro."""
        url = os.getenv('FLUXO_PEDIR_CONTRATO_URL')
        if not url:
            logger.error(f"[CONTRATO-FINANCEIRO] FLUXO_PEDIR_CONTRATO_URL nao configurada: ninguem foi avisado e o "
                         f"processo {dados_processo.get('cnj', 'N/A')} ficou com o contrato provisorio (pro bono).")
            return
        cnj = dados_processo.get('cnj', 'N/A')
        cliente = dados_processo.get('cliente') or dados_processo.get('autor') or 'N/A'
        advogado = dados_processo.get('advogado') or 'N/A'
        # O fluxo so repassa 'texto' ao Teams (sem expressoes la): a mensagem nasce aqui.
        texto = (f"Pedido de contrato de honorários. Processo {cnj} · Cliente {cliente} · "
                 f"Advogado: {advogado}. O contrato não foi informado no pedido: o processo foi cadastrado com o "
                 "contrato provisório Hon - 0000080/001 (pro bono). Qual é o contrato correto? "
                 "Informe o número (formato Hon - 0000080/001) para corrigirmos no processo.")
        if recusado:
            texto = (f"ATENÇÃO: o contrato informado antes foi recusado ({recusado}). "
                     f"Confira e responda de novo. {texto}")
        try:
            resp = requests.post(url, json={'texto': texto, 'cnj': cnj, 'cliente': cliente, 'advogado': advogado}, timeout=30)
            nivel = logging.WARNING if resp.status_code >= 300 else logging.INFO
            logger.log(nivel, f"[CONTRATO-FINANCEIRO] Fluxo retornou {resp.status_code} (CNJ {cnj}).")
        except Exception as e:
            logger.warning(f"[CONTRATO-FINANCEIRO] Falha ao acionar o fluxo: {e}")

    def _avisar_canal_cadastro(self, dados_processo: dict) -> None:
        """Logo apos cadastrar: POST no fluxo do Power Automate que publica o aviso em
        'Processos Validados' (docs/FLUXO_AVISO_CANAL.md). Sem TEAMS_AVISO_FLOW_URL nao faz nada."""
        url = os.getenv('TEAMS_AVISO_FLOW_URL')
        if not url:
            return
        modelo = os.getenv('LEGALONE_PROCESSO_URL', '')  # ex.: https://<escritorio>.novajus.com.br/processos/processos/details/{id}
        pid = dados_processo.get('legalone_api_id')
        responsavel = self.legalone._resolver_advogado_responsavel(dados_processo)
        payload = {
            'cnj': dados_processo.get('cnj', 'N/A'),
            'pasta': dados_processo.get('numero_pasta') or 'N/A',
            'cliente': dados_processo.get('cliente') or dados_processo.get('autor') or 'N/A',
            'contrario': dados_processo.get('contrario') or dados_processo.get('reu') or 'N/A',
            'advogado_nome': responsavel[0] if responsavel else 'N/A',
            'link': modelo.format(id=pid) if modelo and pid else '',
        }
        resp = requests.post(url, json=payload, timeout=30)
        if resp.status_code >= 300:
            logger.warning(f"[AVISO-CANAL] Fluxo retornou {resp.status_code}: {resp.text[:200]}")
        else:
            logger.info(f"[AVISO-CANAL] Aviso enviado para CNJ {payload['cnj']}.")

    def _notificar_teams_sucesso(self, dados_processo: dict) -> None:
        """Aciona o fluxo do Power Automate que posta o Adaptive Card
        Validei/Nao validei pro advogado responsavel e, no clique, avisa a
        Maria — ver docs/FLUXO_TEAMS_VALIDACAO.md. So um POST; quem monta e
        posta o card e' o fluxo, nao o Python. Falha aqui nunca derruba o
        cadastro — so loga aviso (mesma postura do e-mail de sucesso)."""
        webhook_url = os.getenv('TEAMS_VALIDACAO_FLOW_URL')
        if not webhook_url:
            logger.info("[TEAMS] TEAMS_VALIDACAO_FLOW_URL nao configurado — pulando notificacao.")
            return

        responsavel = self.legalone._resolver_advogado_responsavel(dados_processo)
        if not responsavel:
            logger.warning("[TEAMS] Advogado responsavel nao resolvido — pulando notificacao.")
            return
        nome, email = responsavel
        maria_email = os.getenv('TEAMS_REVISOR_EMAIL') or equipe.EQUIPE[equipe.REVISORA]  # 1o card (a revisora valida antes do advogado)

        payload = _montar_payload_teams_validacao(dados_processo, nome, email, maria_email)
        try:
            resp = requests.post(webhook_url, json=payload, timeout=30)
            if resp.status_code < 300:
                logger.info(f"[TEAMS] Fluxo de validacao acionado para {nome} sobre CNJ {dados_processo.get('cnj')}.")
            else:
                logger.warning(f"[TEAMS] Fluxo retornou {resp.status_code}: {resp.text[:300]}")
        except Exception as e:
            logger.warning(f"[TEAMS] Falha ao acionar fluxo: {e}")

    def _enviar_email_erro_smtp(self, notificacao: dict) -> tuple[bool, str]:
        host = os.getenv('SMTP_HOST')
        porta = int(os.getenv('SMTP_PORT', '587') or '587')
        usuario = os.getenv('SMTP_USERNAME') or os.getenv('SMTP_USER')
        senha = os.getenv('SMTP_PASSWORD')
        remetente = (
            os.getenv('SMTP_FROM')
            or os.getenv('SMTP_SENDER')
            or usuario
        )
        usar_tls = str(os.getenv('SMTP_USE_TLS', '1')).strip().lower() in ('1', 'true', 'yes', 'y')
        usar_ssl = str(os.getenv('SMTP_USE_SSL', '0')).strip().lower() in ('1', 'true', 'yes', 'y')

        if not host or not remetente:
            return False, "Configuração SMTP ausente"

        msg = MIMEMultipart('alternative')
        msg['Subject'] = notificacao['subject']
        msg['From'] = remetente
        msg['To'] = ', '.join(notificacao['to'])
        cc = notificacao.get('cc') or []
        if cc:
            msg['Cc'] = ', '.join(cc)
        msg.attach(MIMEText(notificacao['text'], 'plain', 'utf-8'))
        msg.attach(MIMEText(notificacao['html'], 'html', 'utf-8'))

        try:
            if usar_ssl:
                servidor = smtplib.SMTP_SSL(host, porta, timeout=30)
            else:
                servidor = smtplib.SMTP(host, porta, timeout=30)
            with servidor:
                servidor.ehlo()
                if usar_tls and not usar_ssl:
                    servidor.starttls()
                    servidor.ehlo()
                if usuario and senha:
                    servidor.login(usuario, senha)
                servidor.sendmail(remetente, notificacao['to'] + cc, msg.as_string())
            return True, "Enviado via SMTP"
        except Exception as e:
            return False, f"Falha no SMTP: {e}"

    def _enviar_email_erro_outlook(self, notificacao: dict) -> tuple[bool, str]:
        try:
            import pythoncom  # type: ignore
            import win32com.client  # type: ignore
        except Exception as e:
            return False, f"Outlook COM indisponível: {e}"

        try:
            pythoncom.CoInitialize()
            outlook = win32com.client.Dispatch("Outlook.Application")
            mail = outlook.CreateItem(0)
            mail.To = '; '.join(notificacao['to'])
            if notificacao.get('cc'):
                mail.CC = '; '.join(notificacao['cc'])
            mail.Subject = notificacao['subject']
            mail.HTMLBody = notificacao['html']
            mail.Send()
            return True, "Enviado via Outlook Desktop"
        except Exception as e:
            return False, f"Falha no Outlook Desktop: {e}"

    def _enviar_email_erro(self, email_data: dict, dados_processo: dict) -> None:
        """Envia email de notificação de erro com fallback automático."""
        # Pedido da fila: so avisa o advogado na ultima tentativa (ou erro de dado, que nao repete).
        if (email_data or {}).get('fila_id') and not (
                email_data.get('_definitivo') or email_data.get('_fila_final')):
            logger.info("[EMAIL-ERRO] Pedido da fila vai tentar de novo; e-mail de erro so na ultima tentativa.")
            return
        notificacao = self._montar_notificacao_erro(email_data, dados_processo)
        tentativas = [
            ("Graph", self._enviar_email_erro_graph),
            ("SMTP", self._enviar_email_erro_smtp),
            ("Outlook", self._enviar_email_erro_outlook),
        ]
        erros = []

        for nome, metodo in tentativas:
            ok, detalhe = metodo(notificacao)
            if ok:
                logger.info(
                    f"[EMAIL-ERRO] Notificação enviada -> {', '.join(notificacao['to'])} "
                    f"(CNJ {notificacao['cnj']}) via {nome}"
                )
                return
            erros.append(f"{nome}: {detalhe}")
            logger.warning(f"[EMAIL-ERRO] {nome} indisponível: {detalhe}")

        logger.error(
            "[EMAIL-ERRO] Nenhum método conseguiu enviar a notificação. "
            + " | ".join(erros)
        )

    # ------------------------------------------------------------------
    # Notificação de SUCESSO por email (espelho de _enviar_email_erro)
    # ------------------------------------------------------------------
    def _enviar_email_sucesso(self, email_data: dict, dados_processo: dict) -> None:
        """Envia email de confirmação de cadastro/decisão bem-sucedido."""
        email_data = email_data or {}
        dados_processo = dados_processo or {}

        cnj = dados_processo.get('cnj', 'N/A')
        pasta = dados_processo.get('numero_pasta') or 'N/A'
        cliente = dados_processo.get('cliente') or dados_processo.get('autor') or 'N/A'
        contrario = dados_processo.get('contrario') or dados_processo.get('reu') or 'N/A'
        link = email_data.get('forms_link', 'N/A')
        timestamp = datetime.now().strftime('%d/%m/%Y %H:%M:%S')

        qa_warnings = dados_processo.get('_qa_warnings', []) or []
        pedidos_stats = dados_processo.get('_pedidos_stats', {}) or {}
        preenchidos = pedidos_stats.get('preenchidos', 0)
        total = pedidos_stats.get('total', 0)
        mon = dados_processo.get('_monitoramento') or {}

        # Seção Monitoramento (item 11)
        mon_html = ""
        status_mon = (mon.get('status') or '').upper()
        if status_mon == 'OK' or status_mon == 'RESOLVIDO':
            cor = "#0a7a28"
            msg_mon = "Monitoramento configurado automaticamente."
            if status_mon == 'RESOLVIDO':
                msg_mon += f" (card #{mon.get('indice')}, confiança={mon.get('confianca'):.2f})"
            mon_html = (
                f'<div style="margin-top:12px;padding:10px;border-left:4px solid {cor};'
                f'background:#eafaf0;color:{cor};"><strong>Monitoramento:</strong> {msg_mon}</div>'
            )
        elif status_mon == 'PENDENTE':
            cards = mon.get('cards') or []
            sug = mon.get('sugestao') or {}
            dj = mon.get('datajud') or []
            jb = mon.get('jusbrasil') or {}
            cards_html = "".join(
                f"<li><pre style='white-space:pre-wrap;font-family:Consolas,monospace;font-size:12px;'>"
                f"{str(c)[:800]}</pre></li>" for c in cards[:5]
            )
            dj_resumo = "; ".join(
                f"classe={h.get('classe',{}).get('nome','?')} / tribunal={h.get('tribunal','?')}"
                for h in (dj[:3] if isinstance(dj, list) else [])
            ) or "sem hits"
            jb_fase = (jb or {}).get('fase') or 'N/A'
            mon_html = f"""
<div style="margin-top:12px;padding:12px;border-left:4px solid #cc0000;background:#fdecec;color:#8b0000;">
  <strong>⚠ Monitoramento PENDENTE</strong>
  <p>O sistema não conseguiu escolher automaticamente o processo correto para monitoramento.</p>
  <p><strong>Cards disponíveis ({len(cards)}):</strong></p>
  <ul>{cards_html}</ul>
  <p><strong>Datajud:</strong> {dj_resumo}</p>
  <p><strong>JusBrasil (fase):</strong> {jb_fase}</p>
  <p><strong>Sugestão do Brain:</strong> índice={sug.get('indice_escolhido','-')},
     confiança={sug.get('confianca','-')}, justificativa: {sug.get('justificativa','-')}</p>
  <p><strong>Ação necessária:</strong> acesse LegalOne &gt; clique em <em>Necessita ação</em>
     &gt; selecione o card correto.</p>
</div>
"""

        aviso_mon = aviso_monitoramento_descartado(dados_processo)
        if aviso_mon:
            mon_html += aviso_mon['html']

        qa_html = ""
        if qa_warnings:
            lis = "".join(f"<li>{w}</li>" for w in qa_warnings[:30])
            qa_html = f"<p><strong>QA Warnings ({len(qa_warnings)}):</strong></p><ul>{lis}</ul>"

        ped_cor = "#0a7a28" if total == 0 or preenchidos == total else "#b36b00"
        ped_html = (
            f'<p style="color:{ped_cor};"><strong>Pedidos:</strong> {preenchidos}/{total}</p>'
        )
        from legalone_api_payload import resumo_da_ia
        ia = resumo_da_ia(dados_processo)
        if ia:  # o robo nao tem a peticao: so o advogado consegue pegar o que a IA inventou
            ped_html += ('<p><strong>Preenchido pela IA, confira na peticao antes de validar:</strong></p>'
                         '<table border="1" cellpadding="6" cellspacing="0" style="border-collapse:collapse;">'
                         + "".join(f'<tr><th align="left">{k}</th><td>{_html_escape(v)}</td></tr>' for k, v in ia)
                         + '</table>')

        # Processo que ja existia nao teve cadastro: o email nao pode dizer que teve.
        pasta_existente = (
            getattr(self.legalone, '_pasta_existente', None)
            if getattr(self.legalone, '_ja_cadastrado_nada_a_fazer', False) else None
        )
        rotulos = rotulos_email_sucesso(dados_processo, pasta_existente)
        titulo = rotulos['titulo']
        tipo_label = rotulos['tipo_label']

        html = f"""
<html><body style="font-family:Arial,sans-serif;font-size:14px;">
<h2 style="color:#0a7a28;">{titulo} — LegalOne</h2>
<table border="1" cellpadding="6" cellspacing="0" style="border-collapse:collapse;">
  <tr><th align="left">Data/Hora</th><td>{timestamp}</td></tr>
  <tr><th align="left">Tipo</th><td>{tipo_label}</td></tr>
  <tr><th align="left">CNJ</th><td>{cnj}</td></tr>
  <tr><th align="left">Pasta</th><td>{pasta}</td></tr>
  <tr><th align="left">Cliente</th><td>{cliente}</td></tr>
  <tr><th align="left">Contrário</th><td>{contrario}</td></tr>
  <tr><th align="left">Forms</th><td><a href="{link}">{link}</a></td></tr>
</table>
{ped_html}
{qa_html}
{mon_html}
<p style="font-size:12px;color:#666;">Email automático — automação LegalOne.</p>
</body></html>
"""

        texto = (
            f"{rotulos['verbo']} - LegalOne\n\n"
            + (f"Pasta existente: {pasta_existente}\n" if pasta_existente else "")
            +
            f"Data/Hora: {timestamp}\nTipo: {tipo_label}\nCNJ: {cnj}\nPasta: {pasta}\n"
            f"Cliente: {cliente}\n"
            f"Contrário: {contrario}\nForms: {link}\n"
            f"Pedidos: {preenchidos}/{total}\n"
            f"QA Warnings: {len(qa_warnings)}\n"
            f"Monitoramento: {status_mon or 'N/A'}\n"
                    + (aviso_mon['texto'] if aviso_mon else '')
        )

        destinatarios = list(self._destinatarios_erro())
        respondente = self._email_do_respondente(email_data)
        if respondente and respondente.lower() not in {d.lower() for d in destinatarios}:
            destinatarios.append(respondente)
            logger.info(f"[EMAIL-OK] confirmando tambem para quem respondeu: {respondente}")

        cc = []
        ja_cobertos = {d.lower() for d in destinatarios}
        for copia in self._cc_sucesso(email_data, dados_processo):
            if copia.lower() not in ja_cobertos:
                cc.append(copia)
                logger.info(f"[EMAIL-OK] trabalhista — copiando: {copia}")

        self._enviar_notificacao({
            'cnj': cnj,
            'subject': (aviso_mon['prefixo_assunto'] if aviso_mon else '') + rotulos['assunto'],
            'text': texto,
            'html': html,
            'to': destinatarios,
            'cc': cc,
        })

    def _enviar_notificacao(self, notificacao: dict) -> None:
        tentativas = [
            ("Graph", self._enviar_email_erro_graph),
            ("SMTP", self._enviar_email_erro_smtp),
            ("Outlook", self._enviar_email_erro_outlook),
        ]
        for nome, metodo in tentativas:
            try:
                ok, detalhe = metodo(notificacao)
                if ok:
                    logger.info(f"[EMAIL-OK] Sucesso enviado via {nome} — {detalhe}")
                    return
                logger.warning(f"[EMAIL-OK] {nome} indisponível: {detalhe}")
            except Exception as e:
                logger.warning(f"[EMAIL-OK] {nome} exceção: {e}")
        logger.error("[EMAIL-OK] Nenhum método conseguiu enviar o email de sucesso.")

    def mostrar_estatisticas(self):
        """Mostra estatísticas com formatação visual"""
        resumo = self.formatter.format_statistics(self.stats)
        logger.info(resumo)

    def iniciar(self):
        """Inicia monitoramento"""
        if self.email_mode != 'graph':
            # So o monitor Graph le o Copilot, a resposta do Financeiro e o "Nao validei";
            # o de desktop descartaria tudo isso so com um aviso no log.
            raise SystemExit("Fonte de e-mail 'desktop' nao e suportada: configure AZURE_TENANT_ID, "
                             "AZURE_CLIENT_ID, AZURE_CLIENT_SECRET e GRAPH_USER_EMAIL (EMAIL_SOURCE=graph).")
        try:
            logger.info(f"\n{formatter.SYMBOLS['star']} INICIANDO AUTOMAÇÃO LEGALONE")
            logger.info(f"{formatter._get_separator('=', 80)}")
            logger.info(f"{formatter.SYMBOLS['arrow']} Monitorando: e-mails do Copilot ({OutlookMonitorGraph.COPILOT_ASSUNTO if OutlookMonitorGraph else '-'})")
            logger.info(f"{formatter.SYMBOLS['arrow']} Intervalo: {self.config['outlook']['intervalo_checagem']}s")
            logger.info(f"{formatter.SYMBOLS['arrow']} Modo: {'AUTOMÁTICO' if self.config['modo_automatico'] else 'MANUAL'}")
            logger.info(f"{formatter._get_separator('=', 80)}")
            logger.info(f"\n{formatter.SYMBOLS['info']} Pressione Ctrl+C para parar\n")

            from contratos_export import exportar_se_vencido
            def _pagina_ja_logada():
                # Nunca abre navegador nem faz login so para exportar: usa a sessao se ja houver uma.
                pg = self.legalone.page
                return pg if pg and not pg.is_closed() and not self.legalone._pagina_e_login() else None

            def _ao_ciclo():
                exportar_se_vencido(_pagina_ja_logada)
                from contrato_pendente import corrigir_respondidas
                def _pagina_para_corrigir():
                    # So e' chamada quando ha pendencia RESPONDIDA: ai pode abrir o navegador e logar.
                    return self.legalone.page if self.legalone.garantir_sessao_ativa() else None

                corrigir_respondidas(
                    _pagina_para_corrigir, self._get_cad_api().client,
                    avisar=lambda it, motivo: self._pedir_contrato_ao_financeiro(
                        {'cnj': it['cnj'], 'cliente': it.get('cliente'), 'advogado': it.get('advogado')},
                        recusado=f"{it.get('contrato_correto')}: {motivo}"))

            self.monitor_outlook.ao_ciclo = _ao_ciclo
            self.monitor_outlook.monitorar_continuamente(self.processar_email)

        except KeyboardInterrupt:
            logger.info(f"\n{formatter.SYMBOLS['warning']} Automação interrompida pelo usuário")
            self._shutdown_async_loop()
            self.mostrar_estatisticas()
        except Exception as e:
            error_info = formatter.format_error_details(str(e), source='iniciar')
            logger.error(error_info)
            logger.exception(e)
            self.salvar_log_erro(
                {'subject': 'Falha ao iniciar automação', 'sender': 'sistema', 'forms_link': 'N/A'},
                {
                    'erro': str(e),
                    'contexto': 'iniciar_automacao',
                    'traceback': traceback.format_exc(),
                },
            )
            self._shutdown_async_loop()
            self.mostrar_estatisticas()

    def _shutdown_async_loop(self):
        """Desliga o event loop persistente."""
        try:
            if hasattr(self, '_async_loop') and self._async_loop.is_running():
                self._async_loop.call_soon_threadsafe(self._async_loop.stop)
                self._async_thread.join(timeout=5)
        except Exception:
            pass


def main():
    """Função principal"""
    print(f"""
    {formatter._get_separator('=', 80)}
    {formatter.SYMBOLS['star']} AUTOMAÇÃO LEGALONE - OUTLOOK + COPILOT
    
    {formatter.SYMBOLS['arrow']} Monitora emails e cadastra processos automaticamente
    {formatter._get_separator('=', 80)}
    """)

    print("\n[MENU] Modo de operação:")
    print("   1. Automático (cadastra sem confirmação)")
    print("   2. Manual (pede confirmação)")
    print("   3. Teste (apenas monitora, não cadastra)")

    while True:
        escolha = input("\nOpção (1/2/3): ").strip()
        if escolha in ['1', '2', '3']:
            break
        print("[ERRO] Opção inválida!")

    config = {}
    if escolha == '1':
        config['modo_automatico'] = True
        print("\n[OK] Modo AUTOMÁTICO")
    elif escolha == '2':
        config['modo_automatico'] = False
        print("\n[OK] Modo MANUAL")
    else:
        print("\n[OK] Modo TESTE")
        config['modo_automatico'] = False

    intervalo = input("\nIntervalo em segundos (padrão 300): ").strip()
    if intervalo.isdigit():
        if 'outlook' not in config:
            config['outlook'] = {}
        config['outlook']['intervalo_checagem'] = int(intervalo)

    automacao = AutomacaoLegalOne(config)

    if escolha == '3':
        print("\n[TESTE] MODO TESTE - Apenas monitorando")

        def callback_teste(email_data):
            print("\n" + "="*80)
            print("[EMAIL] EMAIL DETECTADO (TESTE):")
            print("="*80)
            dados = email_data.get('dados_diretos') or {}
            print(f"Assunto: {email_data['subject']}")
            print(f"CNJ: {dados.get('cnj', 'N/A')}")
            print(f"Cliente: {dados.get('cliente', 'N/A')}")
            print("="*80)
            print("[AVISO]  Em modo normal, seria cadastrado automaticamente")

        automacao.monitor_outlook.monitorar_continuamente(callback_teste)
    else:
        automacao.iniciar()


LOCK_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "automacao.lock")


def _pid_vivo(pid: int) -> bool:
    """Windows: tasklist e' o mesmo mecanismo ja usado pelo iniciar_automacao.bat. So conta
    como vivo se o PID for de um python (PID reaproveitado por outro programa nao bloqueia).
    Se o tasklist falhar, assume vivo: melhor recusar do que rodar duas instancias."""
    try:
        saida = subprocess.check_output(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], text=True, errors="ignore"
        )
    except Exception:
        return True
    for linha in saida.splitlines():
        campos = [c.strip('"') for c in linha.split('","')]
        if len(campos) > 1 and campos[1] == str(pid):
            return campos[0].lower().startswith("python")
    return False


def _adquirir_lock_unico() -> bool:
    """Impede duas instancias rodando ao mesmo tempo contra a mesma caixa —
    causa raiz do 'abre duas telas / salva duas vezes' (11/09/2026): o
    supervisor do iniciar_automacao.bat sobe uma instancia nova sempre que a
    anterior morre, e nada impedia uma segunda instancia manual ou uma
    reexecucao da tarefa agendada de rodar em paralelo com ela.
    Criacao atomica (O_EXCL): duas partidas simultaneas nao passam as duas."""
    for _ in range(2):
        try:
            fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                pid_antigo = int(open(LOCK_FILE).read().strip())
            except (ValueError, OSError):
                pid_antigo = None
            if pid_antigo and _pid_vivo(pid_antigo):
                logger.error(
                    f"[LOCK] Ja existe uma automacao rodando (PID {pid_antigo}). "
                    "Encerrando esta instancia para nao duplicar cadastros."
                )
                return False
            logger.warning(f"[LOCK] Lock antigo (PID {pid_antigo}) morto — assumindo.")
            try:
                os.remove(LOCK_FILE)
            except OSError:
                pass
            continue
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        return True
    return False


def _liberar_lock_unico() -> None:
    try:
        if os.path.exists(LOCK_FILE) and int(open(LOCK_FILE).read().strip()) == os.getpid():
            os.remove(LOCK_FILE)
    except Exception:
        pass


if __name__ == "__main__":
    if not _adquirir_lock_unico():
        sys.exit(1)
    try:
        main()
    except Exception as e:
        logger.error(f"Erro fatal: {e}")
        logger.exception(e)
        input("\nEnter para sair...")
        sys.exit(1)
    finally:
        _liberar_lock_unico()
