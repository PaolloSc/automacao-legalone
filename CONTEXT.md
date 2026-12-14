# Glossário — pacote_automacao_legalone

## Campos da tela de recurso/cadastro do LegalOne (Novajus)

Três campos que o Copilot às vezes não preenche bem e que o
DataJud/CNJ pode complementar — são conceitos distintos, não sinônimos:

- **Órgão** (`OrgaoText`/`OrgaoId`): o **tribunal** em si (ex. "Tribunal de
  Justiça do Estado de Minas Gerais"). Catálogo guarda o nome por extenso,
  nunca a sigla ("TJMG"). Diferente de "Vara/Turma".
- **Vara/Turma** (`VaraText`/`NumeroVaraTurma`): o **órgão julgador
  específico** dentro do tribunal (ex. "3ª Câmara Cível"). Já preenchido
  pelo DataJud via `orgaoJulgador.nome` quando vazio.
- **Ação** / "Tipo de recurso" (`TipoAcaoText`): a classe processual (ex.
  "Agravo de instrumento"). Já preenchido pelo DataJud via `classe.nome`
  quando vazio — funcionando (100% de semelhança nos testes de 17/08/2026).
- **Assunto (CNJ)**: taxonomia TPU do processo. Já preenchido pelo DataJud
  via `assuntos[0].nome` quando vazio.

## Regra de preenchimento via DataJud

Campos de "capa do processo" (`_DATAJUD_CAMPOS` em `legalone_cadastro.py`)
só são preenchidos pelo DataJud quando o campo **já chegou vazio** do
Forms/Copilot — nunca sobrescreve uma resposta existente, mesmo que ela
esteja errada ou não resolva no catálogo. Roda nos três fluxos: cadastro
inicial, recurso cível e decisão (via `_aplicar_valores_monetarios` →
`_enriquecer_dados_datajud`).

## Derivação do tribunal a partir do CNJ

`jurimetria_datajud.alias_do_cnj(cnj)` deriva o tribunal **direto dos
dígitos J.TR do número do CNJ** (regex, sem chamada de rede) — mais
confiável que depender de um hit do DataJud existir. Usado pra resolver o
índice de busca do DataJud (`api_publica_tjmg` etc.) e, desde 17/08/2026,
por `LegalOneCadastro._orgao_do_cnj` pra alimentar o campo Órgão do
LegalOne: TJs sempre "Tribunal de Justiça do Estado de \<Estado\>", TRTs
sempre "Tribunal Regional do Trabalho da \<N\>ª Região" — validado ao vivo
contra o catálogo real, sem exceção nos 9 tribunais testados. `orgao`
entrou em `_DATAJUD_CAMPOS`, então segue a mesma regra "só preenche se
vazio" dos outros campos.

## Cadeia de fallback de visão (Guardian/agente visual)

`legalone_cadastro.py` tem um agente de visão (`_agente_visual`) usado
quando os seletores normais falham: marca elementos clicáveis com número,
manda o screenshot pra um modelo de visão, recebe de volta qual número
clicar. Cadeia de reserva (18/08/2026): Gemini (primário, precisa de
GOOGLE_API_KEY/GEMINI_API_KEY) → Groq (`qwen/qwen3.6-27b`, gratuito,
rápido, preciso — leu corretamente texto denso de uma tela real do
LegalOne) → Ollama local (moondream, sem custo de API, sem chave, mas
alucinou na mesma tela real — só entra se Groq também falhar) → OpenAI
GPT-4o (último recurso, precisa de OPENAI_API_KEY com crédito). A ordem
existe porque o OpenAI ficou sem crédito e travava toda recuperação
automática. Testado ao vivo: `avil/UI-TARS` (tentativa inicial) não tem o
mmproj embutido no pacote da comunidade — não aceita imagem;
`kimi-k2.7-code:cloud` exige assinatura paga do Ollama Cloud; Groq exige o
modelo exato `qwen/qwen3.6-27b` (roda em modo "thinking" — precisa de
max_tokens folgado, ~1024, senão corta antes do JSON final). Isso é diferente do
Visual Guardian
(visual_guardian.py), que usa claude_brain.py/Claude Sonnet pra
recuperação de erros de cadastro — os dois sistemas de visão são
independentes.

## Structured output do claude_brain.py (LangChain)

`ClaudeBrain.classificar_processo` tinha parse manual de JSON dentro de
bloco ```` ```json ```` na resposta em texto livre — falhava
silenciosamente e caía num fallback genérico. Desde 18/08/2026 usa
`with_structured_output` (LangChain) quando há um provedor com chave
estática configurado (`langchain_deepseek.ChatDeepSeek` para
DEEPSEEK_API_KEY, `langchain_anthropic.ChatAnthropic` para
ANTHROPIC_API_KEY); sem chave estática (fluxo OAuth puro, sem integração
pronta no LangChain pro access_token com refresh desta classe) cai pro
parse legado. Achado ao vivo: `deepseek-v4-pro` (modelo padrão) roda em
"thinking mode" e recusa `tool_choice` forçado — a chamada estruturada
usa `deepseek-chat` especificamente por isso (`_chat_model_langchain` em
`claude_brain.py`). Escopo deliberadamente pequeno: só
`classificar_processo` mudou; `send_message`/`ask` (usados pelo Guardian)
continuam no cliente HTTP cru de sempre.

## Embargos de terceiro (vínculo + pedido)

Spec completo em `docs/spec-embargos-de-terceiro.md`. Resumo: Cadastro
Inicial cível com "Tipo de vínculo" = "Embargos de terceiros" agora
preenche a seção "Vínculos" (`_preencher_vinculo_embargos_terceiro`),
ligando ao processo antigo informado no Forms — restrito só a esse tipo
de vínculo por decisão explícita (os outros tipos da mesma lista,
Cautelar/Conexo/Execução/etc., continuam sem tratamento). A seção
"Vínculos" é uma linha por GUID como Pedidos/Assuntos, com a pegadinha de
que os `<input>` usam o guid com `_` e o `<select>` `VinculadoAId` usa o
MESMO guid com `-` original (`_base_vinculo()` trata isso). Pedido
"Liberação de penhora de imóveis" vira "Penhora de Imóvel" via
`PEDIDOS_ALIASES_CATALOGO`, reaproveitando o catálogo existente em vez de
tentar criar um pedido novo.

**Copilot Studio atualizado e publicado em 18/08/2026** com essa mesma
regra (`docs/COPILOT_AGENTE.md`) — `tipo_vinculo`/`vinculo` viraram
Campos Comuns, aplica pra qualquer área (não só cível), já que o pedido
de "penhora" é compartilhado entre trabalhista e cível. Achado
importante nessa edição: o prompt vivo do Copilot **não tem mais** as
seções `### RECURSO`/`### ARQUIVAMENTO COMPLETO` (cortadas em algum
momento pelo limite de 8.000 caracteres, doc desatualizado) — pendente
de correção numa sessão própria.

