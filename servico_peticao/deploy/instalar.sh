#!/bin/bash
# Roda na VM. Gera a chave do conector (nunca sai da VM), instala o servico e a rota
# /peticao no Caddy. A pagina /enviar e aberta: as travas de uso estao em peticao.py.
set -e
cd /opt/peticao
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip -q install "fastapi==0.115.*" "uvicorn==0.32.*" "pypdf==5.9.0" "python-docx==1.2.0"
umask 077
[ -f peticao.env ] || printf 'PETICAO_API_KEY=%s\nPETICAO_BASE_URL=https://163-176-156-169.sslip.io/peticao\n' "$(openssl rand -hex 24)" > peticao.env
umask 022
sudo cp app/deploy/peticao.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now peticao && sudo systemctl restart peticao
sudo cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.bak-peticao
BLOCO="    handle_path /peticao/* {
        request_body {
            max_size 70MB
        }
        reverse_proxy 127.0.0.1:8014
    }" sudo -E python3 - <<'PY'
import os, re
p = "/etc/caddy/Caddyfile"; s = open(p).read()
bloco = os.environ["BLOCO"] + "\n"
velho = re.compile(r"    handle_path /peticao/\* \{.*?reverse_proxy 127\.0\.0\.1:8014\n    \}\n", re.S)
s = velho.sub(lambda m: bloco, s, 1) if velho.search(s) else s.replace("    handle_path /kangal/*", bloco + "    handle_path /kangal/*", 1)
open(p, "w").write(s)
PY
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null && sudo systemctl reload caddy
