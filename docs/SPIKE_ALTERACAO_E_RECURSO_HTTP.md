# Spike somente leitura: Form HTTP interno para Alteração (Decisão/Arquivamento) e Novo Recurso (03/12/2026)

## Objetivo
Verificar se o mesmo padrão do cadastro inicial (`legalone_http_cadastro.py` — abrir form clássico com cookies da sessão headless, sobrescrever campos, serializar com `FormData` e fazer `POST` `application/x-www-form-urlencoded`, conferindo pela API oficial) cobre:

1. **Alteração de processo (Decisão completa e Arquivamento com `Encerrado`)** — onde a API oficial é parcial (`closed` rejeitado em `PATCH`, `resultReason` e justificativas de honorários fora do `PATCH` básico).
2. **Novo recurso na pasta (`RECURSO_CIVEL`)** — onde a API oficial `POST /appeals` é bloqueada por `costCenters`.

Nenhuma escrita foi feita neste spike (somente `GET` no processo `9006`).

---

## Achado 1 — Alteração de processo (`/processos/Processos/Edit/{id}`)
- **Formulário:** `form#lawsuit-edit-form` → `POST /processos/Processos/Edit/{id}` (HTTP 200 no `GET`, sem anti-forgery token, 247 inputs padrão + 14 custom fields).
- **Arquivamento completo (cobre o que a API bloqueia):**
  - `IsEncerrado` (checkbox `true` + hidden `false`) — grava **Encerrado = Sim** (a API oficial rejeita `closed` em `PATCH`).
  - `DataEncerramento`, `DataBaixa`, `MotivoEncerramento`.
  - Status via lookup `/config/StatusProcesso/LookupStatus`.
- **Decisão completa (cobre todos os campos sem depender de IDs minerados):**
  - Datas: `DataResultado`, `DataSentenca`.
  - Valores: `ValorAcordoCondenacao.Value`, `ValorHonorarios.Value`.
  - Lookups ao vivo da tela (mesmo padrão `pageIndex=1&pageSize=N` + `X-Requested-With: XMLHttpRequest`):
    - `/config/TipoResultado/LookupTipoResultado`
    - `/config/Resultados/LookupResultado`
    - `/config/ReasonForResult/LookupReasonForResult` *(resolve `motivo_resultado`, sem catálogo na API)*
    - `/config/Riscos/LookupRisco`
    - `/config/FaseProcesso/LookupFase`
    - `/config/Probabilidades/LookupProbabilidade`
  - Justificativas de não cobrança de honorários (campos personalizados do processo):
    - `JustifiqueANaoCobrancaDeHonorariosSucumbenciais_ProcessoEntitySchema_p3665_o{id}`
    - `JustifiqueANaoCobrancaDeHonorariosContratuaisDeExito_ProcessoEntitySchema_p3667_o{id}`
- **Obrigatórios do tenant no Edit:** `DatacloudConfigurado_ProcessoEntitySchema_p3668_o{id}` e `VoceCadastrouOCentroDeCusto_ProcessoEntitySchema_p3674_o{id}` (já vêm preenchidos em processos existentes).

---

## Achado 2 — Novo Recurso (`/processos/recursos/create?MatterLinkId={id}&MatterId={id}`)
- **Descoberta do link real:** no `Details` do processo `9006`, o botão "Novo recurso" aponta para `/processos/recursos/create?MatterLinkId=9006&MatterId=9006` (HTTP 200).
- **Formulário:** `form#appeal-edit-form` → `POST /processos/Recursos/Edit` (182 inputs padrão + 14 custom fields, sem anti-forgery token).
- **Pré-preenchimento herdado do processo de origem:** `VinculoTipoId=0` (`Processo`), `NaturezaId`, `Cliente`, `Contrario`, `Responsavel` e `Pasta`.
- **Centro de custo (desbloqueia o erro de `costCenters` da API):** mesma coleção `Areas[<guid>].AreaId` + `Areas[<guid>].PercentualRateio` do cadastro inicial.
- **Campos do recurso:** `NumeroCNJ`, `TipoJudAdmArbId` (Judicial/Adm/Arbitral), `DataDistribuicao`, `NumeroVaraTurma`, `ValorAcordoCondenacao.Value`, `ValorHonorarios.Value`, `ContingenciaTipoId`, `ProbabilidadeTipoId` e os 2 obrigatórios (`DatacloudConfigurado_ProcessoEntitySchema_p3668_o`, `VoceCadastrouOCentroDeCusto_ProcessoEntitySchema_p3674_o`).
- **Lookups do recurso:**
  - Tipo de recurso/classe: `/config/AcoesRecursosIncidentesProcesso/LookupTipoAcaoRecInc?idTipo=1` *(atenção: `idTipo=1` para recurso; `idTipo=0` é processo)*.
  - Título: `/config/ModelosTitulo/LookupModeloTitulo?onlyRecurso=True`.
  - Posição: `/config/Posicao/EditModal?idTipo=1&idSituacao=0|1`.
  - Justiça/Instância/Foro/Cidade/UF/Vara-Turma: mesmos lookups de `/config/...`.

---

## Proposta de decisão (antes de codar)

| Operação | 1º canal | 2º canal | Conferência (sempre API GET) |
|---|---|---|---|
| **Arquivamento** (`ARQUIVAMENTO`) | Form HTTP `/processos/Processos/Edit/{id}` (marca `IsEncerrado`, datas, status e motivo) | Navegador | `GET /Lawsuits/{id}` confirma `closed == True`, `closingDate` e `statusId` |
| **Decisão** (`DECISAO`) | API `PATCH` se `cobertura_api_decisao == True`; senão Form HTTP `/processos/Processos/Edit/{id}` | Navegador | `GET /Lawsuits/{id}` confirma resultado, datas e valores |
| **Novo Recurso Cível** (`RECURSO_CIVEL`) | Form HTTP `/processos/recursos/create?MatterLinkId={id}&MatterId={id}` → `POST /processos/Recursos/Edit` | Navegador | `GET /Appeals?$filter=relatedLitigationId eq {id}` confirma criação (retry/backoff; anti-duplicata via `INCERTO`) |

### Regras de segurança
- **Alteração (decisão/arquivamento)** é idempotente: carrega o form já preenchido do processo, altera **apenas** os campos do pedido (sem zerar o restante), posta e confere via `GET /Lawsuits/{id}`.
- **Novo recurso** não é idempotente: verifica antes via `GET /Appeals` se já existe recurso com mesmo CNJ/vínculo; se o `POST` ficar sem confirmação na API, devolve `EstadoCanal.INCERTO` (nunca cai no navegador sem reconciliar).

### Ordem sugerida de implementação
1. **Arquivamento HTTP** (`arquivar_processo_http`): escopo menor, idempotente e elimina o maior gargalo atual (`IsEncerrado`).
2. **Decisão HTTP** (`registrar_decisao_http`): cobre `motivo_resultado`, justificativas de honorários e lookups ao vivo quando `cobertura_api_decisao` der `False`.
3. **Novo Recurso HTTP** (`cadastrar_recurso_http`): cria o recurso vinculado com `Areas` e confere em `GET /Appeals`, com dedupe + reconciliação de `INCERTO`.
4. **Validação ao vivo controlada:** 1 teste em processo fictício `[TESTE-DELETAR]` (cria → testa decisão/recurso/arquivamento → apaga recurso e processo via `DELETE` da API).
