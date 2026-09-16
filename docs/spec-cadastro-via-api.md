# Spec — Cadastro de processo via API REST do LegalOne (Firm Brazil)

## Problem Statement

Hoje, todo cadastro de processo no LegalOne passa pelo bot de navegador
(`legalone_cadastro.py`, Playwright), que é lento (2-3 min por processo,
pelas execuções reais observadas) e frágil (seletores de UI quebram
quando o LegalOne muda a tela, exigindo um agente de visão de reserva
pra recuperar erros). O escritório recebeu uma Consumer Key/Secret da
API REST oficial do LegalOne (Legal One Firms Brazil), que promete
cadastro direto, sem navegador, sem seletor pra quebrar — mas a
integração existente no código nunca tinha sido testada contra a API
real, e a única documentação disponível (uma planilha Excel de mapeamento
de recursos) provou estar errada em múltiplos pontos.

## Solution

Validar e corrigir a integração via API REST (`legalone_api_payload.py`,
`legalone_field_resolver.py`, `legalone_api_cadastro.py`) contra o
**OpenAPI oficial** baixado do portal de developers da Thomson Reuters
(fonte de verdade, substitui a planilha Excel), testando cada campo ao
vivo contra um tenant real, até que o fluxo de **cadastro inicial**
(`CADASTRO_INICIAL`) funcione ponta a ponta sem cair no bot de navegador.

## User Stories

1. Como advogado do escritório, quero que o cadastro inicial de um
   processo trabalhista/cível seja feito automaticamente via API, para
   que eu não dependa da estabilidade do navegador/seletores do LegalOne.
2. Como administrador da automação, quero que a chamada à API falhe de
   forma segura (sem cair pro bot de navegador silenciosamente) quando
   dados obrigatórios não resolvem, para que eu não gere cadastros
   incompletos ou duplicados.
3. Como desenvolvedor mantendo esse código, quero uma referência de
   schema real (`docs/legalone_api_schema.md`) e um glossário
   (`CONTEXT.md`) atualizados, para que eu não reintroduza bugs já
   corrigidos (nomes de campo errados, paths inventados) numa sessão
   futura.
4. Como advogado, quero que o cliente, a parte contrária e o pedido
   (claim) do processo sejam resolvidos automaticamente contra os
   catálogos reais do LegalOne (por nome ou documento), para que eu não
   precise informar IDs internos manualmente.
5. Como advogado, quero que a posição do cliente (autor/réu) seja
   inferida quando o Forms não informa explicitamente, usando a mesma
   regra já validada no bot de navegador, para que o cadastro não fique
   incompleto por falta desse dado.
6. Como administrador da conta, quero saber claramente quando um dado
   não pode ser resolvido porque a pessoa/empresa ainda não existe no
   LegalOne (em vez de o sistema tentar adivinhar), para que eu saiba
   quando preciso cadastrar esse contato manualmente antes.
7. Como advogado responsável por um processo, quero ser corretamente
   vinculado como `PersonInCharge`, para que o processo apareça
   corretamente atribuído a mim no LegalOne.
8. Como administrador, quero entender que vincular um advogado como
   responsável só funciona se ele já for um usuário licenciado do
   LegalOne (não basta ser um contato comum), para que eu saiba que
   preciso providenciar isso pela tela do sistema, não pela automação.
9. Como desenvolvedor, quero que pedidos (claims) sejam resolvidos contra
   o catálogo real por natureza do processo (`/litigationclaimtypename`),
   e não enviados como texto livre, para que a API não rejeite o
   cadastro por "nome de pedido incompatível com a natureza".
10. Como advogado, quero que contingência, previsão de êxito/perda,
    probabilidade, risco e tribunal (órgão) do processo sejam
    preenchidos automaticamente quando o Forms trouxer esse dado, para
    que menos campos precisem ser completados manualmente depois.
11. Como desenvolvedor, quero um `STATIC_MAP` documentado e atualizável
    pros campos sem endpoint de catálogo (risk/resultType/result/
    resultReason), minerado a partir de processos reais existentes, para
    que esses campos também possam ser preenchidos apesar de não terem
    tabela consultável.
