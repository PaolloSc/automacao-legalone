# Modelos de recurso no Legal One (base de referência)

Lidos em 10/12/2026 pela API (`GET /Appeals`, só leitura) de dois recursos reais
cadastrados à mão: `Proc - 0000403/001` (trabalhista) e `Proc - 0000392/001` (cível).
Partes, CNJ e valores foram trocados por placeholders: este repositório é público.
A correspondência com os campos do Extrator é inferência, não foi conferida no código.

## O que os modelos mostram

- **Recurso é um registro próprio** (`Appeals`), com pasta `Proc - NNNNNNN/001`, ligado ao
  processo de origem (`relatedLitigationType = Lawsuit`, `relatedLitigationId`). A pasta do
  recurso é a do processo de origem + `/001`. Isso vale **também no trabalhista**.
- O recurso fica no **mesmo tribunal** do processo de origem e **um grau acima**
  (1º Grau → 2º Grau).
- **Não verificado:** custom fields e participantes do recurso (a consulta com `$expand` falhou e
  só os campos básicos foram lidos). A origem tem os custom fields 3650…3766 e os participantes.

## Modelo A — trabalhista (`Proc - 0000403/001`)

| Campo da API | Valor no modelo | Campo do Extrator (RECURSO, provável) |
|---|---|---|
| `identifierNumber` | `NNNNNNN-NN.AAAA.5.03.0002` (CNJ do recurso, igual ao da origem) | `cnj` |
| `type` | Judicial | — |
| `statusId` | 1 = Ativo | — |
| `distributionDate` | data de distribuição do recurso | `data_distribuicao` |
| `actionTypeId` | 115 = Recurso de Revista | `tipo_classe_recurso` |
| `courtId` | 172 = TRT da 3ª Região | `orgao` |
| `justiceId` | 15 = Justiça do Trabalho | (da origem) |
| `levelId` | 92 = 2º Grau (a origem está em 91 = 1º Grau) | — |
| `stateId` | 11 (MG) | `uf` |
| `cityId` / `jurisdictionId` | vazios | `cidade` / `comarca` |
| `courtPanel` / `courtPanelNumber` | vazios | `numero_turma` |
| `contingency` | Active | `contingencia` |
| `probabilityType` | Success | `probabilidade` |
| `probability` | Possível | `grau_probabilidade` |
| `risk` | Médio | `risco` |
| `resultType` / `result` / `resultReason` | Sentença / Êxito Parcial / Provas produzidas | `tipo_resultado` / `resultado` / `motivo_resultado` |
| `amountOfLawyersFee` | valor em BRL | `valor_honorarios` |
| `responsibleOfficeId` | 1 | — |

Origem: natureza 6 = Trabalhista, fase 13 = Arquivado, procedimento Ordinário, `monetaryAmount` BRL.

## Modelo B — cível (`Proc - 0000392/001`)

| Campo da API | Valor no modelo | Campo do Extrator (RECURSO, provável) |
|---|---|---|
| `identifierNumber` | `NNNNNNN-NN.AAAA.8.13.0000` (CNJ do recurso) | `cnj` |
| `oldNumber` | número antigo do TJMG (`1.0000.AA.NNNNNN-N/001`) | — (vem do CNJ antigo) |
| `statusId` | 4 = Arquivado | — |
| `distributionDate` | data de distribuição do recurso | `data_distribuicao` |
| `actionTypeId` | 29 = Agravo de instrumento | `tipo_classe_recurso` |
| `courtId` | 170 = TJMG | `orgao` |
| `justiceId` | 13 = Justiça Estadual | (da origem) |
| `levelId` | 80 = 2º Grau (a origem está em 79 = 1º Grau) | — |
| `stateId` / `cityId` | 11 / 1411 (Belo Horizonte) | `uf` / `cidade` |
| `jurisdictionId` | 1753 (Belo Horizonte) | `comarca` |
| `courtPanel` | Câmara Cível (id 37) | `orgao` (órgão julgador) |
| `courtPanelNumber` / `courtPanelNumberText` | 12 / "12" | `numero_turma` |
| previsão e resultado | **todos vazios** (`contingency`, `probability`, `risk`, `result*`) | — |
| `amountOfLawyersFee` | vazio | — |

Origem: natureza 2 = Cível, fase 13 = Arquivado, procedimento Ordinário, `monetaryAmount` BRL
(valor da causa); tem partes extras além de cliente/contrário.

## Diferenças que importam para o robô

| | Trabalhista | Cível |
|---|---|---|
| Número do recurso | CNJ igual ao da origem, sem número antigo | CNJ + número antigo do TJMG |
| Local | só tribunal e estado | cidade, comarca, órgão julgador e nº da câmara |
| Previsão e resultado | preenchidos (contingência, risco, resultado) | em branco |
| Honorários do advogado | preenchidos | em branco |

## Situação do robô frente aos modelos (10/12/2026)

- Os dois tipos criam o registro de recurso `/001`: `RECURSO` (trabalhista) e `RECURSO_CIVEL`.
  Primeiro pelo form interno + API (`cadastrar_recurso_http`); só se isso falhar **antes** de
  gravar, pelo navegador ("Novo recurso" na pasta de origem).
- Sem `vinculo`, a origem é o próprio `cnj` e o número do recurso é o mesmo CNJ (modelo A).
- Recurso que já existe **bloqueia** (não cai no navegador, que duplicaria).
- Envio incerto é conferido em `Appeals`, não em `Lawsuits`: no trabalhista o CNJ é o mesmo da
  origem e a consulta por processo acharia a origem e daria "OK" sem recurso.
- Ainda exige o processo de origem cadastrado; se não existir, o robô falha antes de gravar.
- Não verificado ao vivo: se o "Novo recurso" herda previsão/resultado/honorários da origem
  (no modelo A os valores do recurso são iguais aos da origem). O `_fluxo_recurso` antigo, que
  alterava o processo, continua no código mas não é mais chamado.
