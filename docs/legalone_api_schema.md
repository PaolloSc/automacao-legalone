# LegalOne API — referência de schema real (Legal One Firms Brazil)

Fonte de verdade: `legal-one-firms-brazil-api-v10.yaml` (OpenAPI 3.0.1,
baixado do portal oficial de developers da Thomson Reuters em 16/09/2026).
**A planilha Excel "API - Resource Mapping" não é confiável** — validada
errada ao vivo em vários pontos (ver histórico abaixo). Use este documento
e, para o que não estiver aqui, o YAML diretamente.

## Base URL e auth

```
POST {token_url}  → OAuth2 client_credentials (Basic auth com client_id/secret)
Base: https://api.thomsonreuters.com/legalone/v1/api/rest
```

O base URL público redireciona internamente para um subdomínio específico
do tenant (ex.: `https://webapiazr.novajus.com.br/api/rest`) — isso é
normal, não indica erro de configuração.

## Lawsuits (`Rest.LawsuitScopes.Lawsuits`)

Campos confirmados obrigatórios no `POST /lawsuits` que a documentação
antiga não deixava claro:

| Campo | Origem |
|---|---|
| `folder` | livre, mas obrigatório — sem fallback da API (ao contrário da UI web, que autogera "Proc - NNNN") |
| `statusId` | `GET /litigationstatus` (**singular**, não documentado no Excel) |
| `natureId` | `GET /litigationnatures` |
| `responsibleOfficeId` / `originOfficeId` | **sem system table REST** — únicas rotas candidatas testadas (`Offices`, `OfficeDepartment`, `SystemTables.General/Offices`) deram 404. Só via config manual. |
| `phaseId` | `GET /litigationphases` |
| `participants[]` | ver abaixo — mínimo 1 `Customer` + 1 `PersonInCharge`, cada um com `positionId` |

## Participants (`LitigationParticipantModel`)

```jsonc
{
  "type": "Customer" | "PersonInCharge" | "OtherParty" | "Party" | "Other" | "LawyerOfOtherParty" | "Requester",
  "contactId": 123,       // SEMPRE contactId — não existe "userId" no schema
  "positionId": 2,        // GET /litigationparticipantpositions
  "isMainParticipant": true
}
```

- `Customer`/`OtherParty` resolvem por `identificationNumber` (CPF/CNPJ,
  **formatado com pontuação**, não em dígitos puros — campo errado na doc
  antiga era `documentNumber`, que não existe) ou por nome via
  `GET /contacts?$filter=contains(name,'...')`.
- `PersonInCharge` só aceita um `contactId` que **também seja usuário
  licenciado do LegalOne** — confirmado ao vivo testando com um `Contact`
  comum recém-criado (rejeitado: "Não foi encontrado o registro...") vs.
  um contato que já era usuário (aceito). Não há endpoint de escrita para
  `Users` (ver abaixo) — isso só se resolve pela tela do LegalOne.

## Users (`Rest.UserScopes.User`)

`POST`/`PATCH`/`DELETE` marcados **"Not Ready"** na doc para todos os
países — confirmado 404 ao vivo. Só `GET` funciona. Não dá pra criar ou
licenciar usuário via API.

## Claims / Pedidos (`LitigationClaimModel`)

Pedido **não é texto livre** — é uma referência a um catálogo restrito por
natureza do processo:

```jsonc
// POST /lawsuits/{lawsuitId}/claims
{
  "natureId": 6,
  "claim": {"id": 42},               // GET /litigationclaimtypename (filtrado por natureId)
  "contingency": "Active" | "Passive" | "WithoutContingency",
  "claimDate": "2026-01-01T00:00:00Z",
  "judgmentDate": null,               // nao "judgementDate"
  "remarks": "observação livre",
  "claimRatings": [
    {
      "RatingClaim": {"id": 1},        // referência de volta ao próprio claim/rating vinculado
      "Rating": {"id": 1},             // GET /litigationclaimsratingstypes
      "ProbabilityType": "Success" | "Loss",   // enum inline, PascalCase (nested model usa PascalCase, ao contrário do LawsuitModel que usa camelCase)
      "Probability": {"id": 1},        // GET /litigationclaimratingprobability (possível/provável/remota)
      "Status": {"id": 1},             // GET /litigationclaimratingsstatus
      "ClaimAmount": {"Value": 0.0, "Code": "BRL"}
    }
  ]
}
```

`build_claims`/`build_participants` em `legalone_api_payload.py` (estado
em 16/09/2026, antes do fix de pedidos) usava `Claim.description` (maiúsculo,
texto livre) e `probabilityType` solto no nível do claim — ambos rejeitados
pela API real. Ver `CONTEXT.md` para o vocabulário PT↔EN.

## Campos de previsão/resultado e localização (Lawsuit)

- `contingency` (`Active`/`Passive`/`WithoutContingency`) e `probabilityType`
  (`Success`/`Loss`) são campos **diretos do processo** (não do pedido —
  isso é `LitigationClaimModel.contingency`/`claimRatings[].ProbabilityType`,
  conceito duplicado mas independente). Confirmado ao vivo via PATCH (204).
