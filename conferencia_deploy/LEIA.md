# Deploy da página de conferência (VM Oracle, ao lado da fila do Extrator)

Nada aqui liga sozinho: o `instalar.sh` só instala; ligar e abrir no Caddy são passos separados.

1. **Entra (admin):** no app "Conferencia de peticoes C&F" acrescentar o redirect Web
   `https://163-176-156-169.sslip.io/conferencia/callback` (manter o de 127.0.0.1). Rever "Atribuição obrigatória".
2. **Copiar o pacote** (do PC, na pasta do repo):
   `tar cf pkg.tar conferencia_peticao.py conferencia_login.py claude_brain.py equipe.py evidencia_campos.py jurimetria_datajud.py jurimetria_risco.py pedidos_catalogo.py peticao_arquivo.py catalogo_pedidos_trabalhista.json prompts docs/jurimetria`
   e `scp` dele + `conferencia_deploy/*` para a VM; na VM: `mkdir -p /tmp/conferencia_pkg/app && tar xf pkg.tar -C /tmp/conferencia_pkg/app && cp conferencia.service instalar.sh /tmp/conferencia_pkg/`.
3. **`/opt/conferencia/api.env` (modo 600, nunca no git):** `ENTRA_TENANT_ID`, `ENTRA_CLIENT_ID`, `ENTRA_CLIENT_SECRET`,
   `CONFERENCIA_URL=https://163-176-156-169.sslip.io/conferencia`, `CONFERENCIA_SESSAO_KEY` (aleatória, 32+),
   `CONFERENCIA_FILA_URL=http://127.0.0.1:8012`, `CONFERENCIA_FILA_KEY` (= `EXTRATOR_KEY_PRODUTOR` da fila),
   `DEEPSEEK_API_KEY` (e o que o `claude_brain` pedir). NUNCA `CONFERENCIA_SEM_LOGIN`.
4. `bash /tmp/conferencia_pkg/instalar.sh` → confere o import. Depois, com o ok: `sudo systemctl enable --now conferencia`.
5. **Caddy**, dentro do bloco do domínio: `handle_path /conferencia/* { reverse_proxy 127.0.0.1:8770 }`;
   `caddy validate` antes de `sudo systemctl reload caddy`.
6. Teste: abrir `/conferencia/`, entrar com a conta do escritório, enviar uma petição FICTÍCIA.
   Antes de uso real: avisar o Dr. que o texto vai ao DeepSeek.
Reverter: `sudo systemctl disable --now conferencia`, tirar o bloco do Caddy, voltar `app.bak-*`.
