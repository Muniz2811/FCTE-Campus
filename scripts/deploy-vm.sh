#!/usr/bin/env bash
# Deploy do RAG completo na VM do Azure (serviço systemd fcte-rag, atrás do Caddy).
# Instalado fora do git em ~/deploy-fcte.sh e preso à chave do GitHub Actions em
# ~/.ssh/authorized_keys (command="...",restrict): o Actions manda só o commit, por SSH, e é
# isso que este script recebe em $SSH_ORIGINAL_COMMAND (ou $1, para rodar à mão).
#
# Passos: fetch -> checkout do commit -> pip só se requirements.txt mudou -> 06_conferir.py; só se
# o índice não bater com o corpus/configuração, refaz o Chroma (com backup) e confere de novo ->
# restart -> espera /health com o commit.
# Os scripts do RAG rodam com a mesma configuração do serviço (servir_ngrok.py): RAG_ENV_FILE =
# backend/.env.ngrok (índice Chroma, perfil full). Com o backend/.env puro eles tentam o Supabase.
# Qualquer falha: volta o código (e o índice, se mexeu) ao estado anterior e reinicia.
set -Eeuo pipefail

REPO="$HOME/FCTE-Campus"
BACKEND="$REPO/backend"
PY="$BACKEND/.venv/bin/python"
SERVICO="fcte-rag"
HEALTH="http://127.0.0.1:8001/api/v1/health"
ESPERA_S=600
ENV_RAG="$BACKEND/.env.ngrok"
[[ -f "$ENV_RAG" ]] || ENV_RAG="$BACKEND/.env"
rag() { (cd "$BACKEND" && RAG_ENV_FILE="$ENV_RAG" PYTHONIOENCODING=utf-8 "$PY" "$@"); }

SHA="${SSH_ORIGINAL_COMMAND:-${1:-}}"
SHA="${SHA//[[:space:]]/}"
if [[ ! "$SHA" =~ ^[0-9a-f]{40}$ ]]; then
  echo "Uso: deploy-fcte.sh <commit de 40 caracteres hexadecimais>" >&2
  exit 2
fi

exec 9>"$HOME/.deploy-fcte.lock"
flock -n 9 || { echo "Outro deploy em andamento." >&2; exit 3; }

cd "$REPO"
ANTES="$(git rev-parse HEAD)"
REINDEXOU=0
log() { echo "[deploy $(date -u +%H:%M:%S)] $*"; }

# alvo vazio: basta o RAG pronto (versões antigas não informam codeVersion).
esperar_health() {
  local alvo="$1" fim=$((SECONDS + ESPERA_S))
  while (( SECONDS < fim )); do
    if corpo="$(curl -fsS --max-time 10 "$HEALTH" 2>/dev/null)"; then
      if "$PY" -c 'import json,sys; d=json.loads(sys.argv[1]); sys.exit(0 if d.get("status")=="ready" and (not sys.argv[2] or d.get("codeVersion")==sys.argv[2]) else 1)' "$corpo" "$alvo"; then
        return 0
      fi
    fi
    sleep 5
  done
  return 1
}

voltar() {
  log "FALHOU: voltando para $ANTES"
  git checkout -q -f --detach "$ANTES" || true
  if (( REINDEXOU )) && [[ -d "$BACKEND/data/index.anterior" ]]; then
    rm -rf "$BACKEND/data/index" && mv "$BACKEND/data/index.anterior" "$BACKEND/data/index"
    log "índice anterior restaurado"
  fi
  sudo systemctl restart "$SERVICO" || true
  esperar_health "" && log "versão anterior de volta no ar" || log "ATENÇÃO: a versão anterior também não respondeu"
}
trap 'voltar; exit 1' ERR

log "de ${ANTES:0:7} para ${SHA:0:7}"
git fetch -q origin "$SHA"
git cat-file -e "$SHA^{commit}"
mudou() { ! git diff --quiet "$ANTES" "$SHA" -- "$@"; }

git checkout -q -f --detach "$SHA"

if mudou backend/requirements.txt; then
  log "requirements.txt mudou: instalando dependências"
  "$PY" -m pip install -q -r "$BACKEND/requirements.txt"
fi

if rag scripts/06_conferir.py > /tmp/deploy-conferir.log 2>&1; then
  log "índice confere com o corpus: sem reindexar"
else
  log "índice não confere com o corpus/configuração: refazendo o Chroma"
  tail -5 /tmp/deploy-conferir.log || true
  rm -rf "$BACKEND/data/index.anterior"
  cp -a "$BACKEND/data/index" "$BACKEND/data/index.anterior"
  REINDEXOU=1
  rag scripts/05_indexar.py
  rag scripts/06_conferir.py
fi

log "reiniciando $SERVICO"
sudo systemctl restart "$SERVICO"
if ! esperar_health "$SHA"; then
  false   # dispara o rollback (trap ERR)
fi
trap - ERR
rm -rf "$BACKEND/data/index.anterior"
log "ok: ${SHA:0:7} no ar"