## Vocabulário: cadastro via API REST (Legal One Firms Brazil)

A fonte de verdade pra nomes de campo/endpoint da API é o OpenAPI oficial
(`legal-one-firms-brazil-api-v10.yaml`, baixado do portal da Thomson
Reuters — ver `docs/legalone_api_schema.md`), **não** a planilha Excel
"API - Resource Mapping" que circulava antes (validada errada em vários
pontos ao vivo em 16/09/2026: paths, nomes de campo e até endpoints
inteiros que ela nem lista).

- **Pedido** (termo do Forms/negócio) = **Claim** na API
  (`LitigationClaimModel`). Não é texto livre: `claim` é uma referência
  (`{"id": N}`) a um item de um catálogo restrito por natureza do processo
  (`GET /litigationclaimtypename`, filtrado por `natureId`). O bot de
  navegador (`legalone_cadastro.py`) já resolve isso com um catálogo
  próprio (`PEDIDOS_CATALOGO_LEGALONE`); a API não tem esse catálogo
  embutido em lugar nenhum além dessa mesma system table.
- **Classificação do pedido** (êxito/perda, possível/provável/remota) não
  é um conceito único — a API separa em quatro, todos dentro de
  `claimRatings[]` (`LitigationClaimRatingModel`):
  - `ProbabilityType`: enum inline `Success`/`Loss` (êxito vs. perda).
  - `Probability`: referência a `GET /litigationclaimratingprobability`
    (possível/provável/remota).
  - `Status`: referência a `GET /litigationclaimratingsstatus`.
  - `Rating`: referência a `GET /litigationclaimsratingstypes`.
