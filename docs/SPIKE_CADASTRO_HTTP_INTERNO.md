# Spike: cadastro de processo pelas chamadas HTTP internas da tela (23/10/2026)

Objetivo: cadastrar processo sem o robô de navegador e sem os bloqueios da API
oficial (contrato de honorário sem campo, `costCenters` impossível de enviar).

## Resultado

A tela clássica `/processos/processos/create` salva com **um POST de formulário
comum**, que dá para repetir por HTTP com os cookies da sessão:

- `POST https://carvalhofurtadoadv.novajus.com.br/processos/Processos/Edit`
- `Content-Type: application/x-www-form-urlencoded`
- **Sem token antifalsificação** (`__RequestVerificationToken` não existe no form).
- ~312 pares chave/valor; a maioria são hidden com o default da página.

Os dois bloqueios da API oficial viram campos simples:

| Bloqueio na API oficial | Campo no form | De onde vem o id |
|---|---|---|
| Contrato de honorário | `NegociacaoContratoHonorarioId` (+ `...Text`) | `GET /contratos/Negociacoes/LookupNegociacoesGrid?term=<hon>&pageSize=10` |
| `costCenters` | `Areas[<guid>].AreaId` + `Areas[<guid>].PercentualRateioHidden=100` | `GET /config/areas/LookupTreeAreaClassificacaoFinanceiro?enableSelectSintetica=True` |

O lookup de negociações devolve todos os contratos (724) com `ContratanteId`, ou
seja, dá para escolher o contrato pelo cliente.

**Ids são de espaços diferentes para o contrato**: `Hon - 0000080/001` é `92` no
form e `1064` em `/services` da API oficial. Para contatos, os ids são os mesmos
(BQI = 139, União Federal = 4426), então o resolver atual serve.

Ids conhecidos: natureza Tributária = 7, área Tributária = 15, área Trabalhista = 12,
área Cível = 6; campos personalizados 3668 (`.Id` = 7) e 3674 (`.Id` = 11).

## Campos que a tela envia preenchidos (exemplo capturado, envio abortado)

```
NumeroCNJ=0004647-90.2017.4.01.3811   StatusId=1   Pasta=Proc - 0007435 (pré-numerada pela tela)
Cliente.EnvolvidoId=139               Contrario.EnvolvidoId=4426
Responsavel.EnvolvidoId=28576         Responsavel.PosicaoEnvolvidoId=6
DataDistribuicao=23/10/2026           TipoAcaoId=15   NaturezaId=7
EscritorioOrigemId=1                  EscritorioResponsavelId=1
NegociacaoContratoHonorarioId=92
Areas.Index=<guid>  Areas[<guid>].AreaId=15  Areas[<guid>].PercentualRateioHidden=100
DatacloudConfigurado_ProcessoEntitySchema_p3668_o.Id=7
VoceCadastrouOCentroDeCusto_ProcessoEntitySchema_p3674_o.Id=11
+ ~200 hidden com o default da página (IsRequired..., PaisId=31, etc.)
```

As coleções (`Areas`, `Assuntos`, `ContatosSiteAdvogado`) usam o padrão ASP.NET
MVC `Colecao.Index=<guid>` + `Colecao[<guid>].Campo`.

## Sessão

Login é SSO Thomson Reuters (auth0, e-mail + senha, sem 2FA nesta conta). O fluxo
que funcionou: Playwright headless faz o login uma vez, e os cookies da sessão
servem para as chamadas HTTP. A interface nova (`firm.legalone.com.br`) usa outra
API interna (`legalone-prod-webapp-eastus2-api.azure-api.net/prod/api/internal/...`),
não usada aqui.

## Riscos

- Não é API oficial: quebra se a Thomson Reuters mudar o form; pode contrariar os termos de uso.
- Depende de sessão de usuário (expira; precisa relogar).
- ~~Ainda falta um POST real~~ **Validado em 17/11/2026** (ver abaixo).

## POST real (17/11/2026)

`cadastrar_processo_http` criou o processo **id 9165, Proc - 0007452**
(CNJ 1105840-62.2026.8.13.0024, Claro S.A. x Bruno Drumond Martins, Cível,
Indenizatória, resp. Gabriel Siqueira). Teste com o contrato genérico
`Hon - 0000080/001` (contratante "Pro bono"), autorizado pelo usuário; a
conferência de dono do contrato foi pulada só no script de teste.

