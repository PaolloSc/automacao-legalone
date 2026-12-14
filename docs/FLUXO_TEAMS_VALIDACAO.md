# Fluxo: Validação no Teams (Maria → advogado → canal)

Motivo: depois do cadastro, a Maria Karolyne (revisão) e o advogado
responsável precisam confirmar que o processo está certo, com um botão de
verdade no Teams — não um e-mail que ninguém responde. Um card com botão
clicável dentro do Teams só funciona sem bot registrado através da ação
nativa do Power Automate **"Postar cartão adaptável e aguardar uma
resposta"**; ela já cuida de postar o card, esperar o clique e devolver a
resposta pro fluxo continuar. Por isso quem posta a mensagem não é o Python
— é esse fluxo.

O bot (`automacao_legalone_completa.py`, método `_notificar_teams_sucesso`)
só faz um POST simples nessa URL depois de um cadastro bem-sucedido, com os
dados do processo, do advogado e da Maria.

## Desenho geral

```
HTTP trigger
  → Card pra Maria (Validei / Não validei + campo Motivo)
    ├─ Validei
    │   → e-mail "LegalOne - Validacao Concluida" (quem=revisora)
    │   → HTTP: marca a tarefa "Revisar cadastro do processo {cnj}" como Cumprida
    │   → Card pro advogado (Validei / Não validei + campo Motivo)
    │       ├─ Validei
    │       │   → e-mail "LegalOne - Validacao Concluida" (quem=advogado)
    │       │   → HTTP: marca a tarefa "Processo {cnj} cadastrado — ciência" como Cumprida
    │       │   → posta no canal "Processos Validados" (Carvalho & Furtado Advogados - geral)
    │       └─ Não validei → e-mail "LegalOne - Correcao Necessaria" (quem_recusou=advogado)
    └─ Não validei
        → e-mail "LegalOne - Correcao Necessaria" (quem_recusou=maria)
```

Ordem invertida em 11/12/2026: a Maria confere primeiro, o advogado dá a
confirmação final. Em qualquer recusa, a tarefa de correção no Legal One vai
**sempre para a Maria** (`_montar_tarefa_correcao`), não para o advogado.
No payload, `maria_email` vem de `TEAMS_REVISOR_EMAIL` e, se ausente, do
e-mail da Maria em `equipe.EQUIPE` (antes caía em `atendimento@`).

O canal "Processos Validados" tem moderação ativada (só o Flow bot posta,
ninguém responde — configurado em Gerenciar canal → Moderação, exige ser
Team owner do "Carvalho & Furtado Advogados - geral").

O e-mail de correção é lido pelo `outlook_monitor_graph.py` (mesmo padrão do
Copilot/Forms — chave `dados_correcao` em vez de `dados_diretos`) e vira uma
tarefa no LegalOne pro advogado responsável via
`legalone_cadastro.criar_tarefa_correcao()`, com o motivo na descrição.

## Validei conclui a tarefa no Legal One (14/12/2026)

Quando alguém clica "Validei", a tarefa correspondente no Legal One vira
**Cumprida** (`statusId: 1`). Há dois caminhos, o rápido e o de reserva:

1. **HTTP direto no fluxo (principal):** três ações HTTP chamam a API do
   Legal One na hora do clique, sem esperar o robô.
2. **E-mail `LegalOne - Validacao Concluida` (reserva):** o robô lê a caixa
   a cada 300 s (`outlook_monitor_graph.py`, chave `dados_validacao`) e chama
   `legalone_cadastro.concluir_tarefa_validacao` →
   `legalone_api_tarefa.concluir_tarefa`. Se o HTTP já concluiu, o log mostra
   `tarefa JA_CONCLUIDA`; se o HTTP falhou, o robô conclui.

Corpo JSON do e-mail (assunto exato `LegalOne - Validacao Concluida`):
`{"cnj": "...", "quem": "revisora"}` ou `{"cnj": "...", "quem": "advogado"}`.

| `quem` | Descrição da tarefa procurada |
|---|---|
| `revisora` | `Revisar cadastro do processo {cnj}` |
| `advogado` | `Processo {cnj} cadastrado — ciência` |

### Cadeia HTTP (idêntica nos dois ramos, só muda a descrição)

Ficam logo depois do e-mail "Validacao Concluida" de cada ramo:

