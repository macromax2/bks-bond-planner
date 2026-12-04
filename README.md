# BKS Bond Planner — статическая страница

Публичная (демо) страница: https://macromax2.github.io/portfolio-site/

- `index.html` — UI (копия `backend/app/static/index.html`);
- `data/*.json` — снимок данных демо-портфеля, экспортится скриптом
  `scripts/build-pages.sh` из работающего бэкенда.

Режимы работы страницы:
1. **Статический** — данные из `data/` (логика советника считается в браузере).
2. **С живым бэкендом** — добавьте к адресу `?api=http://<адрес>:8010`
   (нужен запущенный бэкенд и CORS, см. README основного репозитория).

Обновление снимка: `./scripts/build-pages.sh` в основном репозитории,
затем `git -C pages add -A && git -C pages commit -m "data" && git -C pages push`.
