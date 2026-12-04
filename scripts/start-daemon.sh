#!/usr/bin/env bash
# Фоновый запуск сервиса (nohup) + запись PID.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8010}"
PIDFILE="$ROOT/backend/data/app.pid"
LOGFILE="$ROOT/backend/data/app.log"

# уже запущен?
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "Уже запущен: PID $(cat "$PIDFILE") порт $PORT"
  exit 0
fi

cd "$ROOT/backend"
. .venv/bin/activate
mkdir -p data
nohup uvicorn app.main:app --host 0.0.0.0 --port "$PORT" >> "$LOGFILE" 2>&1 &
echo $! > "$PIDFILE"

# ждём готовности (первый старт может занять до ~20с: create_all + alembic stamp)
ok=""
for i in $(seq 1 20); do
  if curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null; then ok=1; break; fi
  sleep 1
done

if [ -n "$ok" ]; then
  IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "127.0.0.1")
  echo "Запущен: PID $(cat "$PIDFILE")"
  echo "Локально:  http://127.0.0.1:$PORT"
  echo "В локальной сети: http://$IP:$PORT"
else
  echo "ОШИБКА запуска, лог: $LOGFILE" >&2
  tail -20 "$LOGFILE" >&2
  exit 1
fi