- **Advogado responsável** (termo do Forms) = participante do tipo
  `PersonInCharge` em `LitigationParticipantModel` — sempre `contactId`
  (nunca `userId`, esse campo não existe no schema). Só resolve se o
  `contactId` também for um usuário licenciado do LegalOne — um `Contact`
  comum criado via `POST /individuals`/`POST /companies` não serve pra
  esse papel especificamente.
- **Vínculo entre processos**: não existe pra `Lawsuit` (processo
  principal) — sem campo, sem sub-resource, confirmado no OpenAPI oficial.
  Existe um conceito parecido só em `AppealModel` (Recurso) e
  `ProceduralIssueModel` (Incidente):
  `relatedLitigationType`/`relatedLitigationId`, ligando o Recurso/
  Incidente ao processo/recurso/incidente de origem — equivalente de API
  do que `_preencher_vinculo_embargos_terceiro` já faz no bot de
  navegador. Gravável via POST, apesar de a doc dizer "só GET"; mas o
  `POST /appeals` é recusado neste tenant por `costCenters`, então recurso
  continua pelo navegador.
- **Campos customizados** (`customFields`, `CustomFieldModel`) existem de
  verdade e a estrutura (`customFieldId`/`textValue`/`listItemIdValue`/
  `contactIdValue`/`dateValue`/`booleanValue`) é real — os **IDs são por
  tenant** (`GET /customfieldsdefinitions`). No tenant do escritório (chave
  oficial desde 21/10/2026) só 2 são obrigatórios no processo: 3668
  "Datacloud configurado?" e 3674 "Você cadastrou o Centro de Custo?"
  (ambos "Sim": itens 7 e 11).

## Cadastro inicial híbrido: form interno + API oficial (17/11/2026)

A API oficial **não cria processo** neste tenant (contrato de honorário
obrigatório sem campo no `LawsuitModel`; `costCenters` dá erro com e sem —
chamado 175027, suporte deu prazo indeterminado). Vocabulário do caminho
adotado (`legalone_http_cadastro.py`, flag `LEGALONE_CADASTRO_HTTP`):

- **Form interno**: o POST de formulário que a tela clássica
  (`novajus.com.br/processos/Processos/Edit`) faz ao salvar, repetido por HTTP
  com os cookies da sessão headless. **Não é API**: não tem contrato nem
  suporte da Thomson Reuters.
- **Esqueleto**: o mínimo que o form envia — os campos com `*` na tela
  (status, pasta, cliente + posição, contrário, responsável + posição,
  natureza, escritórios, contrato de honorário, centro de custo, campos 3668/3674).
- **Capa** e **extras**: o que a API oficial grava por `PATCH` logo depois —
  capa = título, tipo de ação, distribuição, número antigo, fase, tribunal;
  extras = valor, pedidos, risco, resultado. PATCHes separados porque o PATCH
  é atômico (um id ruim nos pedidos derrubaria o título junto).
- **Conferência**: releitura da capa por `GET` depois do PATCH; divergência
  vira aviso, o processo continua criado.
- **Contrato de honorário**: id da **tela** (`LookupNegociacoesGrid`), diferente
  do id da API (`/services`): `Hon - 0000080/001` é 92 na tela e 1064 na API.
  Tem que pertencer ao cliente (`ContratanteId`), senão bloqueia. Só aparece
  na tela (`details/{id}`), a API não expõe.
