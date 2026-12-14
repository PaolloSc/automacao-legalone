<div align="center">

<img src="docs/assets/banner.svg" alt="Automação LegalOne" width="100%"/>

<br/><br/>

**Cadastro automático de processos judiciais no LegalOne a partir de petições.**

Recebe os dados pelo agente Copilot Studio (o Microsoft Forms foi extinto em 03/12/2026), classifica com IA e cadastra no LegalOne via navegador (Playwright) ou API REST.

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Playwright](https://img.shields.io/badge/Playwright-2EAD33?logo=playwright&logoColor=white)](https://playwright.dev/python/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![CI](https://github.com/PaolloSc/automacao-legalone/actions/workflows/ci.yml/badge.svg)](https://github.com/PaolloSc/automacao-legalone/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-261230.svg)](https://github.com/astral-sh/ruff)

</div>

---

## 📑 Índice

- [Visão Geral](#-visão-geral)
- [Arquitetura](#-arquitetura)
- [Entrada pelo Copilot](#-entrada-pelo-copilot)
- [Validação no Teams e contrato do Financeiro](#-validação-no-teams-e-contrato-do-financeiro)
- [Tipos de Cadastro](#-tipos-de-cadastro)
- [Cadastro inicial: form interno + API oficial](#-cadastro-inicial-form-interno--api-oficial)
- [O que o bot preenche sozinho](#-o-que-o-bot-preenche-sozinho)
- [Jurimetria e risco](#-jurimetria-e-risco)
- [Setup](#-setup)
- [Variáveis de Ambiente](#-variáveis-de-ambiente)
- [Operação do dia a dia](#-operação-do-dia-a-dia)
- [Armadilhas conhecidas](#-armadilhas-conhecidas)
- [Estrutura do Projeto](#-estrutura-do-projeto)
- [Testes](#-testes)
- [Segurança & LGPD](#-segurança--lgpd)
- [Licença](#-licença)

---

## 🎯 Visão Geral

O gargalo do cadastro de processos é a **entrada manual de dados**. Este projeto automatiza todo o fluxo: do recebimento dos dados da petição até o cadastro final no LegalOne, com classificação inteligente do tipo de tarefa pelo caminho.

| Antes | Depois |
|-------|--------|
| Advogado preenche formulário manualmente | Envia PDF/DOCX ou conversa com o agente |
| Operador copia dados pro LegalOne | Bot cadastra sozinho |
| Sem classificação | IA identifica tipo de tarefa |
| ~15 min por processo | ~2 min, sem intervenção |

---

## 🏗 Arquitetura

```mermaid
flowchart LR
    subgraph Entrada
        B[Copilot Studio<br/>PDF/DOCX/texto]
    end
    subgraph Pipeline
        C[Graph API<br/>Monitor de emails]
        D[JSON do<br/>agente]
        E[Claude Brain<br/>Classificação IA]
    end
    subgraph Cadastro
        F[Playwright<br/>navegador]
        I[Form interno<br/>da tela clássica]
        G[API REST oficial<br/>LegalOne]
    end

    B --> C
    C --> D
    D --> E
    E --> I
    E --> F
    I --> H[(LegalOne)]
    G --> H
    F --> H
    I -. completa e confere .-> G
```

**Fluxo resumido:**

1. **Entrada** — agente Copilot Studio (chat aceita PDF/DOCX/DOC/texto); o Forms foi extinto
2. **Monitor** — `outlook_monitor_graph.py` lê emails via Microsoft Graph API
3. **Extração** — JSON direto do e-mail do agente (o Power Automate envia `LegalOne - Dados Extraidos de Peticao`)
4. **Classificação** — `claude_brain.py` identifica o tipo de tarefa
5. **Enriquecimento** — `datajud_client.py` busca a capa do processo no CNJ pelo
   número (ver [O que o bot preenche sozinho](#-o-que-o-bot-preenche-sozinho))
6. **Cadastro** — cadastro inicial pelo **form interno + API oficial**
   (`legalone_http_cadastro.py`), com o navegador (`legalone_cadastro.py`) de
   reserva; decisão, recurso e arquivamento pelo navegador. Ver
   [Cadastro inicial: form interno + API oficial](#-cadastro-inicial-form-interno--api-oficial)

> [!IMPORTANT]
> A origem dos dados existe **só** em `automacao_legalone_completa.py`,
> onde se decide *como obter* os dados. Do `dados_processo` em diante o
> caminho é único — `legalone_cadastro.py` não sabe de onde o dado veio.
> Garantido por `tests/test_capa_independe_da_origem.py`.

---

## 🔀 Entrada pelo Copilot

O monitor (`outlook_monitor_graph.py`) lê a caixa a cada 5 min e só reage a três assuntos:

| Assunto do e-mail | Quem manda | O que o robô faz |
|---|---|---|
| `LegalOne - Dados Extraidos de Peticao` | agente Copilot (via Power Automate) | cadastra o processo |
| `LegalOne - Correcao Necessaria` | fluxo de validação do Teams | cria a tarefa de correção para a **Maria** |
| `LegalOne - Contrato Respondido` | fluxo do Financeiro | grava o contrato que a Lilian informou; a troca sai no próximo ciclo |

O agente extrai os campos da petição, o advogado revisa no chat e o Power Automate
envia o e-mail estruturado ao robô. Doc do agente:
[`docs/COPILOT_AGENTE.md`](docs/COPILOT_AGENTE.md).

> [!NOTE]
> O Microsoft Forms foi **extinto em 03/12/2026**: e-mail de resposta do Forms não
> entra mais. `forms_mapping.py` continua em uso porque as instruções do agente
> espelham esse mapeamento; `forms_extractor*.py` ficou sem caminho de entrada.

Há também o webhook OCR (`peticao_api.py`, FastAPI: PDF/DOCX/DOC → Azure Document
Intelligence → Groq Llama → cadastro direto), uma entrada alternativa que não
depende de e-mail e não faz parte do fluxo diário.

---

## ✅ Validação no Teams e contrato do Financeiro

**Validação (depois do cadastro).** O robô chama o fluxo "Validacao Teams - Cadastro
LegalOne" (`TEAMS_VALIDACAO_FLOW_URL`):

1. Card para a **Maria** (`arquivo@`): *Validei* / *Não validei*.
2. Se ela validou, card para o **advogado responsável**.
3. Se o advogado também validou, o fluxo posta no canal "Processos Validados",
   com @menção da Maria e do advogado.
4. Em qualquer recusa, o fluxo manda o e-mail `LegalOne - Correcao Necessaria`
   (com `quem_recusou`) e a tarefa de correção vai sempre para a **Maria**.

Detalhes, passo a passo da montagem e testes: [`docs/FLUXO_TEAMS_VALIDACAO.md`](docs/FLUXO_TEAMS_VALIDACAO.md).

**Contrato de honorário.** Quando o pedido não traz contrato, o robô cadastra com o
provisório `Hon - 0000080/001` e dispara o fluxo "Pedir contrato ao Financeiro (com
resposta)": um card para a **Lilian** (`financeiro@`) pergunta o contrato certo. A
resposta volta pelo e-mail `LegalOne - Contrato Respondido` e o robô troca o contrato
no ciclo seguinte.

---

## 📋 Tipos de Cadastro

Suporta 5 tipos, cada um com seus campos específicos (ver [`forms_mapping.py`](forms_mapping.py)):

| Tipo | Descrição |
|------|-----------|
| 🟢 `CADASTRO INICIAL` | Processo novo |
| 🔵 `DECISOES` | Decisão em processo existente |
| 🟡 `RECURSO` | Interposição de recurso |
| ⚫ `ARQUIVAMENTO COMPLETO` | Encerramento total |
| ⚪ `ARQUIVAMENTO SIMPLES` | Baixa administrativa |

---

## 🧩 Cadastro inicial: form interno + API oficial

A API oficial **não cria processo** neste escritório: o contrato de honorário é
obrigatório e o `LawsuitModel` não tem campo para ele, e o centro de custo dá
erro com e sem (chamado 175027; o suporte deu prazo indeterminado). A tela
clássica salva com um POST de formulário comum, onde contrato e centro de custo
são campos simples. Por isso o cadastro inicial (`LEGALONE_CADASTRO_HTTP=1`) divide
o trabalho assim:

| Passo | Canal | O que faz |
|---|---|---|
| 1 | API oficial | o CNJ já existe? → robô trata "já cadastrado" |
| 2 | Tela (lookup) | acha o contrato e confere que é **do cliente**; senão **bloqueia** (e-mail de erro) |
| 3 | API oficial | contrário sem cadastro: confere se já existe (documento, nome sem pontuação/sufixo) e só então cria; nome **parecido** → bloqueia e pede CPF/CNPJ |
| 4 | Form interno | cria só o **esqueleto**: campos com `*` da tela + contrato + centro de custo |
| 5 | API oficial | confirma a criação; completa **capa** (título, tipo de ação, distribuição…) e **extras** (valor, pedidos, risco…) em PATCHes separados; relê a capa e confere |
| — | Navegador | reserva quando um passo falha **antes** de gravar (form mudou, natureza sem centro de custo, API fora) |

Testado ao vivo em 17/11/2026 com CNJs fictícios (processos e contatos apagados
depois). Decisão completa e pendências em
[`docs/DECISAO_ARQUITETURA_HIBRIDA.md`](docs/DECISAO_ARQUITETURA_HIBRIDA.md);
detalhes técnicos e testes em [`docs/SPIKE_CADASTRO_HTTP_INTERNO.md`](docs/SPIKE_CADASTRO_HTTP_INTERNO.md).

---

## 🧭 O que o bot preenche sozinho

Não peça no Forms nem no chat do agente o que o tribunal já publicou. Com o
**número CNJ** em mãos, o bot busca a capa do processo na API pública do
DataJud/CNJ (`datajud_client.py`) — uma requisição, a mesma para todos os
campos abaixo — e preenche **só o que chegar vazio**:

| Campo na ficha | De onde sai |
|---|---|
| `Justiça (CNJ)` | dígito J do próprio número (8=Estadual, 5=Trabalho, 4=Federal…) |
| `Instância (CNJ)` | `grau` (G1/G2) |
| `Classe (CNJ)` | `classe.nome` (código TPU junto) |
| `Assunto (CNJ)` | assunto principal — lista repetível `Assuntos_<guid>__AssuntoText` |
| `Vara/turma` | `orgaoJulgador.nome` |
| `Data da distribuição` | `dataAjuizamento` |
| `Risco` | tabela de jurimetria, pelo **código TPU** do assunto |

> [!NOTE]
> O índice público **não traz** partes, advogados nem valor da causa — isso
> continua vindo da petição. E sem CNJ válido não há capa: por isso o agente
> pergunta o número em vez de mandar `NAO LOCALIZADO` (petição inicial ainda
> não protocolada não tem número).

---

## 📊 Jurimetria e risco

O `risco` não é chute nem cópia do que a peça afirma. `jurimetria_datajud.py`
mede no DataJud, por tribunal, **quantos processos com aquele assunto foram
julgados improcedentes** e grava uma tabela em `docs/jurimetria/`:

```bash
python jurimetria_datajud.py --todos --refazer   # todos os tribunais (leva horas)
python jurimetria_datajud.py trt3 tjmg           # só alguns
python jurimetria_datajud.py --demo              # self-check, sem rede
```

| Decisão | Por quê |
|---|---|
| Arquivo, não consulta ao vivo | metade das chamadas ao DataJud volta 429/504, e a taxa é estatística estável |
| Corte por **tercil** da própria distribuição | TJMG rejeita 24% e TRF6 rejeita 38%: limiar fixo classificaria o TRF6 inteiro como risco alto |
| Amostra mínima de 500 decididos | abaixo disso a porcentagem é ruído |
| Casamento pelo **código TPU**, não pelo nome | "Horas in Itinere" aparece com três grafias entre tribunal e petição |

Quem lê a tabela em produção é `jurimetria_risco.py` — só leitura de arquivo,
sem rede. O agente do Copilot mostra o risco na conversa; **quem grava no
LegalOne é o bot**, pelo código, e a divergência sai no log:

```
[DATAJUD] risco do agente 'Alto' -> 'Medio' (codigo TPU do assunto)
```

Dois limites que precisam estar claros para quem lê o número: o movimento de
sentença é do **processo**, não do pedido (~70% das trabalhistas são
"procedente em parte"); e só vale para pedido **contencioso** — inventário e
divórcio consensual aparecem como risco alto sem significar nada.

---

## 🚀 Setup

```bash
# 1. Instalar dependências
pip install -r requirements.txt
playwright install chromium

# 2. Configurar credenciais
cp .env.example .env
# editar .env com seus valores

# 3. Rodar
python automacao_legalone_completa.py
```

> [!TIP]
> Para a **Opção B** (webhook OCR), suba a API com:
> ```bash
> uvicorn peticao_api:app --host 0.0.0.0 --port 8000
> ```

---

## 🔑 Variáveis de Ambiente

Ver [`.env.example`](.env.example). Principais:

| Variável | Uso |
|----------|-----|
| `LEGALONE_USERNAME` / `LEGALONE_PASSWORD` | Login LegalOne |
| `AZURE_TENANT_ID` / `AZURE_CLIENT_ID` / `AZURE_CLIENT_SECRET` | Graph API (emails) |
| `GROQ_API_KEY` | Extração via LLM (grátis) |
| `AZURE_DOC_INTELLIGENCE_*` | OCR Opção B |
| `DATAJUD_API_KEY` | Override da chave pública do CNJ (opcional) |
| `LEGALONE_ERROR_EMAIL_TO` | Quem recebe erro **e** sucesso (lista separada por vírgula) |
| `GRAPH_JANELA_MINUTOS` | Quanto tempo para trás o monitor olha (padrão 1440) |
| `LEGALONE_HEADLESS` | `1` roda sem janela; qualquer outra coisa abre o Chrome |
| `LEGALONE_CADASTRO_HTTP` | `1` faz o cadastro inicial pelo form interno + API oficial (navegador de reserva); `0` só navegador |
| `LEGALONE_API_CLIENT_ID` / `LEGALONE_API_CLIENT_SECRET` | Chave da API oficial (consulta, contatos, PATCH, conferência) |
| `LEGALONE_USE_API` | Cadastro **só** pela API oficial — deixe `false`: neste escritório o `POST /lawsuits` é sempre recusado |
| `TEAMS_VALIDACAO_FLOW_URL` | URL (secreta) do gatilho do fluxo de validação no Teams |
| `TEAMS_REVISOR_EMAIL` | Quem recebe o 1º card; padrão: Maria (`equipe.py`) |

> [!WARNING]
> Nunca commite o `.env`. Ele está no `.gitignore` por padrão.

---

## 🖥 Operação do dia a dia

**No PC do escritório** — `scripts/iniciar_automacao.bat` é supervisor: se o
Python cair, ele sobe de novo em 30s. Para reiniciar com código novo, basta
matar o processo Python; o `.bat` faz o resto.

```powershell
# reiniciar (o supervisor recria em ~30s)
Get-CimInstance Win32_Process -Filter "Name like '%python%' and CommandLine like '%automacao_legalone_completa%'" |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

**Na VM** — `sudo systemctl restart legalone` · `journalctl -u legalone -f`

**Logs:** `outlook_monitor.log` (tudo), `automacao_legalone.log` (resumo),
`processos_erro.log` (payload completo de cada falha).

### Reprocessar um e-mail já visto

O e-mail entra em `graph_processed_emails.json` **quando o Graph o entrega**,
não quando o cadastro dá certo — um ciclo que falha consome o e-mail do mesmo
jeito. Para trazê-lo de volta:

```bash
python scripts/retrigger_email.py                    # lista o que está marcado
python scripts/retrigger_email.py --desmarcar <trecho>
```

> [!CAUTION]
> O serviço guarda o estado **em memória** e reescreve o arquivo a cada ciclo.
> Editar o JSON com o bot vivo não adianta: pare o processo (e o supervisor),
> edite, e só então deixe subir.

---

## 🧨 Armadilhas conhecidas

Cada uma custou uma investigação; estão aqui para não custarem duas.

| Sintoma | Causa | Onde |
|---|---|---|
| Dois e-mails de erro por petição | o Power Automate manda do próprio usuário para ele mesmo: a mensagem existe em Enviados **e** na Entrada, com `id` diferente. Dedupe é por `internetMessageId` | `outlook_monitor_graph.py` |
| Campo do LegalOne com "NAO LOCALIZADO" escrito | é o marcador que o agente emite quando não acha; entrou em `_valor_eh_placeholder` | `legalone_cadastro.py` |
| Lookup fica vazio e o LegalOne recusa salvar | a resposta não existe no catálogo (ex.: "Acordo firmado a pedido do cliente"); abaixo de `SEMELHANCA_MINIMA_LOOKUP` = 0.6 o bot **limpa** em vez de chutar. O log mostra as opções vistas | `legalone_cadastro.py` |
| Seleção "some" do combobox | bento/Kendo só commita por teclado; o preenchimento confere o `*_Id` escondido e refaz com ArrowDown+Enter | `legalone_cadastro.py` |
| `list index out of range` na jurimetria | tribunal sem nenhum assunto com amostra ≥500; hoje reporta "so 0 assuntos com amostra" | `jurimetria_datajud.py` |
| Contato duplicado ("Claro S/A" x "Claro S.A.") | a busca `Contacts` da API ignora caixa e acento, mas **não pontuação**; CPF/CNPJ só casa formatado. `procurar_contato` busca por palavras e compara sem pontuação | `legalone_http_cadastro.py` |
| Processo criado com distribuição = hoje | o form grava a data do dia quando não recebe a data; o PATCH corrige se o Forms trouxer | `legalone_http_cadastro.py` |
| `POST /lawsuits` 400 (honorário / `costCenters`) | regra do escritório que a API não atende; o cadastro vai pelo form interno | `docs/parecer_api_legalone.md` |
| Teste de roteamento falha só na sua máquina | `load_dotenv()` no import vaza o `.env` real; `tests/conftest.py` limpa `LEGALONE_CADASTRO_HTTP` | `tests/conftest.py` |

---

## 📂 Estrutura do Projeto

```
.
├── automacao_legalone_completa.py   # 🎯 Orquestrador principal
├── outlook_monitor_graph.py         # 📧 Monitor de emails (Graph API)
├── forms_extractor.py               # 📝 Extração do Forms (extinto 03/12/2026, sem entrada)
├── forms_mapping.py                 # 🗺  Mapeamento de campos por tipo
├── claude_brain.py                  # 🧠 Classificação por IA
├── legalone_cadastro.py             # 🌐 Cadastro via Playwright (reserva; decisão/recurso/arquivamento)
├── legalone_http_cadastro.py        # 🧩 Cadastro inicial: form interno + API oficial
├── legalone_api_cadastro.py         # 🔌 API REST oficial (payload, PATCH, conferência)
├── datajud_client.py                # 🏛  Capa do processo na API do CNJ
├── jurimetria_datajud.py            # 📊 Gera as tabelas de risco por tribunal
├── jurimetria_risco.py              # 🎯 Lê a tabela pelo código TPU (sem rede)
├── equipe.py                        # 👥 Nome do advogado -> e-mail do escritório
├── peticao_api.py                   # 📤 Webhook OCR (Opção B)
├── peticao_extractor.py             # 🔍 OCR + extração (Opção B)
├── config_azure.py                  # ⚙  Config Azure
├── scripts/
│   ├── iniciar_automacao.bat        # ▶  Supervisor no PC (tarefa agendada)
│   ├── deploy_vm.sh                 # 🚚 Deploy pra VM (git ls-files + tar)
│   ├── retrigger_email.py           # 🔁 Reprocessar e-mail já visto
│   └── varredura_formulario.py      # 🔎 Dump de ids/labels da ficha
├── docs/
│   ├── COPILOT_AGENTE.md            # 📖 Doc do agente Copilot Studio
│   ├── FLUXO_TEAMS_VALIDACAO.md     # ✅ Validação no Teams (Maria → advogado → canal)
│   ├── jurimetria/                  # 📈 Tabelas de risco (61, uma por tribunal)
│   └── varredura/                   # 🧾 Ids reais da ficha, por data
└── tests/                           # ✅ Suíte de testes
```

---

## ✅ Testes

```bash
pytest                       # 254 testes, ~70s, sem rede
python jurimetria_risco.py   # self-check do parser da tabela
python jurimetria_datajud.py --demo
```

A CI roda `pytest` + `ruff` em cada push (ver [`.github/workflows/ci.yml`](.github/workflows/ci.yml)).

Os testes não tocam rede, LegalOne nem caixa de e-mail: o cliente do DataJud,
a página do Playwright e o Graph são substituídos por dublês. Cada correção
de bug entra com o teste que o reproduz — é o que impede a mesma armadilha de
voltar.

---

## 🔒 Segurança & LGPD

- `.env`, logs e screenshots **nunca** são versionados (ver [`.gitignore`](.gitignore))
- Dados de processos contêm informação de clientes — não commitar
- Sessões do navegador (`browser_data/`) contêm login autenticado — não commitar
- Chaves de API lidas via variável de ambiente, nunca hardcoded

---

## 📜 Licença

Distribuído sob a licença MIT. Ver [`LICENSE`](LICENSE).

<div align="center">
<sub>Feito para o escritório <b>Carvalho & Furtado</b> ⚖️</sub>
</div>
