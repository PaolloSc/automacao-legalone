#!/usr/bin/env bash
# Roda NA VM (ubuntu), depois de copiar o pacote para /tmp/conferencia_pkg (ver LEIA.md). Nao liga o servico sozinho.
set -euo pipefail
sudo mkdir -p /opt/conferencia && sudo chown ubuntu:ubuntu /opt/conferencia
[ -d /opt/conferencia/app ] && cp -a /opt/conferencia/app "/opt/conferencia/app.bak-$(date +%Y%m%d%H%M)"
mkdir -p /opt/conferencia/app && cp -a /tmp/conferencia_pkg/app/. /opt/conferencia/app/
[ -d /opt/conferencia/.venv ] || python3 -m venv /opt/conferencia/.venv
/opt/conferencia/.venv/bin/pip install -q fastapi uvicorn requests python-dotenv python-docx pypdf "PyJWT[crypto]" itsdangerous pydantic langchain-core langchain-deepseek
[ -f /opt/conferencia/api.env ] || { echo "FALTA /opt/conferencia/api.env (modo 600) - ver LEIA.md"; exit 1; }
sudo cp /tmp/conferencia_pkg/conferencia.service /etc/systemd/system/conferencia.service
sudo systemctl daemon-reload
cd /opt/conferencia/app && /opt/conferencia/.venv/bin/python -c "import conferencia_peticao" && echo "import ok"
echo "Pronto. Ligar so' com o ok: sudo systemctl enable --now conferencia ; depois o Caddy (LEIA.md passo 5)."
