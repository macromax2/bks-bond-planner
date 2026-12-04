#!/usr/bin/env bash
# Остановка сервиса.
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PIDFILE="$ROOT/backend/data/app.pid"
PORT="${PORT:-8010}"

if [ -f "$PIDFILE" ]; then
  PID="$(cat "$PIDFILE")"
  kill "$PID" 2>/dev/null && echo "Остановлен PID $PID" || echo "PID $PID не запущен"
  rm -f "$PIDFILE"
fi
# страховка: всё, что слушает порт
PIDS=$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null || true)
if [ -n "$PIDS" ]; then
  echo "$PIDS" | xargs kill 2>/dev/null && echo "Остановлены ещё PID: $PIDS"
fi
echo "Готово."
