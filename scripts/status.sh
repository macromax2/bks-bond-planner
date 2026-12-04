#!/usr/bin/env bash
# Статус сервиса + адреса для телефона/другого ПК.
PORT="${PORT:-8010}"
IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "127.0.0.1")
if curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null; then
  echo "Статус: РАБОТАЕТ"
  echo "  Локально:      http://127.0.0.1:$PORT"
  echo "  В локальной сети: http://$IP:$PORT  (телефон/другой ПК в той же Wi-Fi)"
else
  echo "Статус: НЕ ЗАПУЩЕН"
  exit 1
fi
lsof -nP -iTCP:"$PORT" -sTCP:LISTEN | tail -n +2
