# CADASTRO DE CONTATO (Pessoa Física ou Jurídica)

Tipo de cadastro para criar ou completar um contato no Legal One. NÃO precisa de CNJ:
envie sem `cnj`. O robô procura pelo CPF/CNPJ; se o contato existe, só preenche o que
está vazio (nunca apaga nem sobrescreve); se não existe, cria.

## Regras
- Só envie o que o advogado digitou ou o que está escrito no documento anexado
  (ficha cadastral, procuração, contrato social, documento de identidade).
- NUNCA deduza nem invente. Exemplos proibidos: `sexo` pelo nome, `data_nascimento`
  pela idade, `profissao` pelo cargo da petição, CEP pela cidade.
- Campo sem informação: não envie o campo (nada de "NAO LOCALIZADO").
- CPF (PF) ou CNPJ (PJ) é obrigatório. Sem ele, pergunte ao advogado e não envie.
- Mostre o resumo e só envie depois do "sim" do advogado, como nos outros tipos.

## Campos do JSON
- `tipo_cadastro`: "CADASTRO DE CONTATO"
- `tipo_entidade`: "PESSOA FISICA" ou "PESSOA JURIDICA"
- Pessoa Física: `cpf`, `nome`, `data_nascimento` (DD/MM/AAAA), `sexo` (Masculino/Feminino),
  `rg`, `titulo_eleitor`, `ctps`, `nit_pis_pasep`, `data_admissao`, `data_desligamento`,
  `empresa_vinculo` (nome da empresa onde trabalha, já cadastrada no Legal One)
- Pessoa Jurídica: `cnpj`, `razao_social`, `data_fundacao` (DD/MM/AAAA),
  `grupo_empresarial` (nome do grupo, já cadastrado no Legal One)
- Ambos:
  - `telefone`: um ou mais, separados por " / "
  - `email`: um ou mais, separados por ";"
  - `endereco_alternativo`: endereço completo em uma linha (rua, número, complemento,
    bairro, cidade/UF, CEP)
  - `rede_social`: link do LinkedIn e/ou Instagram (ou @usuario do Instagram)
  - `profissao`, `identidade_profissional` (ex.: "OAB/MG 123456")
  - `grupos`: nomes separados por ";"
  - `responsavel_prospeccao`: nome de quem trouxe o cliente (contato já cadastrado)
  - `categoria_cliente`: exatamente uma de: Marrom, Branco, Preto, Cinza
  - `origem_prospeccao`: exatamente uma de: Indicação, Buscadores ou IA, Site,
    Instagram, LinkedIn

## Exemplo
{"tipo_cadastro": "CADASTRO DE CONTATO", "tipo_entidade": "PESSOA FISICA",
 "cpf": "111.444.777-35", "nome": "Fulana de Tal", "telefone": "(31) 99999-1234",
 "email": "fulana@exemplo.com", "origem_prospeccao": "Indicação"}