12. Como gestor do escritório, quero saber com clareza que a chave de
    API atual aponta para um tenant diferente do LegalOne real de
    produção do escritório, para que eu possa buscar a chave correta com
    o suporte antes de confiar nos resultados de teste.
13. Como gestor, quero entender que hoje só o fluxo de Cadastro Inicial
    está coberto pela API — Decisão, Recurso e Arquivamento continuam
    exigindo o bot de navegador — para decidir se vale a pena investir em
    mapear esses fluxos também.

## Implementation Decisions

- **Fonte de verdade do schema**: o OpenAPI oficial
  (`legal-one-firms-brazil-api-v10.json`, baixado do portal de developers
  da Thomson Reuters) substitui a planilha Excel interna, que se provou
  errada em múltiplos pontos ao vivo (paths de system table, nomes de
  campo, endpoints inteiros ausentes). Toda consulta futura a esse schema
  deve usar o JSON (não o YAML — achamos uma divergência de parsing do
  YAML nos booleanos `Yes`/`No` de um campo não relacionado).
- **Seam principal**: `LegalOneApiCadastro.cadastrar_processo(dados) ->
  {"sucesso": bool, "erro": str|None, "id": int|None, "payload": dict}`.
  Recebe o dict `dados` já extraído do pipeline (Forms/DataJud/Copilot) e
  devolve um resultado estruturado, nunca lança exceção pra cima.
- **Seams de unidade**: `build_lawsuit_payload(dados, resolver, pedidos,
  default_status_id, default_area_id, default_office_id,
  default_rating_id) -> dict`, `build_participants(dados, resolver) ->
  list[dict]`, `build_claims(pedidos, resolver, nature_id,
  default_rating_id) -> list[dict]` — todas funções puras (sem rede),
  testadas com um `FakeResolver`/`FakeClient` que simula as tabelas do
  LegalOne.
- **Resolução de referências por nome**: `FieldResolver` (em
  `legalone_field_resolver.py`) resolve nome → ID contra as system
  tables reais da API (natureza, posição, tipo de ação, área, status,
  fase, tribunal, comarca, tipo de pedido, probabilidade de pedido),
  cada uma com cache em memória por instância. Nome→documento (CPF/CNPJ)
  usa o campo `identificationNumber` (não `documentNumber`, que não
  existe no schema) e precisa da máscara com pontuação, não dígitos
  puros. Nome→contato sem documento cai pra busca por nome exato
  (normalizado, sem acento) contra `/contacts`, descartando sufixos de
  papel entre parênteses (ex.: "Fulano (Reclamante)").
- **Participantes**: sempre usam `contactId` (nunca `userId`, que não
  existe no schema de `LitigationParticipantModel`). `PersonInCharge`
  exige que o `contactId` também seja um usuário licenciado do LegalOne —
  não há endpoint de API pra criar/licenciar usuário (`Users` só tem
  `GET`, confirmado 404 em `POST`/`PATCH`/`DELETE`). Posição
  (`positionId`) é obrigatória em todo participante; quando ausente no
  Forms, é inferida pela mesma regra do bot de navegador (verifica o
  texto de "Função exercida pelo RCTE" por pistas de reclamado/reclamante,
  default "Reclamado" = "Réu" — o escritório normalmente defende o
  empregador). O contrário fica sempre no polo oposto ao cliente.
- **Pedidos (claims)**: não são texto livre — `claim.id` referencia um
  item de `/litigationclaimtypename`, catálogo restrito por natureza do
  processo. Classificação do pedido é um objeto aninhado
  (`claimRatings[]`) com quatro conceitos distintos: `ProbabilityType`
  (enum `Success`/`Loss`), `Probability` (`/litigationclaimratingprobability`),
  `Status` (`/litigationclaimratingsstatus`) e `Rating`
  (`/litigationclaimsratingstypes`) — `Rating` não tem dado equivalente
  no Forms, só vem de config manual (`default_rating_id`).
- **Campos do processo sem catálogo REST algum**
  (`risk`/`resultType`/`result`/`resultReason`): resolvidos via
  `STATIC_MAP` minerado manualmente, escaneando processos reais
  existentes com `GET /lawsuits?$select=risk,resultType,result,
  resultReason` e coletando os pares id/descrição que aparecerem. Sem
  fallback de rede (`_resolve_static_only`), porque não existe endpoint
  pra cair.
