#!/usr/bin/env bash
# RAG completo numa VM Ubuntu 24.04 (Azure), servido pelo túnel ngrok e com traces no Databricks.
# Rode duas vezes:
#   1ª: instala tudo e para pedindo o backend/.env e o authtoken do ngrok;
#   2ª: baixa os modelos, monta o índice e liga o serviço (volta sozinho se a VM reiniciar).
# Uso: bash ~/FCTE-Campus/scripts/azure-vm.sh
set -euo pipefail

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND="$RAIZ/backend"
PY="$BACKEND/.venv/bin/python"

echo "== Pacotes do sistema"
sudo apt-get update -qq
sudo apt-get install -y -qq python3.12-venv python3-pip git curl tesseract-ocr tesseract-ocr-por >/dev/null

# 4 GB de RAM ficam justos durante a instalação do torch e a carga dos modelos.
if ! swapon --show | grep -q /swapfile; then
  echo "== Swap de 2 GB"
  sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

if ! command -v ngrok >/dev/null; then
  echo "== ngrok"
  curl -fsSL https://ngrok-agent.s3.amazonaws.com/ngrok.asc | sudo tee /etc/apt/trusted.gpg.d/ngrok.asc >/dev/null
  echo "deb https://ngrok-agent.s3.amazonaws.com bookworm main" | sudo tee /etc/apt/sources.list.d/ngrok.list >/dev/null
  sudo apt-get update -qq && sudo apt-get install -y -qq ngrok >/dev/null
fi

if [ ! -x "$PY" ]; then
  echo "== Ambiente Python"
  python3.12 -m venv "$BACKEND/.venv"
fi
if ! "$PY" -c "import torch, chromadb, sentence_transformers" 2>/dev/null; then
  echo "== Dependências (torch só CPU; leva alguns minutos)"
  "$PY" -m pip install -q --upgrade pip
  "$PY" -m pip install -q torch==2.8.0 --index-url https://download.pytorch.org/whl/cpu
  "$PY" -m pip install -q -r "$BACKEND/requirements.txt"
fi

falta=0
if [ ! -f "$BACKEND/.env" ]; then
  echo; echo "FALTA o backend/.env. No notebook (PowerShell), na pasta fcte-campus:"
  echo "  scp backend/.env $(whoami)@<IP-DA-VM>:$BACKEND/.env"
  falta=1
fi
if [ ! -f "$HOME/.config/ngrok/ngrok.yml" ]; then
  echo; echo "FALTA o authtoken do ngrok. Rode aqui na VM:"
  echo "  ngrok config add-authtoken <SEU_TOKEN>"
  falta=1
fi
if [ "$falta" = 1 ]; then
  echo; echo "Depois rode este script de novo."
  exit 0
fi

echo "== Modelos, índice e conferência (primeira vez demora)"
cd "$BACKEND"
# Mesma configuração que o túnel usa: índice local no Chroma (o .env pode apontar para o Supabase do perfil light).
if [ -f "$BACKEND/.env.ngrok" ]; then export RAG_ENV_FILE="$BACKEND/.env.ngrok"; fi
export RAG_INDEX_BACKEND=chroma
"$PY" scripts/preparar_modelos.py --incluir-e5
"$PY" scripts/05_indexar.py
"$PY" scripts/06_conferir.py

echo "== Serviço fcte-rag"
sudo tee /etc/systemd/system/fcte-rag.service >/dev/null <<EOF
[Unit]
Description=RAG completo do FCTE Campus servido pelo ngrok
After=network-online.target
Wants=network-online.target

[Service]
User=$(whoami)
WorkingDirectory=$RAIZ
Environment=PYTHONIOENCODING=utf-8
ExecStart=$PY $BACKEND/scripts/servir_ngrok.py
Restart=always
RestartSec=20

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now fcte-rag
echo
echo "Pronto. Acompanhe com:  journalctl -u fcte-rag -f"
echo "Lembre de desligar o túnel no notebook/Mac: o domínio gratuito do ngrok atende um computador por vez."