Conferido depois:
- API `GET Lawsuits/9165`: 1 processo com o CNJ, natureza 2, tipo 17, status 1,
  cliente 89 (Réu), contrário 32121 (Autor), responsável 20, campos 3668/3674 = Sim,
  **`costCenters` = "Área operacional / Cível" 100%** (o que a API recusava).
- Tela `details/9165`: contrato **Hon - 0000080/001** vinculado (a API não expõe esse campo).

**Processo 9165 apagado em 17/11/2026** (era teste; a Claro ainda não tem contrato de
honorário no Legal One). O contato do contrário (Bruno Drumond Martins, 32121) foi mantido
para o cadastro real.

Achado: `POST /individuals` funciona com a chave atual; exige `identificationNumber`
(CPF) **ou** `reason`. O contrário (id 32121) foi criado assim, com `reason`.

## Esqueleto pelo form + resto pela API (testado ao vivo 17/11/2026)

O form passou a enviar só os campos com `*` da tela + contrato + centro de custo;
título, tipo de ação, data de distribuição, valor e pedidos vão por `PATCH` da API
oficial (capa e extras em PATCHes separados) e a capa é conferida por GET.

Teste real com CNJ fictício `9999917-88.2026.8.13.0024` (processo 9166, apagado no fim):

| Teste | Resultado |
|---|---|
| Contrato de outro contratante, sem bypass | bloqueado, nada postado |
| Cadastro | criado; API leu título, tipo 17, natureza 2, distribuição 01/10/2026, valor 1.234,56, participantes, centro de custo Cível 100%; tela mostra `Hon - 0000080/001`; nenhum aviso de conferência |
| Reenvio do mesmo CNJ | "Processo ja existe", 1 processo só |
| Limpeza | `DELETE Lawsuits/9166` → 204, CNJ não existe mais |

Sem título no form a tela aceita (o título não é obrigatório) e o PATCH grava em seguida.
Sem `DataDistribuicao` o form grava a data do dia; o PATCH sobrescreve quando o Forms traz a data.

## Contrário sem cadastro criado pela API oficial (testado ao vivo 17/11/2026)

Antes, contrário não encontrado nos contatos fazia o cadastro cair no robô. Agora,
depois de passar pela duplicidade e pelo contrato (caso bloqueado não deixa contato
órfão), o contrário é criado por `POST /individuals` ou `POST /companies`: com
CPF/CNPJ formatado quando o Forms traz, senão com `reason`. Sem documento, a empresa
é reconhecida pelo nome (Ltda, S.A., S/A, Banco, União, Fazenda...); "Sá" (sobrenome)
não conta. O id entra no cache do resolver para o próximo processo não duplicar o contato.

| Caso (CNJ fictício) | Resultado |
|---|---|
| Pessoa física, sem CPF | `Individuals` 32122 criado, processo 9167 com o contrário como Autor |
| Empresa "… Ltda", sem CNPJ | `Companies` 32123 criado, processo 9168 com o contrário como Autor |
| Limpeza | processos e contatos apagados pela API (204), nada restou |

### Conferência antes de criar (17/11/2026)