- **Contrário**: se não existir, criado pela API oficial (`/individuals` ou
  `/companies`, CPF/CNPJ formatado ou `reason`). Antes, `procurar_contato`
  confere se já existe — a busca da API ignora caixa e acento, mas não
  pontuação. Parecido mas não igual → bloqueio pedindo CPF/CNPJ.
- **Bloqueio** (`CadastroBloqueado`): regra de negócio, vira e-mail de erro e
  **não** cai no robô. Falha técnica antes de gravar → cai no robô.

Decisão e pendências: `docs/DECISAO_ARQUITETURA_HIBRIDA.md`. Testes ao vivo:
`docs/SPIKE_CADASTRO_HTTP_INTERNO.md`.

## Cuidado: sugestões de outras IAs sobre a API LegalOne não são fonte de verdade

Um payload de exemplo gerado por outra IA (Gemini) trouxe `"type":
"Opposing"` para participante — **não existe** no enum real
(`Customer, PersonInCharge, OtherParty, Party, Other, LawyerOfOtherParty,
Requester`), confirmado buscando a string inteira no OpenAPI oficial (zero
ocorrências). A estrutura de `customFields` do mesmo exemplo bateu certo
com o schema real — então parte de uma sugestão pode estar certa e parte
inventada. Regra: qualquer nome de campo/endpoint sugerido por IA (Gemini,
Claude, etc.) ou por documentação de terceiros precisa ser conferido
contra `legal-one-firms-brazil-api-v10.json` (ou testado ao vivo) antes de
entrar no código — nunca aceitar de olhos fechados.

## Entrada só pelo Copilot (Forms extinto em 03/12/2026)

O monitor (`outlook_monitor_graph.py`) só lê três assuntos: `LegalOne - Dados
Extraidos de Peticao` (cadastro, vindo do agente Copilot), `LegalOne - Correcao
Necessaria` (recusa na validação) e `LegalOne - Contrato Respondido` (resposta da
Lilian). E-mail de resposta do Forms não entra mais. Onde este glossário diz
"Forms/Copilot", leia "Copilot"; `forms_mapping.py` segue valendo porque as
instruções do agente espelham esse mapeamento.

## Validação no Teams (ordem: Maria → advogado → canal)

Vocabulário do fluxo "Validacao Teams - Cadastro LegalOne" (Power Automate;
`TEAMS_VALIDACAO_FLOW_URL`, doc em `docs/FLUXO_TEAMS_VALIDACAO.md`):

- **1º card**: vai para a Maria (`maria_email`; no código, `TEAMS_REVISOR_EMAIL` ou
  `equipe.EQUIPE['Maria Karolyne Moraes Malard']`). *Validei* → 2º card.
- **2º card**: vai para o advogado responsável (`advogado_email`). *Validei* →
  mensagem no canal "Processos Validados", com @menção dos dois.
- **Recusa** (de qualquer um): e-mail `LegalOne - Correcao Necessaria` com JSON
  (`cnj`, `pasta`, `advogado_email`, `advogado_nome`, `quem_recusou`, `motivo`);
  `criar_tarefa_correcao` cria a tarefa e ela vai **sempre para a Maria**
  (`_montar_tarefa_correcao`).
- Cada execução do fluxo guarda a definição com que começou: editar o fluxo não
  muda uma execução que já está esperando resposta.

## Contrato de honorário via Financeiro (Lilian)

Sem contrato no pedido, o cadastro usa o provisório `Hon - 0000080/001` e o robô
chama o fluxo "Pedir contrato ao Financeiro (com resposta)" (`[CONTRATO-FINANCEIRO]`
no log): card para `financeiro@` (Lilian) esperando a resposta. A resposta volta
como `LegalOne - Contrato Respondido` (`[CONTRATO] Financeiro respondeu ...`) e a
troca do contrato sai no ciclo seguinte. Execuções antigas que ninguém respondeu
ficam "Running" no Power Automate e podem ser canceladas.
