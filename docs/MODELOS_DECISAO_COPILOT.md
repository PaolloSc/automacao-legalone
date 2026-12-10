# Modelos de DECISOES para o agente Copilot

Base: duas respostas reais do Forms (extinto) de 10/12/2026, uma trabalhista e uma cível.
Nomes, CNJ e valores foram trocados (este repositório é público). A estrutura, as opções
marcadas e os formatos são os reais. Os mesmos payloads estão em
`tests/fixtures/copilot_payloads.py` (`DECISAO_TRABALHISTA_MODELO`, `DECISAO_CIVEL_MODELO`)
e passam pelo pipeline em `tests/test_modelos_decisao.py`.

O que o robô faz com uma decisão está em `legalone_cadastro.py` (`_fluxo_decisao`): abre o
processo existente, põe a fase **Decisória**, grava situação/valores dos pedidos, o painel de
resultado e a ficha de honorários. Contrato de honorário não existe em decisão.

## Modelo A — trabalhista

Texto para colar no chat de teste do Studio:

```
Tipo DECISOES. CNJ 0001234-56.2022.5.03.0007, cliente Cliente Exemplo S/A,
contrario Fulana de Tal, instancia TST, fase Recursal, situacao do pedido Indeferido,
valor total deferido 0, valor por pedido "todos os pedidos - 0", motivo Precedentes
jurisprudenciais, valor do acordo/condenacao 0, honorarios 0, custas 0, custas Sem posicao,
tipo de resultado Acordao, resultado Exito total, motivo do resultado Precedentes
jurisprudenciais, data do resultado 03/12/2026, data da sentenca 24/04/2023,
honorarios sucumbenciais Nao (Reclamante beneficiario da Justica Gratuita), honorarios
contratuais de exito Nao (Sem previsao contratual), contingencia Passiva, probabilidade
Perda, faixa Remota, risco Baixo, houve interposicao de recurso Nao.
```

Payload esperado: `DECISAO_TRABALHISTA_MODELO` (campos obrigatórios do trabalhista todos
preenchidos; `terceirizacao_*`, `pejotizacao` e `parte_recorrente` vazios, o que é válido).

## Modelo B — cível

```
Tipo DECISOES. CNJ 0001234-56.2024.8.13.0001, cliente Cliente Exemplo Ltda,
contrario Beltrano de Tal, instancia Procon, situacao do pedido Acordo, motivo Acordo,
valor do acordo "Total de R$ 1.000,00 (mil reais), a ser paga em 4 parcelas mensais de
R$ 250,00, com vencimento todo dia 25", custas Sem posicao, tipo de resultado Acordo,
motivo do resultado Acordo, data do resultado 23/03/2026.
```

Payload esperado: `DECISAO_CIVEL_MODELO`. No cível quase tudo é opcional; o modelo real deixou em
branco valor deferido, honorários, custas (valor), resultado, data da sentença, as duas
cobranças de honorários, previsão (contingência/probabilidade/faixa/risco), vínculo e observações.

## Diferenças entre os dois

| | Trabalhista | Cível |
|---|---|---|
| `fase` | obrigatória (modelo: Recursal) | não existe |
| Valor deferido | `valor_total_deferido` + `valor_deferido_por_pedido` | `valor_deferido` |
| Honorários (sucumbência e êxito) | obrigatórios no Forms, com justificativa | opcionais |
| Previsão (contingência, probabilidade, faixa, risco) | obrigatória no Forms | opcional |
| `houve_interposicao_recurso`, `parte_recorrente` | existem | não existem |
| `vinculo`, `tipo_vinculo`, `observacoes` | não existem | existem |
| `motivo`: últimas opções | Empresa / RCTE | réu / autor |

O valor do acordo pode vir como **texto descritivo** com parcelas (modelo B). O pipeline aceita
o texto e o agente deve preservá-lo, sem converter nem somar. **Não verifiquei** como o
preenchimento da tela do Legal One interpreta um valor escrito assim.

## O que o Forms real tem e o `forms_mapping*.py` não tem

Conferido nas imagens dos dois PDFs. O agente e o robô precisam aceitar estas opções:

- **Instância (cível):** existe **Procon** (o mapping só tem 1ª instância, 2ª instância, Outra).
  Foi a opção marcada no modelo B.
- **Motivo (cível):** existe **Acordo** (o mapping não tem). Marcada no modelo B.
- **Motivo (trabalhista):** o Forms tem também *Acordo a pedido do cliente*, *Denegado seguimento
  ao recurso de revista* e *Nulidade da decisão*; o mapping só lista oito opções, sem essas três.
- **Cível, antes do tipo:** o Forms pergunta *Pessoa jurídica / Pessoa física / Processo*, e o tipo
  *Arquivamento* é único (sem completo/simples) e há *Incidente*.

Não alterei o `forms_mapping*.py`. *Procon* e *Acordo* (cível) passaram pelo pipeline simulado; as
três opções novas do motivo trabalhista **não foram testadas**. Fica registrado para ajustar o
prompt do agente.

## Armadilha real: CNJ com 19 dígitos

O Forms cível aceitou um CNJ com **19** dígitos (faltava um). O robô recusa ("CNJ inválido ou
ausente… esperado 20 dígitos") e não cadastra nada (`test_cnj_com_19_digitos_e_recusado…`). O agente
deve conferir os 20 dígitos antes de enviar e pedir o número de novo ao advogado.

## Como o robô classifica (importante)

Para e-mails do Copilot o assunto é sempre o mesmo, então a natureza é detectada como
**trabalhista** (`[FORMS] Natureza detectada pelo assunto: Trabalhista`), inclusive para processo
cível. Para decisão isso não muda nada (um fluxo só). Para recurso, desde 10/12/2026 os dois
caminham para o mesmo fluxo de "Novo recurso" (ver `MODELOS_RECURSO.md`).
