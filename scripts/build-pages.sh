#!/usr/bin/env bash
# Сборка статической страницы (GitHub Pages) из работающего бэкенда.
# Использование: ./scripts/build-pages.sh [API_BASE]
#   API_BASE — адрес живого бэкенда, по умолчанию http://127.0.0.1:8010
# Результат: папка pages/ (index.html + data/*.json) — её можно пушить в
# публичный репозиторий portfolio-site.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
API="${1:-http://127.0.0.1:8010}"
OUT="$ROOT/pages"

echo "Снимок данных с $API ..."
mkdir -p "$OUT/data"

TOKEN=$(curl -sf -X POST "$API/api/auth/session" | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
AUTH=(-H "Authorization: Bearer $TOKEN")

fetch() { # fetch <path> <file>
  curl -sf "${AUTH[@]}" "$API$1" > "$OUT/data/$2"
  echo "  data/$2 ($(wc -c < "$OUT/data/$2" | tr -d ' ') байт)"
}

fetch "/api/dashboard/summary"                       summary.json
fetch "/api/dashboard/calendar?months=12"           calendar.json
fetch "/api/dashboard/calendar/weeks?weeks=52"    calendar_weeks.json
fetch "/api/advisor/recommendations"                advisor.json
fetch "/api/settings"                                settings.json
fetch "/api/advisor/plan?target_monthly_coupon=50000&horizon_months=12&monthly_contribution=15000&assumed_ytm=14" plan.json

python3 - "$OUT" <<'PY'
import json, sys, datetime, pathlib
out = pathlib.Path(sys.argv[1])
(out / "data" / "meta.json").write_text(json.dumps({
    "exported_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
    "source": "BKS Bond Planner (снимок данных)",
}, ensure_ascii=False, indent=2), encoding="utf-8")
PY

cp "$ROOT/backend/app/static/index.html" "$OUT/index.html"
touch "$OUT/.nojekyll"

cat > "$OUT/README.md" <<'MD'
# BKS Bond Planner — статическая страница

Публичная (демо) страница: https://macromax2.github.io/bks-bond-planner/

- `index.html` — UI (копия `backend/app/static/index.html`);
- `data/*.json` — снимок данных демо-портфеля, экспортится скриптом
  `scripts/build-pages.sh` из работающего бэкенда.

Режимы работы страницы:
1. **Статический** — данные из `data/` (логика советника считается в браузере).
2. **С живым бэкендом** — добавьте к адресу `?api=http://<адрес>:8010`
   (нужен запущенный бэкенд и CORS, см. README основного репозитория).

Обновление снимка: `./scripts/build-pages.sh` в основном репозитории,
затем `git -C pages add -A && git -C pages commit -m "data" && git -C pages push -f origin gh-pages`.
MD

echo "Готово: $OUT"