- **Vínculo entre processos**: não existe para o recurso `Lawsuit`. Só
  existe (`relatedLitigationType`/`relatedLitigationId`) em
  `AppealModel` (somente leitura) e `ProceduralIssueModel` (editável) —
  relevante só se algum dia os fluxos de Recurso/Incidente forem
  mapeados via API.
- **Roteamento no pipeline**: `automacao_legalone_completa.py` já roteia
  `CADASTRO_INICIAL`/`GENERICO` pra API (`escolher_cadastro()`), com
  fallback automático pro bot de navegador se a API falhar — decisão
  arquitetural pré-existente, mantida.
- **Descoberta crítica, ainda sem solução**: a Consumer Key fornecida
  aponta para um tenant genérico/demo da Thomson Reuters, não para a
  instância de produção real do escritório (confirmado: usuários e
  contatos genéricos, sem nenhum dado do Carvalho & Furtado). Nenhuma
  validação feita nesta sessão reflete dados reais do escritório.

## Testing Decisions

- Testes só exercitam comportamento externo das funções puras
  (`build_lawsuit_payload`, `build_participants`, `build_claims`,
  `FieldResolver.*`) contra um `FakeResolver`/`FakeClient` — nunca
  mockam chamadas HTTP internas nem inspecionam estado privado.
- Prior art no próprio pacote: `tests/test_legalone_api_payload.py`,
  `tests/test_legalone_field_resolver.py`, `tests/test_legalone_api_client.py`,
  `tests/test_legalone_api_cadastro.py`, `tests/test_pipeline_api_routing.py`
  — 48 testes cobrindo esses seams (estado ao final desta sessão).
- Toda correção de bug feita nesta sessão foi **verificada ao vivo**
  contra a API real (não só nos testes com fake) antes do commit — via
  scripts descartáveis chamando `LegalOneApiClient`/`LegalOneApiCadastro`
  diretamente contra o processo de teste descartável criado no tenant.
  Recomendação: manter essa disciplina em mudanças futuras nesse módulo,
  já que a documentação oficial já provou estar incompleta/errada em
  vários pontos.

## Out of Scope

- Migrar os fluxos de Decisão, Recurso ou Arquivamento pra API — hoje só
  Cadastro Inicial está mapeado; os outros três continuam 100% no bot de
  navegador.
- Resolver `cityId`/`jurisdictionId`/`jurisdictionComplementId` — a API
  exige `stateId`+`justiceId` junto com `jurisdictionId` e não há dado
  confiável do Forms pra resolver os três com segurança ainda.
- Implementar `customFields` — mecanismo real e testável, mas o tenant
  disponível não tem os campos configurados que o escritório precisaria
  (Advogado responsável, Contrato de honorários); os 30 campos existentes
  são genéricos de demo da Thomson Reuters.
- Criar ou licenciar usuários do LegalOne via automação — não existe
  endpoint de API pra isso; é procedimento manual (roteiro gerado como
  wizard descartável nesta sessão, não commitado).
- Completar o `STATIC_MAP` de risk/resultType/result/resultReason além
  da amostra pequena minerada nesta sessão.

## Further Notes

- Antes de confiar em qualquer resultado desta integração pra produção,
  é preciso resolver o bloqueio do tenant errado — ver `CONTEXT.md`
  ("Vocabulário: cadastro via API REST") e a memória de sessão
  `legalone_api_tenant_errado`. As perguntas certas pro suporte
  LegalOne/Thomson Reuters já foram redigidas numa conversa anterior
  desta mesma sessão.
- Sugestões de outras IAs (ex.: um exemplo de payload gerado pelo
  Gemini) já erraram nomes de campo reais mais de uma vez nesta sessão
  (`"Opposing"` em vez de `OtherParty`) — qualquer sugestão externa
  precisa ser conferida contra o OpenAPI oficial antes de virar código.
- Ganho de tempo estimado: bot de navegador leva ~2-3 min por processo
  (observado em logs reais) e é frágil a mudanças de UI; a API responde
  em segundos e não depende de seletores — mas esse ganho só se realiza
  de fato depois que o tenant certo e os contatos/usuários reais do
  escritório estiverem disponíveis.
