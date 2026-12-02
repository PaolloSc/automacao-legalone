# Deploy da fila do Extrator (VM)

1. `/opt/extrator/{app,.venv}`; `app/` recebe a pasta `extrator_fila/`; venv com `fastapi uvicorn requests`.
2. `/opt/extrator/api.env` (modo 600), sem versionar:
   `EXTRATOR_DB=/opt/extrator/extrator.db`, `EXTRATOR_KEY_PRODUTOR=...`, `EXTRATOR_KEY_ROBO=...`,
   opcional `ALERTA_URL=` (fluxo HTTP do Power Automate que manda e-mail) e `ALERTA_PARA=`.
   Gerar chaves: `python3 -c "import secrets;print(secrets.token_urlsafe(32))"` (nao imprimir no chat).
3. Units deste diretorio em `/etc/systemd/system/`; `systemctl enable --now extrator-api extrator-alerta.timer`.
4. Caddy, dentro do bloco do dominio: `handle_path /extrator/* { reverse_proxy 127.0.0.1:8012 }`.
   Validar com `caddy validate` antes de `systemctl reload caddy`.
5. Robo (`.env` do PC): `EXTRATOR_FILA_URL=https://<dominio>/extrator`, `EXTRATOR_FILA_KEY=<chave do robo>`.
