#!/usr/bin/env bash
# Сборка статической страницы (GitHub Pages) — ПУСТОЙ дашборд без данных.
#
# Публичная страница не должна содержать чей-либо реальный портфель: здесь
# генерируются только нулевые заглушки. Живые данные появляются в браузере
# пользователя после входа по email/паролю на его сервере.
#
# Использование: ./scripts/build-pages.sh
# Результат: pages/ (index.html + пустые data/*.json) — пушится в ветку gh-pages.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/pages"

echo "Сборка пустой страницы GitHub Pages ..."
mkdir -p "$OUT/data"

python3 - "$OUT" <<'PY'
import datetime
import json
import pathlib
import sys

out = pathlib.Path(sys.argv[1])
data = out / "data"
data.mkdir(parents=True, exist_ok=True)

# Старые файлы демо/советника больше не нужны.
for name in ("advisor.json", "plan.json", "settings.json"):
    p = data / name
    if p.exists():
        p.unlink()

summary = {
    "capital": 0.0,
    "bonds_value": 0.0,
    "cash": 0.0,
    "other": 0.0,
    "total": 0.0,
    "positions_count": 0,
    "bonds_count": 0,
    "as_of": None,
    "monthly_coupon_avg": 0.0,
    "weighted_ytm": None,
    "nearest_payment": None,
    "issuers": [],
    "blocked_issuers": [],
    "diversification_threshold": 0.1,
    "structure": {"ofz": 0.0, "corporate": 0.0, "fixed": 0.0, "floater": 0.0},
    "events": [],
}

today = datetime.date.today()
start = today - datetime.timedelta(days=today.weekday())
end = start + datetime.timedelta(days=7 * 52 - 1)
weeks = {
    "weeks": [],
    "from": start.isoformat(),
    "to": end.isoformat(),
    "total": 0.0,
    "payment_weeks": 0,
    "weeks_count": 52,
}

(data / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
(data / "calendar.json").write_text(json.dumps({"months": []}, ensure_ascii=False, indent=2), encoding="utf-8")
(data / "calendar_weeks.json").write_text(json.dumps(weeks, ensure_ascii=False, indent=2), encoding="utf-8")
(data / "meta.json").write_text(json.dumps({
    "exported_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
    "source": "BKS Bond Planner (пустой дашборд, без данных)",
}, ensure_ascii=False, indent=2), encoding="utf-8")

print("  data/summary.json, calendar.json, calendar_weeks.json — нулевые")
PY

cp "$ROOT/backend/app/static/index.html" "$OUT/index.html"

# Адрес публичного сервера вшивается в страницу: пользователю не нужно
# вводить его руками. Переопределить: API_BASE=https://... ./scripts/build-pages.sh
API_BASE="${API_BASE:-https://bks-bond-planner.vercel.app}"
python3 - "$OUT/index.html" "$API_BASE" <<'PY'
import pathlib
import sys

page, api_base = pathlib.Path(sys.argv[1]), sys.argv[2].rstrip("/")
html = page.read_text(encoding="utf-8")
inject = f'<script>window.__BKS_API_BASE__="{api_base}";</script>\n'
marker = "\n<script>\n"
if inject not in html:
    html = html.replace(marker, "\n" + inject + "<script>\n", 1)
    page.write_text(html, encoding="utf-8")
print(f"  адрес сервера: {api_base}")
PY

touch "$OUT/.nojekyll"

cat > "$OUT/README.md" <<'MD'
# BKS Bond Planner — статическая страница

Публичная страница: https://macromax2.github.io/bks-bond-planner/

Здесь **нет данных портфеля** — только интерфейс и адрес сервера. Портфель
подтягивается в браузере после входа по email и паролю.

Как начать:

1. Откройте страницу.
2. Нажмите «Регистрация», укажите почту и пароль.
3. В блоке «Подключение БКС» один раз вставьте refresh-токен (права «чтение»)
   и нажмите «Подключить», затем «Синхронизировать».
4. Дальше портфель загружается сам: токен хранится на сервере зашифрованным.

Обновление страницы: `./scripts/build-pages.sh` в основном репозитории,
затем `git -C pages add -A && git -C pages commit -m "empty"` и
`git -C pages push -f origin HEAD:gh-pages`.
MD

echo "Готово: $OUT (без данных)"
