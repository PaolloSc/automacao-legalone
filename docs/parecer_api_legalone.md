# Parecer técnico — API Legal One Firms Brazil (para suporte LegalOne/Thomson Reuters)

**Contexto:** estamos integrando o sistema do escritório diretamente via
API REST (Legal One Firms Brazil, OpenAPI v10), substituindo parte do
preenchimento manual/via robô de navegador. Ao longo dos testes, com base
na especificação OpenAPI oficial baixada do portal de developers,
encontramos divergências entre a documentação e o comportamento real da
API, além de pontos que consideramos incompletos. Reportamos abaixo para
que o time de suporte possa confirmar, corrigir a documentação, ou nos
orientar sobre o caminho certo.

## 1. Chave de API (RESOLVIDO em 21/10/2026)

A primeira Consumer Key (16/09) apontava para um tenant de demonstração
da Thomson Reuters. A chave oficial do escritório, fornecida depois,
autentica no ambiente correto (contato "Carvalho & Furtado Advogados
Associados", pastas `Proc - 000NNNN`). Sem pendência neste item.

## 2. Mensagens de erro de validação citam nomes de campo que não existem no schema

Ao enviar um `POST /appeals` incompleto, o erro retornado citava o campo
`tipoJudAdmArbId` como obrigatório. Esse nome não existe em nenhum lugar
do schema oficial (`AppealModel` usa apenas `type`, enum
`Judicial`/`Administrative`/`Arbitral`). Parece um vazamento de nome
interno do backend na mensagem de erro — vale corrigir pra citar o campo
público real, ou pelo menos documentar o de/para.

**Respondido (chamado 175027, 28/10/2026):** o suporte confirmou que
`tipoJudAdmArbId` é o nome interno do campo público `type` (valores
`Judicial`/`Administrative`/`Arbitral`), com a mesma regra em appeals,
lawsuits e procedural issues. A validação está correta; há correção
prevista para o erro passar a citar `type`. Sem impacto aqui: o payload
já envia `type` (padrão `Judicial`) em processo e recurso, e nenhum
código depende do nome no `target` do erro.

## 3. Campo `relatedLitigationId` documentado como somente leitura, mas aceita escrita

A descrição do schema para `AppealModel.relatedLitigationId` diz "It only
available for GET method". Na prática, `POST /appeals` com
`relatedLitigationType: "Lawsuit"` + `relatedLitigationId: <id>` funciona
normalmente (201, testado múltiplas vezes) e vincula o Recurso ao
processo de origem. A documentação está desatualizada ou incorreta nesse
ponto — o comportamento real é útil pra nós, só pedimos a correção da doc
pra não confundir outros integradores.

## 4. Campos `risk`, `resultType`, `result`, `resultReason` são editáveis mas não têm endpoint de catálogo

Confirmamos que `Lawsuit.risk`, `resultType`, `result` e `resultReason`
aceitam `PATCH` normalmente (`{"id": N}`, 204), mas **não encontramos
nenhum endpoint GET nem menção no schema** de uma tabela de sistema que
liste os IDs válidos e seus nomes (ao contrário de campos parecidos como
`courtId`, que tem `/litigationcourts`). A seção "System Tables" da
especificação lista dezenas de tabelas auxiliares (`/areas`, `/banks`,
`/cities`, `/countries`, `/financeaccounts`, etc. — a própria descrição
da tag diz: *"Facilitates retrieval of system-defined lookup data, such
as lists of areas, banks, cities, countries, financial categories,
litigation types, and other standard reference tables"*), mas nenhuma
delas cobre risco/resultado. Isso nos obrigou a "minerar" os poucos IDs
em uso lendo processos reais existentes (`GET
/lawsuits?$select=risk,resultType,result,resultReason`), o que é frágil e
incompleto — no caso de `resultReason` especificamente, não conseguimos
achar nenhum ID válido nem por essa via (tentamos `id: 1`, retornou "Não
foi encontrado o registro"). **Poderiam nos indicar o endpoint correto
(se existir) ou fornecer a tabela fixa desses valores?**

Detalhe relevante pra reprodução: o `PATCH` é atômico — testamos enviar
`risk`+`resultType`+`resultReason` juntos com um `resultReason.id`
inválido, e o `PATCH` inteiro foi rejeitado (400), inclusive os dois
campos com IDs válidos. Só conseguimos confirmar que `risk`/`resultType`
funcionam enviando-os sozinhos, sem o `resultReason`.

## 5. `jurisdictionId` (Foro/Comarca) tem dependência não intuitiva de `stateId`+`justiceId`

Enviar `jurisdictionId` sozinho no `PATCH`/`POST` de Lawsuit retorna erro
exigindo que `stateId` e `justiceId` também estejam preenchidos. Isso está
correto do ponto de vista do modelo de dados (`LitigationJurisdictionModel`
de fato tem esses dois campos), mas não está documentado como
pré-requisito na descrição do próprio campo `jurisdictionId` — só
aparece via mensagem de erro em runtime. Sugerimos adicionar essa
dependência na descrição do schema.

## 6. Ambiguidade não documentada em `/litigationclaimratingprobability`

Esse catálogo retorna duas faixas paralelas de registros com a mesma
`description` (ex.: dois registros "Provável", um com `probabilityType: 0`
e outro com `probabilityType: 1`). Confirmamos via `PATCH` que **usar o
`id` da faixa errada junto com `probabilityType: "Success"`/`"Loss"`
retorna 400** ("Probabilidade selecionada não foi encontrada") — ou seja,
o `id` só é válido combinado com o `probabilityType` (string) certo no
payload de `claimRatings[]`/`Lawsuit.probabilityType`. O campo inteiro
`probabilityType` (0/1) do catálogo não tem documentação nenhuma
explicando o que os valores 0 e 1 significam — teve que ser descoberto
por tentativa e erro. Vale documentar isso explicitamente.

## 7. Campo `closed` do Lawsuit não é gravável via PATCH e não muda sozinho

Tentamos usar `"closed": true` num `PATCH /lawsuits/{id}` pra arquivar um
processo — a API rejeita com 400 ("A propriedade 'closed' não deve ser
informada para uma ação de alteração"). Ajustamos para usar apenas
`statusId` (para "Arquivado") + `closingDate` + `closingReason`, o que
funciona (204). Porém, mesmo com esses três campos preenchidos, `closed`
continua retornando `false` no GET subsequente. **Existe alguma forma
suportada de setar `closed: true` via API**, ou esse campo é
exclusivamente derivado por algum processo interno que não é acionado
apenas por essas mudanças de campo?

## 8. Sem endpoint dedicado para criação/licenciamento de usuário (`Users`)

`POST`/`PATCH`/`DELETE` em `/users` retornam 404. A própria descrição
oficial da tag "System users" já deixa isso explícito: *"Provides
read-only access to system user information, allowing retrieval of a
list of all users and details for a specific user, such as their name,
login, and status."* Isso nos afeta porque o campo `PersonInCharge` de um
participante exige um `contactId` que também seja um usuário licenciado —
hoje só conseguimos resolver isso manualmente pela tela do LegalOne.
Perguntamos: **há previsão de disponibilizar escrita em `Users` para o
Brasil**, ou existe algum endpoint alternativo que não está documentado?

## 9. Sem endpoint dedicado para "Decisão"/"Arquivamento"

Confirmamos (lendo o schema completo) que não existe `POST /decisions`
nem `/closures` ou qualquer endpoint dedicado a registrar decisão ou
arquivamento — são apenas atualizações de campos já existentes do
`Lawsuit` via `PATCH`. O recurso mais próximo que a API expõe pra
histórico/andamento é a tag "Updates" (*"Manages updates or progress
records (often referred to as 'andamentos' in Brazilian Portuguese
contexts)"*), mas ela é só um registro informativo — não altera os campos
de status/resultado do processo (testamos: criar um Update vinculado ao
processo não muda `closed` nem `statusId`). Isso não é necessariamente um
problema, só confirmando entendimento: **essa é mesmo a forma oficial
recomendada** (PATCH direto nos campos), ou existe algum fluxo/endpoint
que não encontramos na especificação?

---

**Nota geral sobre os pontos 2, 3, 5 e 6:** essas são exigências de
validação que existem de fato no banco de dados/regra de negócio, mas não
aparecem na descrição pública dos campos correspondentes no schema — só
se descobrem em runtime, pela mensagem de erro. É o padrão típico de uma
documentação OpenAPI gerada automaticamente a partir do código, onde as
regras de validação internas não são transpostas pra a especificação
pública. Sugerimos, quando possível, adicionar essas dependências
(`jurisdictionId`→`stateId`+`justiceId`, faixas de
`probabilityType`/`probability`, etc.) na própria descrição do campo, e
substituir nomes de campo internos (`tipoJudAdmArbId`) pelo nome público
real nas mensagens de erro.

Ficamos à disposição para fornecer logs/exemplos de request-response de
qualquer um dos pontos acima, se ajudar a investigar.

## 10. `POST /lawsuits` bloqueado pela configuração "negociação do contrato de honorário obrigatória", sem campo na API para atendê-la

No tenant de produção do escritório, `POST /lawsuits` retorna 400 (junto
com o erro do item 11) com a mensagem: *"Não foi possível salvar a pasta de Processo
pela API, pois a configuração que torna a negociação do contrato de
honorário obrigatória está selecionada."* Pela interface web o campo é
preenchido normalmente (ex.: contrato `Hon - 0000080/001`), mas o
`LawsuitModel` da especificação **não tem nenhuma propriedade** para
isso. Testamos `negotiatingFeeContract` (que existe em `AdvisoryModel`) e
`feeContract` em `LawsuitModel`; ambos retornam *"The property ... does not
exist on type 'LegalOne.LawsuitModel'"*. **Como vincular o contrato de
honorário ao criar um processo pela API? Se não for possível, existe
alguma forma de a API ignorar essa regra, ou a única saída é o escritório
desmarcar a configuração?**

## 11. `costCenters` retorna "registro não encontrado" na criação, e não pode ser enviado

No `POST /lawsuits`, sem informar `costCenters`, a API retorna *"Não foi
encontrado o registro com o id informado no campo 'costCenters'"*. Se
enviamos `costCenters`, o erro é *"A propriedade 'costCenters' não deveria
ser informada para uma ação de criação"*. Processos existentes têm centro
de custo (ex.: "Área operacional / Trabalhista", 100%), ou seja, ele é
derivado no servidor. Testamos trocar o responsável principal por outro
advogado e o erro persiste. **Qual dado de entrada faz o servidor derivar o
centro de custo? Seria herdado do contrato de honorário (item 10)?**

(O erro análogo no campo `contrario` era nosso: o contrário principal é
obrigatório e o enviávamos como participante não principal. Corrigido.)

## 12. Campos personalizados obrigatórios (RESOLVIDO em 21/10/2026)

A criação exigia `customFields` de lista. As definições estão em
`GET /customfieldsdefinitions` (não em `/customfields`, que dá 403) e a
nossa chave tem o escopo de leitura. Só 2 campos são obrigatórios no
processo: 3668 "Datacloud configurado?" e 3674 "Você cadastrou o Centro de
Custo?" (opções em `/customfieldsdefinitions/{id}/options`). Sem pendência.

## 13. Chave sem escopo de escrita de tarefas (`POST /tasks` retorna 403)

`POST /tasks` responde 403 (*"The authenticated user do not have the
required 'scopes' to access the requested action"*), embora
`PATCH /lawsuits/{id}` funcione. O token da chave (emissor ApiGarden) lista
em `TaskScopes` apenas `Rest.TaskScopes.Tasks.Read`,
`Rest.TaskScopes.Participants.Read` e `Rest.TaskScopes.Reminders.Read`
(também só leitura em `AppointmentScopes` e `AppointmentTaskScopes`).
**Precisamos que a chave receba o escopo de escrita de tarefas
(`Rest.TaskScopes.Tasks.Write`, e os de escrita de participantes e
lembretes, se houver).**

## 14. `costCenters` também bloqueia `POST /appeals`, mesmo sem o erro do honorário

Em `POST /appeals` (com os 5 `customFields` de lista informados), o único
erro restante é o de `costCenters` ("registro não encontrado"); não há
erro de contrato de honorário. Observação: nos processos existentes o
centro de custo acompanha a natureza (Trabalhista -> "Área operacional /
Trabalhista", Cível -> "Cível", Tributária -> "Tributária"), mas enviar
`natureId` (processo) ou herdar do processo de origem (recurso) não o
preenche. **Como o servidor deriva `costCenters`?**

## 15. Pedido de resumo

1. Como informar o contrato de honorário na criação de processo (item 10).
2. Como o servidor deriva `costCenters`, em processo e recurso (itens 11 e 14).
3. Escopo de escrita de tarefas na chave (item 13).

**Nota:** a Central de Soluções do Legal One descreve "Negociação do contrato
de honorário" no cadastro de processo como um vínculo opcional por padrão
("você pode vincular o processo a um contrato de honorário já cadastrado"),
e o portal de desenvolvedores informa que a documentação "não apresenta
informação sobre os campos obrigatórios". A obrigatoriedade que enfrentamos
vem, portanto, de uma configuração do escritório que a API não consegue
atender.

---

**Situação interna (17/11/2026, não enviar ao suporte):** o suporte respondeu que a
inclusão do contrato de honorário/`costCenters` na API não tem prazo. Tratado como
"não vai acontecer": o cadastro inicial passou a ser feito pelo form interno da tela
clássica + API oficial — ver `docs/DECISAO_ARQUITETURA_HIBRIDA.md`. O escopo de
escrita de tarefas (item 13) continua pendente; tarefas seguem pelo navegador.