- `courtId` → `GET /litigationcourts`. Confirmado ao vivo.
- `jurisdictionId` (comarca) exige **`stateId` e `justiceId` juntos** —
  confirmado ao vivo: `"O campo 'stateId' é obrigatório quando o campo
  'jurisdictionId' possui valor"` (idem `justiceId`). Não implementado
  ainda: não há dado do Forms que resolva os três com confiança.
- `probability` no nível do **processo** (não do pedido) **é editável**
  (confirmado ao vivo, PATCH 204) e reusa a mesma tabela dos pedidos
  (`GET /litigationclaimratingprobability`) — implementado.
- `risk`, `resultType`, `result`, `resultReason` **são editáveis**
  (confirmado ao vivo — `risk: {"id": 1}` e `resultType: {"id": 1}`
  persistiram certo), mas **não há nenhum endpoint de catálogo** pra
  descobrir os IDs válidos por nome (nem path, nem schema, buscado em toda
  a especificação). Só dá pra usar se você já souber o ID de antemão (ex.:
  lendo de um processo real existente e reaproveitando, ou perguntando ao
  suporte LegalOne a tabela fixa desses valores). Não é "campo que não
  existe" como eu tinha documentado antes — é "campo real sem catálogo
  consultável". Não implementado por falta de forma de resolver nome→ID.
