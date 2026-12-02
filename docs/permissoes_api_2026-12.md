# Permissões de escrita da chave da API Legal One — teste de 02/12/2026

Ambiente: o Legal One real do escritório, com a chave do escritório. Base `https://api.thomsonreuters.com/legalone/v1/api/rest`.
Todo registro criado tinha `[TESTE-2026-12-02-DELETAR]` no nome. Todos foram apagados, e um GET depois confirmou (404).
Nenhum processo, cliente ou pagamento real foi tocado. Nenhum PATCH `realized`.

## Resultado

| Endpoint | Método | HTTP | Criado e apagado? | Observação |
|---|---|---|---|---|
| `/tasks` | POST | **201** | sim (id 90965; DELETE 204, GET 404) | **O 403 antigo acabou.** Corpo: description, typeId 4 (Diversos), status 0, start/endDateTime, 1 participante usuário ativo (usado "Support", id 12). |
| `/tasks/{id}` | PATCH | 204 | — | alterou `notes` |
| `/tasks/{id}` | DELETE | 204 | — | GET depois = 404 |
| `/tasks/{id}/relationships` | POST | 201 | sim (id 64511; DELETE 204, lista vazia) | vínculo `linkType: Contact` com o contato de teste. Vínculo com processo (`Litigation`) não testado, para não tocar processo real. |
| `/tasks/{id}/participants` | POST | 400 (validação) | não criado | Passa da permissão (sem 403). Só aceita **usuário ativo**. Não incluí pessoa real, para não notificar ninguém. |
| `/tasks/{id}/participants/{pid}` | DELETE | 404 | — | Respondeu "não encontrado" para um participante que existia: a exclusão avulsa parece não existir. A tarefa foi apagada inteira. |
| `/tasks/{id}/customfields` | GET | 200 | — | O escritório não tem campo personalizado de tarefa (lista vazia). Escrita não testável. |
| `/tasks/{id}/steps`, `/stages` | GET | 404 | — | **Etapas não existem na API oficial.** "Gerenciar etapas" continua só pelo formulário interno (ver memória legalone_tarefas_etapas). |
| `/appointments` (compromisso) | POST | **201** | sim (id 90966; DELETE 204, GET 404) | mesmo corpo da tarefa |
| `/updates` (andamento) | POST | **201** | sim (id 10652075; DELETE 204, GET 404) | typeId 3 (Andamento), vínculo com o contato de teste |
| `/individuals` (contato) | POST | **201** | sim (id 33401; DELETE 204, GET 404) | Exige `identificationNumber` ou `reason` ("Não definido"). `countryId` é recusado (precisa de licença de tradução). As imagens diziam "Contatos" só leitura, mas criar e apagar funcionou. |
| `/individuals/{id}` | PATCH | 204 | — | alterou `notes` |
| `/individuals/{id}/emails` | POST | **201** | sim (DELETE 204) | exige `typeId` (`GET /contactemailtypes`: 1 Particular, 2 Comercial) e um e-mail com `isBillingEmail` e `isInvoicingEmail` true |
| `/individuals/{id}/phones` | POST | **201** | sim (DELETE 204) | exige `typeId` (`GET /contactphonetypes`: 1 Residencial, 2 Comercial, 3 Celular, 4 Fax) |
| `/individuals/{id}/addresses` | POST | **201** | sim (DELETE 204) | exige `type` em português ("Comercial"), `cityId` (`GET /cities?$filter=name eq '...'`), e endereço com `isBillingAddress` e `isInvoicingAddress` true |
| `/individuals/{id}/customfields/{cfid}` | PATCH | 204 | apagado junto com o contato | Os campos personalizados nascem vazios com o contato; POST dá "valor duplicado". Preencher = PATCH no item existente. |
| `/lawsuits` | POST | 400 | não criado | **Recusa conhecida continua**: "configuração que torna a negociação do contrato de honorário obrigatória está selecionada". Também pede `costCenters` e `contrario`. Corpo fictício (cliente = contato de teste). |
| `/appeals` | POST | 400 | não criado | Exige `relatedLitigationType`/`relatedLitigationId` (um processo real) e `costCenters`. Parei aqui para não vincular a processo real. |

## Não testado (de propósito)

- Documentos: precisam de upload e de vínculo.
- Envolvidos, gastos e garantias de recurso: precisam de um recurso real.
- Serviços.
- Financeiro: solicitações. Risco de mexer em conta (ver memória legalone_patch_realized_apaga_conta).

## Consequência para o robô

A tarefa pós-cadastro já pode ser criada pela API oficial (`POST /tasks` + `POST /tasks/{id}/relationships` com `Litigation`).
O que falta é a divisão em etapas por pessoa ("Revisar cadastro" → Maria Karolyne, "Ciência" → advogado). Isso não existe na API.
Dois caminhos:
- uma tarefa por pessoa, pela API, cada uma com o seu responsável;
- ou continuar usando o formulário interno só para as etapas.