1. **HTTP (token):** `POST https://api.thomsonreuters.com/legalone/oauth?grant_type=client_credentials`,
   cabeçalho `Content-Type: application/x-www-form-urlencoded`, autenticação
   **Basic** com o client id/secret do `.env` do robô (`LEGALONE_API_*`).
2. **HTTP 1 (busca):** `GET {base_url}/tasks?$filter=description eq '<descrição>'&$select=id`,
   cabeçalho `Authorization: Bearer <access_token do passo 1>`.
   No ramo do advogado o travessão e o "ê" vão codificados na URL
   (`cadastrado %E2%80%94 ci%C3%AAncia`).
3. **HTTP 2 (conclui):** `PATCH {base_url}/tasks/<id da busca>` com corpo
   `{"statusId": 1}` e `Content-Type: application/json`. Responde 204.

`base_url` = `https://api.thomsonreuters.com/legalone/v1/api/rest`.

Regras que importam:

- **Premium:** a ação HTTP exige licença Power Automate Premium (já ativa no
  ambiente — o teste rodou).
- **Credenciais no fluxo:** o client id/secret ficam na ação de token. Ligue
  **Secure inputs** (e Secure outputs onde há token) nas três ações para o
  histórico de execuções não mostrar token nem segredo. Nunca copie esses
  valores para documentação ou chat.
- **No ramo do advogado o token é refeito** (ação própria): o advogado pode
  levar horas para clicar e o token da primeira chamada já teria expirado.
  O header da busca e do PATCH lê `outputs('HTTP_3')?['body']?['access_token']`
  (os nomes internos mudam se as ações forem coladas de novo — confira na
  Code view).
- **Falha não pode travar o fluxo:** a primeira ação *depois* da cadeia
  (no ramo do advogado, o primeiro "Obter token de @menção") roda com
  "run after" em **bem-sucedido, falhou, ignorado e expirou**. Assim o aviso
  no canal sai mesmo se a API do Legal One estiver fora.
- Tarefa Cumprida **não pode ser apagada** pela API (erro 400
  `InvalidOperation`); testes deixam resíduo para apagar pela tela.

### Armadilhas do editor do Power Automate

- A Code view é **somente leitura**; edite pela aba Parameters. Mas ela é a
  melhor forma de conferir o que foi gravado (URI, header, `runAfter`).
- Ao remover um chip de conteúdo dinâmico de uma URI, a **barra `/`** vizinha
  pode sumir (`tasks@{...}` em vez de `tasks/@{...}`). Digitar `/` abre o
  menu de inserção, mas o caractere entra.
- O editor de expressão mostra "This expression has a problem" mesmo para
  expressões válidas; o **segundo clique em Add** costuma gravar. Confirme
  sempre pela Code view.
- "Colar ação" fica no menu do botão direito sobre o **+** do canvas
  (Paste an action), não no painel "Add an action".

## O fluxo, passo a passo

**Onde:** https://make.powerautomate.com → Criar → Fluxo de nuvem automatizado

1. **Gatilho:** "Quando uma solicitação HTTP for recebida"
   - **"Quem pode acionar o fluxo?" = `Anyone`** (não `Any user in my tenant`,
     que é o padrão). Com `Any user in my tenant` o endpoint exige um token
     OAuth do Azure AD em todo POST (erro `DirectApiAuthorizationRequired`,
     HTTP 401) — o Python manda só um POST simples, sem token, então precisa
     ser `Anyone` (a segurança fica na própria URL, que carrega um `sig=`
     assinado).
   - Copie a URL completa pelo botão de copiar ao lado do campo **depois**
     de salvar com `Anyone` selecionado — só aí ela sai com o `sig=`. Isso
     vai em `TEAMS_VALIDACAO_FLOW_URL` no `.env`.
   - Esquema JSON do corpo:
     ```json
     {
       "type": "object",
       "properties": {
         "cnj": { "type": "string" },
         "pasta": { "type": "string" },
         "cliente": { "type": "string" },
         "contrario": { "type": "string" },
         "advogado_nome": { "type": "string" },
         "advogado_email": { "type": "string" },
         "maria_email": { "type": "string" }
       }
     }
     ```

