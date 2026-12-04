#!/usr/bin/env bash
# Запуск BKS Bond Planner (локально или в локальной сети).
# Порт: PORT (по умолчанию 8010). Хост: HOST (по умолчанию 0.0.0.0 — доступен с телефона/других ПК в Wi-Fi).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8010}"
HOST="${HOST:-0.0.0.0}"

cd "$ROOT/backend"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  . .venv/bin/activate
  pip install -e ".[dev]"
else
  . .venv/bin/activate
fi
mkdir -p data

exec uvicorn app.main:app --host "$HOST" --port "$PORT"