- `resultDate`: string ISO 8601 simples (`"2026-09-16T00:00:00Z"`), sem
  lookup nenhum. Implementado, convertendo o formato DD/MM/AAAA do Forms
  (`data_julgamento` — "Data do julgamento/publicação da Sentença ou
  Acórdão"). Confirmado ao vivo (PATCH 204).
- **Vínculo entre processos**: não existe campo nenhum no `LawsuitModel`
  pra ligar dois processos principais entre si — confirma o que a
  planilha Excel também dizia (`Links: N`). **Mas existe um mecanismo
  parecido em outro lugar**: `AppealModel` e `ProceduralIssueModel`
  (Recursos e Incidentes) têm `relatedLitigationType`
  (`Lawsuit`/`Appeal`/`ProceduralIssue`) + `relatedLitigationId`, que
  ligam o Recurso/Incidente ao processo/recurso/incidente de origem. Em
  `AppealModel` é só leitura ("only available for GET method"); em
  `ProceduralIssueModel` é editável. Isso é o equivalente de API do que o
  bot de navegador já faz em
  `_preencher_vinculo_embargos_terceiro`/"Vínculos" — só relevante se um
  dia implementarmos cadastro de Recurso/Incidente via API (hoje só
  cadastro inicial de Lawsuit está implementado).

## Tarefas (Tasks) vinculadas a um processo

`TaskModel` (recurso `/tasks`, não aninhado sob `/lawsuits`) **não tem
nenhum campo** que referencie o Lawsuit diretamente. O vínculo é feito
depois, via sub-recurso próprio:

```
POST /tasks                              -> cria a tarefa, devolve {"id": N}
POST /tasks/{id}/relationships           -> {"linkId": <lawsuitId>, "linkType": "Litigation"}
```

(`AppointmentsTasksRelationshipsModel`; `linkType` também aceita
`Contact`, `Negociation`, `Service`, `CustomerContract`.) Confirmado ao
vivo: cria + vincula + `GET /tasks/{id}/relationships` mostrando o
vínculo persistido.

Campos obrigatórios de `TaskModel` no POST: `startDateTime`,
`endDateTime`, `typeId` (`GET /updateappointmenttasktypes`, ex.: 2 =
"Prazo", 4 = "Diversos"), `status.id` (`GET /appointmentstasksstatus`,
0 = "Pendente"), e um `participants[]` com pelo menos um item contendo
`isResponsible`/`isExecuter`/`isRequester` (`AppointmentTaskParticipantModel`
— essas três flags ficam DENTRO do participante, não no nível da
tarefa, apesar da mensagem de erro da API listá-las como se fossem
campos do `taskModel` diretamente).

## Recurso (Appeal) vinculado ao processo de origem — API aceita, doc está errada

`AppealModel.relatedLitigationId` tem na descrição do schema oficial
"It only available for GET method" — **isso é falso, confirmado ao
vivo**: `POST /appeals` com `relatedLitigationType: "Lawsuit"` +
`relatedLitigationId: <lawsuitId>` cria o Recurso já vinculado ao
processo de origem (201, testado e confirmado). Outras armadilhas do
mesmo POST:
- O tipo do recurso é o campo `type` (enum `Judicial`/`Administrative`/
  `Arbitral`, igual `LawsuitModel`) — a mensagem de erro de validação
  chega a citar um campo interno `tipoJudAdmArbId` como se fosse
  obrigatório, mas ele **não existe** no schema (é vazamento de nome
  interno do backend na mensagem de erro).
- `AppealModel` **não tem** `originOfficeId` (só `responsibleOfficeId`)
  — diferente de `LawsuitModel`, que tem os dois.
- Fora isso, `Appeal` exige os mesmos participantes obrigatórios que
  `Lawsuit` (`Customer` + `PersonInCharge`, cada um com `positionId`).

Isso significa que **Recurso via API é tecnicamente viável** (diferente
do que a sessão concluiu antes de testar) — não implementado no código
ainda, é decisão em aberto se vale o esforço.

## Decisão — não é um evento separado, é atualização de campos do processo

Não existe `POST /decisions` nem recurso equivalente. Uma "decisão" no
LegalOne, pelo que o schema mostra, é só um `PATCH` nos campos já
existentes do `Lawsuit` (`result`, `resultType`, `resultReason`,
`resultDate`, `decisionDate`, `probabilityType`, `probability`, `risk`)
— todos já implementados nesta sessão (ver seção acima). Não precisa de
uma função nova dedicada a "decisão", só chamar o mesmo `PATCH` que já
existe com os campos preenchidos depois que a decisão sai.

## Histórico de divergências achadas ao vivo (16/09/2026)

Tudo isto foi assumido a partir da planilha Excel e comprovado errado
contra a API real, nesta ordem de descoberta:

1. `_PATHS` de system table com prefixo `SystemTables.*/` — path real é o
   nome bare (`LitigationNatures`, `Areas`, etc).
2. `LitigationStatuses` (plural) não existe — é `LitigationStatus` (singular),
   nem sequer listado no Excel.
3. `resolve_contact_id` filtrava por `documentNumber` — campo não existe;
   correto é `identificationNumber`, guardado com pontuação.
4. Participante `PersonInCharge` com `userId` — campo não existe; é sempre
   `contactId`, e precisa ser usuário licenciado.
5. `positionId` obrigatório em todo participante — não documentado como
   tal na planilha.
6. `Claim.description` livre e `probabilityType` solto — schema real exige
   `claim.id` (catálogo por natureza) e `claimRatings[]` estruturado.

## Histórico de divergências achadas ao vivo (17/09/2026)

7. `resolve_claim_type` não filtrava por natureza porque `linksNature` não
   vinha no GET — na verdade vem, só precisa de `$expand=linksNature`
   explícito na query (confirmado lendo o OpenAPI `(4).json` completo e
   testando ao vivo). Corrigido: agora desempata pedidos de mesmo nome em
   naturezas diferentes.
8. `jurisdictionId` (comarca/Foro) segue fora de escopo, mas o schema
   completo mostra o caminho: `LitigationJurisdictionModel` tem `justiceId`
   (Instância) + `stateId` (Estado) como campos próprios, resolvíveis via
   `$filter` normal em `/litigationjurisdictions` — não é um beco sem
   saída, só falta o Forms extrair Instância/Estado de forma confiável
   antes de valer a pena implementar.
9. Confirmado (schema completo): não existe `DecisionModel`/`ArchivingModel`
   nem endpoint dedicado para Decisão/Arquivamento — mantém-se a conclusão
   anterior de que Decisão é só PATCH nos campos de resultado já
   implementados.
10. Ambiguidade do `probabilityType` (0/1) em `/litigationclaimratingprobability`
    resolvida ao vivo via PATCH em `Lawsuits/{id}`: `probabilityType=0` só é
    aceito junto com `"probabilityType": "Success"`, `probabilityType=1` só
    com `"Loss"` (id da faixa errada dá 400 "Probabilidade selecionada não
    foi encontrada"). Vale tanto para `Lawsuit.probability` quanto para
    `claimRatings[].Probability` — `resolve_claim_probability` agora recebe
    esse tipo e desambigua.

## Decisão e Arquivamento via API (17/09/2026)

Implementados como PATCH em `Lawsuits/{id}` (não existe endpoint dedicado
de Decisão/Arquivamento, confirmado no schema completo) — `atualizar_decisao`
e `arquivar_processo` em `legalone_api_cadastro.py`.

Uma sugestão externa (não-verificada) propôs enviar `"closed": true` no
payload de arquivamento. **Errado, confirmado ao vivo**: a API rejeita esse
campo em PATCH (400 "A propriedade 'closed' não deve ser informada para uma
ação de alteração"), e mesmo colocando `statusId` como "Arquivado" +
`closingDate`, o campo `closed` continua `false` no GET — não existe forma
de setá-lo via API nesta rodada de testes. O arquivamento fica só com
`statusId` + `closingDate` + `closingReason`.

A mesma sugestão também dizia que o `jurisdictionId` (Foro/Comarca) precisa
de `stateId` **e** `levelId` (Instância) juntos. Conferido no schema: errado
— `LitigationJurisdictionModel` (o catálogo do Foro) só tem `justiceId` +
`stateId` como campos próprios; `levelId` é uma hierarquia paralela
(Justiça → Instância) sem relação com a busca de Foro. A limitação real
documentada no item 8 acima (falta Estado/Justiça confiável vindo do Forms)
continua de pé, só a causa que a sugestão externa apontou estava errada.
