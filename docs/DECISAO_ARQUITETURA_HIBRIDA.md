# Decisão de arquitetura: API oficial + automação headless (17/11/2026)

## Contexto

O suporte da Thomson Reuters (chamado 175027) informou que o que pedimos na API
fica para "prazo indeterminado". Tratamos como **não vai acontecer**:

| Operação | API oficial | Por quê |
|---|---|---|
| `POST /lawsuits` (cadastro inicial) | **bloqueada** | contrato de honorário obrigatório sem campo no `LawsuitModel`; `costCenters` dá erro com e sem |
| `POST /appeals` (recurso cível) | **bloqueada** | `costCenters` |
| `POST /tasks` (tarefas) | **bloqueada** | chave sem `Tasks.Write` (403) |
| `PATCH /lawsuits/{id}` (decisão, recurso trabalhista) | funciona, **parcial** | `resultReason` sem catálogo; `risk`/`result` com IDs minerados (poucos) |
| Arquivamento | funciona, **parcial** | `closed` (Encerrado) não é gravável e não muda sozinho |
| `GET` (busca por CNJ, catálogos, contatos) | **funciona** | — |

Hoje existem três canais:

1. **API oficial** (`legalone_api_client/cadastro/payload`): só leitura confiável e PATCH parcial.
2. **Form HTTP interno** (`legalone_http_cadastro.py`): POST do form clássico com os cookies
   da sessão headless. Cria processo com contrato e área. Só implementado para cadastro inicial.
3. **Navegador** (`legalone_cadastro.py`, Playwright headless + Guardian/visão): faz tudo, é o mais lento e frágil.

Roteamento atual (`automacao_legalone_completa.py:1027`): cadastro inicial vai por
HTTP **ou** API (flag), e qualquer falha cai no navegador. Decisão, recurso e
arquivamento vão **só** pelo navegador.

## Decisão

**A API é a fonte da verdade para leitura e conferência; ela não é o canal de escrita principal.
A escrita vai pelo canal mais barato que cubra 100% dos campos da operação, e o navegador
headless é o fallback universal.** Três regras:

### Regra 1: quem lidera cada operação

| Operação | 1º canal | 2º canal | Conferência (sempre API GET) |
|---|---|---|---|
| Cadastro inicial | Form HTTP interno | Navegador | processo existe pelo CNJ, com pasta |
| Decisão / Recurso trabalhista | API `PATCH`, **só se cobrir todos os campos** | Navegador | campos gravados batem com o Forms |
| Arquivamento completo | Navegador | — (API não marca Encerrado) | `statusId` = Arquivado, datas |
| Recurso cível (novo recurso na pasta) | Navegador (fase 2: form HTTP interno) | Navegador | appeal existe com `relatedLitigationId` |
| Tarefas pós-cadastro | Navegador | — | — |

O `POST /lawsuits` da API **sai da cadeia**: sempre retorna 400 neste tenant, só gasta uma chamada.

### Regra 2: fallback só quando é seguro (anti-duplicata)

Todo canal devolve um destes estados, em vez de só `sucesso: bool`:

- `OK`: gravou e a conferência pela API confirmou.
- `NAO_SE_APLICA`: o canal não cobre os campos (ex.: decisão com `motivo_resultado`). Nada foi escrito.
- `FALHOU_ANTES`: falhou antes de enviar qualquer escrita (lookup, form mudou, sessão). Nada foi escrito.
- `INCERTO`: a escrita foi enviada e não se sabe se entrou (timeout, resposta 200 sem confirmação).
- `BLOQUEADO`: regra de negócio (contrato de outro cliente etc.). Não tenta outro canal; avisa a equipe.

Fallback para o próximo canal **só** com `NAO_SE_APLICA` ou `FALHOU_ANTES`.
`INCERTO` passa primeiro por **reconciliação**: GET por CNJ com retry/backoff (≈3 tentativas em 10 s).
Se o registro existe, segue para "completar/conferir" (PATCH ou navegador em modo alteração), **nunca recria**.
Se a API estiver fora, não há como conferir: a operação para e vai para revisão manual.

Operações de alteração (decisão, arquivamento) são idempotentes: repetir grava o mesmo valor.
Nelas o risco é **falso sucesso**, não duplicata, e a conferência por GET resolve isso.
Criação (processo, recurso, tarefa) não é idempotente, e é aí que a Regra 2 importa.

### Regra 3: um único escritor por operação

Não mesclar API e navegador gravando campos diferentes do mesmo processo na mesma operação.
O `PATCH` da API é atômico (um id inválido derruba tudo), então a escolha é tudo ou nada: se algum campo
com valor no Forms não for resolvível pela API, a operação inteira vai pelo navegador.
Exceção já existente e aceita: o cadastro via form HTTP faz um PATCH complementar
(valor, pedidos) **depois** de confirmar a criação. É uma etapa sequencial, não uma disputa entre canais.

## Achados que impedem ligar a API em decisão/arquivamento hoje