2. **Ação:** Microsoft Teams → **"Postar cartão adaptável e aguardar uma resposta"** (pra Maria)
   - Postar como: Flow bot · Postar em: Chat com o Flow bot
   - Destinatário: `maria_email`
   - Card:
     ```json
     {
       "type": "AdaptiveCard",
       "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
       "version": "1.4",
       "body": [
         { "type": "TextBlock", "text": "Processo cadastrado - confirme os dados", "weight": "Bolder", "size": "Medium" },
         { "type": "FactSet", "facts": [
           { "title": "CNJ", "value": "@{triggerBody()?['cnj']}" },
           { "title": "Pasta", "value": "@{triggerBody()?['pasta']}" },
           { "title": "Cliente", "value": "@{triggerBody()?['cliente']}" },
           { "title": "Contrario", "value": "@{triggerBody()?['contrario']}" }
         ]},
         { "type": "Input.Text", "id": "motivo", "placeholder": "Se nao validou, o que precisa ajustar? (opcional)", "isMultiline": true }
       ],
       "actions": [
         { "type": "Action.Submit", "title": "Validei", "data": { "resposta": "Validei" } },
         { "type": "Action.Submit", "title": "Não validei", "data": { "resposta": "Nao validei" } }
       ]
     }
     ```

3. **Condição** — `@{body('Post_adaptive_card_and_wait_for_a_response')?['data']?['resposta']}` **é igual a** `Validei`.

4. **Ramo True (Maria validou):** Microsoft Teams → **"Postar cartão adaptável e aguardar uma resposta"** de novo, agora pro advogado (`advogado_email`), mesmo card (troca o texto do topo pra "Maria validou: sua confirmação final" e mantém um fact "Advogado" com `advogado_nome`).

   4.1 **Condição 1** dentro do True — mesma lógica, sobre a resposta *dessa* ação (`Post_adaptive_card_and_wait_for_a_response_1`):
     - **True (advogado validou):** "Postar mensagem em um chat ou canal" → Postar em: **Canal** → Equipe "Carvalho & Furtado Advogados - geral" → Canal "Processos Validados". Mensagem: `✅ Processo validado — CNJ @{triggerBody()?['cnj']} (Pasta @{triggerBody()?['pasta']}) | Cliente: @{triggerBody()?['cliente']} | Advogado: @{triggerBody()?['advogado_nome']} | Conferido por: @Maria e @advogado` (as duas menções reais, ver abaixo)
     - **Menções:** antes do "Postar mensagem", dois passos "Obter um token de @menção para um usuário": o 1º com `maria_email`, o 2º ("…1") com `advogado_email`. Na mensagem, os dois "@menção" vêm do conteúdo dinâmico, na ordem Maria, advogado. Sem o token a mensagem sai com texto simples e ninguém é notificado.
     - **Pendente de teste:** as menções foram adicionadas em 11/12/2026 e ainda não foram exercitadas numa execução real.
     - **Conclusão da tarefa:** antes dos tokens de menção entram o e-mail "Validacao Concluida" (`quem: "advogado"`) e a cadeia HTTP descrita acima (descrição `Processo {cnj} cadastrado — ciência`). No ramo True da Maria, logo após o "Validei" dela, entram o e-mail (`quem: "revisora"`) e a mesma cadeia com `Revisar cadastro do processo {cnj}`.
     - **False (advogado não validou):** Office 365 Outlook → "Send an email (V2)" — ver seção **E-mail de correção** abaixo, com `quem_recusou: "advogado"` e o motivo vindo de `@{body('Post_adaptive_card_and_wait_for_a_response_1')?['data']?['motivo']}`.

5. **Ramo False (Maria não validou):**
   - Office 365 Outlook → "Send an email (V2)" de correção, com `quem_recusou: "maria"` e motivo de `@{body('Post_adaptive_card_and_wait_for_a_response')?['data']?['motivo']}`.

## E-mail de correção

Quando alguém clica "Não validei" (advogado ou Maria), o fluxo manda um
e-mail pro Outlook monitorado (mesma caixa do Forms/Copilot) com:

- **Para:** `paollo.sanchez@carvalhofurtadoadv.com.br`
- **Assunto (exato):** `LegalOne - Correcao Necessaria` — é assim que
  `outlook_monitor_graph.py` reconhece (`CORRECAO_ASSUNTO`)
- **Corpo (JSON puro, sem HTML — cole direto, sem usar o editor rich text):**
  ```json
  {
    "cnj": "@{triggerBody()?['cnj']}",
    "pasta": "@{triggerBody()?['pasta']}",
    "advogado_email": "@{triggerBody()?['advogado_email']}",
    "advogado_nome": "@{triggerBody()?['advogado_nome']}",
    "quem_recusou": "advogado ou maria",
    "motivo": "@{body('...')?['data']?['motivo']}"
  }
  ```