A busca da API ignora caixa e acento, mas **não pontuação** ("Claro S/A" não acha
"Claro S.A."). Por isso `procurar_contato` busca por CPF/CNPJ formatado e depois
pelas palavras do nome, comparando aqui sem pontuação e sem sufixo societário.
Um igual: reaproveita. Parecido mas não igual (ex.: "Bruno Martins" x "Bruno
Drumond Martins"): bloqueia e pede o CPF/CNPJ no Forms. Homônimo com outro
documento: outra pessoa, cria.

Teste real (CNJ fictício `9999920-43.2026.8.13.0024`, processo 9169 apagado):
contrário "BRUNO DRUMOND MARTINS." reaproveitou o contato 32121; continuou
existindo um único "Bruno Drumond Martins".

## Tarefa ("agendamento") com etapas (testado ao vivo 17/11/2026)

A API oficial **não cria** tarefa nem compromisso: `POST /tasks` e `POST /appointments`
dão 403 (a chave só tem escopo de leitura em `TaskScopes`/`AppointmentScopes`), e
`DELETE /tasks/{id}` também dá 403. Leitura funciona (`GET Tasks`, `Tasks/{id}/Relationships`).

Pela tela clássica funciona: `/processos/tarefas/CreateFromProcesso/{processoId}` já abre com
tipo **Diversos**, status **Pendente**, vínculo ao processo e o usuário logado como
solicitante/responsável/executante. As etapas ficam em **Gerenciar etapas**
(`window.modules.agenda.managerStepsSidebar.loadManagerStepsSidebar`, botão `#add_step`, até 15),
coleção `Steps.Index=<guid>` + `Steps[<guid>].Description / TypeId (tipo_4) / DeadlineCount /
DeadlineOperation / DeadlineType / ExpectedCompletionDate / Deadline / ResponsableId`.
O responsável de cada etapa vem do **responsável do processo**. O form posta em
`/processos/tarefas/Edit`; o envio foi feito com `form.requestSubmit(botão "Salvar e fechar")`.

Resultado (processo de teste 9173): **cada etapa vira uma tarefa própria** vinculada ao processo:

| id | descrição | data |
|---|---|---|
| 90283 | tarefa principal | 17/11 → 22/11 |
| 90284 | etapa 1 (3 dias antes da conclusão) | 19/11 |
| 90285 | etapa 2 (1 dia antes da conclusão) | 21/11 |

Limpeza: excluídas pela tela (`/agenda/tarefas/details/{id}` → "Excluir tarefa" → confirmar,
que navega para `/agenda/tarefas/Delete/{id}`), etapas antes da principal; depois
`DELETE Lawsuits/9173` (204).

Pegadinha: o banner de novidades da Thomson Reuters (**Pendo**, `#pendo-base`) cobre o rodapé e
bloqueia o clique em "Salvar" (timeout de 90 s). Remover os elementos `#pendo-base`/`._pendo-step-container`
antes de clicar, ou submeter o form por JS.

### Validação do `criar_tarefa_http` na sessão headless — 26/11/2026

No processo **9006** (`0001666-68.2012.5.03.0111`), um único POST criou a tarefa temporária **90666** e as duas etapas abaixo. O envio retornou **HTTP 200** e `criar_tarefa_http` retornou `OK`. A conferência independente foi feita na API oficial (`Tasks/{id}` com `steps,participants` e `Tasks/{id}/Relationships`).

| Registro | Envolvimento verificado | Conclusão | Prazo fatal |
|---|---|---|---|
| 90666 — principal | Só Paollo Sanchez (solicitante) e Maria Karolyne Moraes Malard (responsável/executante) | 28/11/2026 | — |
| 90667 — Revisar cadastro | Maria Karolyne Moraes Malard como responsável | 28/11/2026 | 28/11/2026 |
| 90668 — Ciência | Paollo Sanchez como responsável, **só neste teste** | 28/11/2026 | 28/11/2026 |

Regra confirmada pelo escritório: **dois dias corridos** a partir do cadastro para a conclusão das duas etapas, com **prazo fatal na mesma data**. Neste teste a API devolveu `23:59:59` para a conclusão das etapas e `00:00:00` para o prazo fatal (UTC−03:00). Para confirmar o responsável, ler os participantes da **tarefa filha**: o `responsibleId` resumido em `steps` veio nulo mesmo com o responsável corretamente gravado.

Limpeza: excluídas 90667 e 90668 antes de 90666. Para cada ID, a API retornou `404` na leitura individual e coleção vazia no filtro pelo ID. A marca da tarefa desapareceu da tela e da API; o processo 9006 continuou acessível.

**Proteção contra duplicação:** `HTTP 200` não significa que o formulário foi recusado. Se a tarefa ainda não aparecer na lista após o POST, `criar_tarefa_http` devolve `INCERTO`. Mensagens de validação, quando presentes, ficam no diagnóstico para conferência manual; não autorizam outro envio. O navegador antigo só pode assumir se o HTTP falhou antes do POST. Essa decisão foi testada localmente, sem outra gravação real.
