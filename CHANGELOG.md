# Changelog

Todas as mudanças notáveis deste projeto são documentadas aqui.

O formato segue [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/)
e este projeto adere ao [Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [Unreleased]

### Adicionado
- Cadastro inicial híbrido (`legalone_http_cadastro.py`, flag `LEGALONE_CADASTRO_HTTP`):
  o form interno da tela clássica cria só o esqueleto do processo, com contrato de
  honorário e centro de custo (que a API oficial recusa); a API oficial completa
  capa e extras em PATCHes separados e confere a capa por GET
- Contrário sem cadastro criado pela API oficial (`/individuals` ou `/companies`),
  depois de conferir se já existe por CPF/CNPJ e por nome sem pontuação/sufixo
  societário; nome parecido bloqueia e pede o CPF/CNPJ
- `docs/DECISAO_ARQUITETURA_HIBRIDA.md`: qual canal lidera cada operação e regras de fallback
- `tests/conftest.py`: testes não dependem mais do `.env` da máquina
- Opção A: agente Copilot Studio para entrada de dados via chat (PDF/DOCX/texto)
- Opção B: webhook FastAPI com OCR (Azure Document Intelligence) + extração via Groq
- Suporte aos 5 tipos de cadastro com campos específicos (`forms_mapping.py`)
- Detecção dupla de fonte de email (Forms + Copilot) no monitor Graph API
- Documentação do agente Copilot em `docs/COPILOT_AGENTE.md`
- CI com ruff + pytest

### Alterado
- Chaves de API movidas para variáveis de ambiente (Firecrawl, DataJud)
- Lookback do monitor de emails ampliado de 30min para 120min

### Segurança
- Remoção de credenciais e dados pessoais hardcoded do código-fonte