O bot detecta esse e-mail (`dados_correcao` em vez de `dados_diretos`),
pula todo o fluxo de cadastro e chama
`self.legalone.criar_tarefa_correcao(dados_correcao)` — cria uma tarefa no
processo (mesmo mecanismo de `criar_tarefas_pos_cadastro`), atribuída à
**Maria Karolyne** (sempre, independente de quem recusou; `advogado_*` do payload só entra na descrição), com o motivo na descrição:
`"Corrigir processo {cnj} — reprovado por {quem}: {motivo}"`.

## Como testar

1. Salve o fluxo e copie a URL do gatilho HTTP pro `.env`
   (`TEAMS_VALIDACAO_FLOW_URL=...`).
2. Dispare um POST de teste (`curl`) e confira se o card chegou no chat da
   Maria no Teams, com o campo de motivo.
3. Clique "Validei" → confere se o card do advogado chegou.
4. Clique "Validei" no advogado → confere se a mensagem apareceu no canal
   "Processos Validados" (cuidado: é canal público; em teste use só o caminho
   de recusa).
5. Repita preenchendo o motivo e clicando "Não validei" (Maria ou advogado)
   → confere se o e-mail "LegalOne - Correcao Necessaria" chegou com o JSON
   certo, e se rodar o bot, se a tarefa de correção foi criada no LegalOne.

**Conclusão da tarefa testada ao vivo em 14/12/2026** (CNJ falso `TESTE-HTTP`, tarefas de teste só no usuário do próprio Paollo, cartões só no Teams dele):
- Ramo da revisora: "Validei" → tarefa "Revisar cadastro do processo TESTE-HTTP" (92466) virou Cumprida antes de o robô ler o e-mail; às 13:35 o robô registrou `revisora validou TESTE-HTTP: tarefa JA_CONCLUIDA`.
- Ramo do advogado: "Validei" no segundo cartão → tarefa "Processo TESTE-HTTP cadastrado — ciência" (92467) virou Cumprida.
- Teste do token/busca/PATCH em Python contra a API real: token 200, busca 200, PATCH 204, status 1. Achado no caminho: criar tarefa com `subTypeId` exige `publishDate` (corrigido em `legalone_api_tarefa.criar_tarefa`, commit d30aff8).
- Não conferido: o histórico de cada ação HTTP no fluxo e o post no canal desse teste. Rodar dois testes seguidos confunde os cartões: o cartão 2 de um run antigo continua respondível e roda a **versão do fluxo da época do disparo**.

**Ordem invertida testada em 11/12/2026** (próprio usuário nos dois papéis): card da Maria → Validei → card do advogado → Não validei → e-mail de correção com `quem_recusou: "advogado"` enviado, canal pulado. Os ramos "Maria não validou" e "advogado validou → canal" não foram exercitados após a inversão.

**Validado ao vivo em 11/09/2026 (ordem antiga)** (fluxo completo — 2 cards, canal e e-mail
de correção — testado com o próprio usuário em todos os papéis via `curl` +
cliques reais no Teams): card do advogado com campo motivo ok, card da Maria
ok, postagem no canal ok, e-mail de correção chegou com JSON correto
(`quem_recusou`, `motivo` incluídos). A criação da tarefa de correção no
LegalOne (`criar_tarefa_correcao`) ainda não foi testada ao vivo — só a
lógica pura (`_montar_tarefa_correcao`, testada em
`tests/test_tarefa_correcao.py`); a parte Playwright reaproveita
`_criar_uma_tarefa`, que também não foi validada ao vivo (ver
`ponytail:` em `_abrir_nova_tarefa`).

## Por que não a integração antiga (Graph app-only)

Uma versão anterior deste fluxo usava o Graph API direto (`POST
/teams/{id}/channels/{id}/messages`, com as permissões `ChannelMessage.Send`
e `User.Read.All` no app registration). Isso posta texto simples com
@menção, mas não dá pra ter um botão clicável de verdade sem registrar um
bot completo no Bot Framework — trabalho desproporcional pro que era só
"apertar um botão". O Power Automate já resolve isso com autenticação
própria (a conta de quem monta o fluxo), sem precisar desse app registration
nem das permissões extras.
