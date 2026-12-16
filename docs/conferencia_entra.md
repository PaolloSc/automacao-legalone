# Registro do aplicativo no Entra para o login da página de conferência

O código (`conferencia_login.py`) está pronto e testado; falta só registrar o aplicativo no Entra (feito por quem
administra o tenant). Não use o aplicativo do robô (`AZURE_CLIENT_ID`): aquele é do robô (sem usuário); este é de login.

1. **Entra admin center → Identidade → Aplicativos → Registros de aplicativo → Novo registro.**
   - Nome: `Conferencia de peticoes C&F`.
   - Tipos de conta com suporte: **Somente este diretório organizacional** (single-tenant).
   - URI de redirecionamento, plataforma **Web**: `<CONFERENCIA_URL>/callback` (ex.: `https://<host-da-vm>/conferencia/callback`).
     Para testar no seu PC antes do deploy, acrescente também `http://127.0.0.1:8770/callback`.
2. **Certificados e segredos → Novo segredo do cliente.** Copie o **Valor** na hora (só aparece uma vez).
3. **Permissões de API:** basta o que já vem (`User.Read` delegada); não peça mais nada.
4. (Recomendado) **Aplicativos corporativos → este app → Propriedades → "Atribuição obrigatória" = Sim**, e atribua só
   as pessoas que podem usar. Sem isso, qualquer usuário do tenant entra (decisão Q11); com isso, o Entra barra os demais.
5. No `.env` do serviço (nunca no git):
   ```
   ENTRA_TENANT_ID=<ID do diretório>            # ou AZURE_TENANT_ID, que ja existe
   ENTRA_CLIENT_ID=<ID do aplicativo (cliente)>
   ENTRA_CLIENT_SECRET=<valor do segredo>
   CONFERENCIA_URL=https://<host-da-vm>/conferencia   # sem barra final
   CONFERENCIA_SESSAO_KEY=<aleatorio, 32+ caracteres>  # python -c "import secrets;print(secrets.token_urlsafe(48))"
   CONFERENCIA_FILA_URL=http://127.0.0.1:<porta da fila>  # extrator_fila.api, na mesma VM
   CONFERENCIA_FILA_KEY=<chave de PRODUTOR da fila>        # sem ela a confirmacao recusa (503): nada e' enviado
   ```
6. Dependências do serviço: `fastapi`, `uvicorn`, `requests`, `python-dotenv`, `python-docx`, `pypdf`, `PyJWT[crypto]`, `itsdangerous`.

Sem esses valores o serviço **recusa tudo** (503). `CONFERENCIA_SEM_LOGIN=1` libera só para teste local; nunca na VM.
O segredo do cliente vence (24 meses no máximo): anote a data de renovação.

O aplicativo de teste local ja' existe no Entra (redirect so' em http://127.0.0.1:8770/callback). Para a VM, acrescente o redirect
`<CONFERENCIA_URL>/callback` no mesmo aplicativo (ou crie outro) e confira se "Atribuicao obrigatoria" deve limitar quem entra.
