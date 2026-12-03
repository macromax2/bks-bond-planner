#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/backend"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  . .venv/bin/activate
  pip install -e .
else
  . .venv/bin/activate
fi
mkdir -p data
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
