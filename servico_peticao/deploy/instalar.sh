#!/bin/bash
# Roda na VM. Primeira vez: gera a chave (nunca sai da VM), instala o servico e a rota no Caddy.
set -e
cd /opt/peticao
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip -q install "fastapi==0.115.*" "uvicorn==0.32.*" "pypdf==5.9.0" "python-docx==1.2.0"
[ -f peticao.env ] || { umask 077; printf 'PETICAO_API_KEY=%s\nPETICAO_BASE_URL=https://163-176-156-169.sslip.io/peticao\n' "$(openssl rand -hex 24)" > peticao.env; }
sudo cp app/deploy/peticao.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now peticao && sudo systemctl restart peticao
grep -q 'handle_path /peticao/' /etc/caddy/Caddyfile || {
  sudo cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.bak-peticao
  sudo sed -i '0,/handle_path \/kangal\/\*/s//handle_path \/peticao\/* {\n        request_body {\n            max_size 40MB\n        }\n        reverse_proxy 127.0.0.1:8014\n    }\n    handle_path \/kangal\/*/' /etc/caddy/Caddyfile
  sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile && sudo systemctl reload caddy; }