1. **`build_archive_payload` lê chaves que o Forms não produz** (`status`, `data_encerramento`,
   `motivo_encerramento`). O Forms gera `data_arquivamento`, `tipo_resultado`, `resultado`, `motivo_resultado`.
   Com dados reais o PATCH sai vazio, volta 204, e seria registrado como **sucesso sem gravar nada**.
2. **`build_decision_payload`** só cobre `resultado`/`data_julgamento`/`data_sentenca`. O navegador grava
   fase Decisória, classificação por pedido, painel de resultado, moedas e ficha personalizada.
   Na prática, quase toda decisão real cairia em `NAO_SE_APLICA`.
3. Para qualquer canal da API: **PATCH vazio ou parcial = `NAO_SE_APLICA`, nunca `OK`.**

Ou seja: a API em decisão só compensa depois de alinhar o payload às chaves do Forms e de ter o
predicado de cobertura. Até lá o navegador continua liderando, com a conferência pela API.

## Caminho que mais reduz o navegador (fase 2, spike)

O form clássico usado no cadastro também serve para **alteração** (`/processos/Processos/Edit`
com o processo carregado) e existe para **novo recurso** (`/processos/recursos/create?MatterId=...`,
ver `debug_form_novo_recurso.json`). Se o spike confirmar, a mesma técnica (GET da página headless,
sobrescrever campos, POST com cookies) cobre:

- recurso cível **com** área/centro de custo (o que a API recusa);
- arquivamento **com** `IsEncerrado` (o que a API recusa);
- decisão completa, inclusive campos sem catálogo na API (os ids vêm dos lookups da própria tela).

Nesse cenário o navegador "clicando" fica só como fallback e para tarefas.

## Implementação proposta (ordem)

1. `legalone_canais.py`: enum de estados + `executar_operacao(op, dados)` com a cadeia por operação
   (tabela da Regra 1), a reconciliação de `INCERTO` e o log de qual canal gravou.
2. Adaptar `cadastrar_processo_http` para devolver estados: hoje um erro depois do POST (ex.:
   API fora na conferência) vira falha genérica e cai no navegador. O navegador tem dedupe próprio
   pela captura do CNJ, mas isso precisa ser explícito. Pôr retry/backoff no `buscar_processo` pós-POST
   (atraso de indexação gera falso "form não criou").
3. Conferência pós-escrita pela API para **todas** as operações, inclusive as feitas pelo navegador
   (o "salvou" do navegador hoje é inferido pela tela).
4. Corrigir `build_archive_payload`/`build_decision_payload` para as chaves reais do Forms, adicionar
   o predicado de cobertura e ligar a API em decisão só para os casos cobertos.
5. Spike do form interno em alteração e em novo recurso (fase 2).
6. Detecção automática de escopo: se `POST /tasks` passar a responder ≠ 403, as tarefas passam a ir pela API sem mudar código.

Flags: substituir `LEGALONE_CADASTRO_HTTP`/`LEGALONE_USE_API` por uma ordem de canais por operação em
`config_automacao.py`, mantendo as flags antigas como compatibilidade.

## Riscos

- Form interno não é API oficial: muda sem aviso e pode contrariar os termos de uso. Mitigação: detector
  "form mudou" já existe; vira `FALHOU_ANTES` e cai no navegador, com alerta.
- Sessão do usuário expira: o mesmo `garantir_sessao_ativa` atende o form HTTP e o navegador.
- Conferência depende da API estar no ar: sem ela, criação não é confirmada e vai para revisão manual.
  É mais lento, mas não duplica.

## Situação (17/11/2026)

Feito e testado ao vivo (CNJs fictícios, processos e contatos apagados depois):

- [x] Form interno ligado em produção (`LEGALONE_CADASTRO_HTTP=1`); `POST /lawsuits` da API fora da cadeia.
- [x] Form reduzido ao **esqueleto** (campos com `*` da tela + contrato + centro de custo);
      capa e extras pela API oficial em PATCHes separados; capa conferida por GET (`921c1a2`).
- [x] Contrário sem cadastro criado pela API oficial, com contato parecido bloqueando (`042ca4e`, `65e995c`).
- [x] Testes independentes do `.env` da máquina (`tests/conftest.py`).

Pendente, na ordem da seção "Implementação proposta":

- [x] Estados por canal (`OK`/`NAO_SE_APLICA`/`FALHOU_ANTES`/`INCERTO`/`BLOQUEADO`) e **reconciliação do
      `INCERTO`** (`legalone_canais.py` + `legalone_http_cadastro.py` + `automacao_legalone_completa.py`).
- [x] Conferência pela API também nas operações feitas pelo navegador (`conferir_pos_escrita_api`).
- [x] Payloads de decisão/arquivamento alinhados às chaves do Copilot (`build_decision_payload`, `cobertura_api_decisao`, `build_archive_payload` + guarda anti-PATCH vazio em `legalone_api_cadastro.py`).
- [ ] Spike do form interno em **alteração** (decisão/arquivamento com Encerrado) e **novo recurso**.
- [ ] Vigia diário da tela (abre o create sem salvar, confere campos e lookups, avisa no Teams).
- [ ] Mapear a chamada da tela nova (`firm.legalone.com.br`) como plano B se a clássica for desligada.
