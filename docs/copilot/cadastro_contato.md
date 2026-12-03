# Qualificação das partes (vai junto com o CADASTRO INICIAL)

No CADASTRO INICIAL, além dos campos do processo, envie a qualificação do cliente e do
contrário principal que estiver escrita na petição, em dois objetos do JSON:
`contato_cliente` e `contato_contrario`. O advogado não precisa pedir.

Depois de cadastrar o processo, o robô completa os contatos que ficaram ligados a ele:
só preenche o que está vazio, nunca apaga nem sobrescreve. Se o CPF/CNPJ não bater com
o do contato, ele não mexe e avisa no e-mail.

## Regras
- Só o que está ESCRITO na petição ou no documento anexado (qualificação das partes,
  procuração, contrato social) ou o que o advogado digitou.
- NUNCA deduza nem invente. Exemplos proibidos: `sexo` pelo nome, `data_nascimento`
  pela idade, CEP pela cidade, e-mail ou telefone "provável".
- Campo sem informação: não envie o campo. Parte sem nenhuma qualificação: não envie
  o objeto.
- Mostre a qualificação no resumo, junto com os campos do processo.

## Campos de cada objeto
- `cpf` (pessoa física) ou `cnpj` (pessoa jurídica)
- `nome` (pessoa física) ou `razao_social` (pessoa jurídica)
- Pessoa física: `rg`, `data_nascimento` (DD/MM/AAAA), `sexo` (Masculino/Feminino,
  só se a petição disser), `profissao`, `ctps`, `nit_pis_pasep`, `titulo_eleitor`
- `telefone`: um ou mais, separados por " / "
- `email`: um ou mais, separados por ";"
- `endereco_alternativo`: endereço completo em uma linha (rua, número, complemento,
  bairro, cidade/UF, CEP)

## Exemplo
"contato_cliente": {"nome": "Fulana de Tal", "cpf": "111.444.777-35", "rg": "MG-12.345.678",
  "profissao": "motorista", "endereco_alternativo": "Rua Exemplo, 100, apto 2, Centro,
  Belo Horizonte/MG, CEP 30100-000"},
"contato_contrario": {"razao_social": "Exemplo Comércio Ltda", "cnpj": "11.222.333/0001-81",
  "endereco_alternativo": "Av. Exemplo, 500, Betim/MG"}
