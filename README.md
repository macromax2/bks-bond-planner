# BKS Bond Planner

> Репозиторий: https://github.com/macromax2/bks-bond-planner

Локальное веб-приложение для планирования облигационного портфеля БКС: демо-режим, дашборд, структура, календарь купонов, радар событий, настройки диверсификации и «Умный советник» (лесенка / купонный доход).

## Что реализовано

- **FastAPI + SQLite (async) + SQLAlchemy 2**, статика UI отдаётся FastAPI (`/`).
- **Демо-режим**: `POST /api/demo/login` — реальные ISIN/тикеры MOEX в демо-портфеле.
- **Дашборд и календарь купонов**: капитал/P&L, структура, радар событий 30 дней;
  календарь **по месяцам** и **52-недельный** вид (недели пн–вс, клик по неделе — выплаты по бумагам).
- **Реальный синк БКС** (read-only refresh token):
  - `POST /api/bks/connect` — обмен refresh token → access token (хранение зашифровано);
  - `POST /api/bks/sync` — `portfolio` + `limits` → `positions`, `trades` + `operations` → `transactions`
    (идемпотентно по `external_id`, окно до 1825 дней);
  - `GET /api/bks/limits`, `GET /api/bks/status`.
- **MOEX ISS enrichment** (`POST /api/portfolio/enrich`, `/api/bks/sync?enrich=true`):
  - резолв ISIN→SECID (поиск ISS), эмитент/ИНН, листинг;
  - котировки кросс-досочно: цена ₽/шт, НКД, купон, YTM, дюрация, **NUMTRADES/VALTODAY → живая ликвидность**;
  - полный график купонов из bondization (пейджинг), НКД считается из графика;
  - ошибки по отдельной бумаге не валят весь пакет: `{"enriched": [...], "failed": [...], "not_found": [...]}`.
- **Советник**:
  - **Лесенка**: цель по кол-ву штук на эмитента, **цели сохраняются** (`ladder_issuer_targets`), шкалы прогресса;
  - **Купонный доход**: цель в месяц/год, горизонт, ежемесячный взнос, план пропорций, замены при погашении;
  - ликвидность по MOEX (ОФЗ / листинг 1–2 / число сделок), **T+1**: у кандидата `buy_until` — крайний день покупки.
- **Планировщик (APScheduler)**: ежедневное обновление токена БКС (04:15), синк портфеля (05:15),
  обогащение MOEX (06:15) и котировки каждые 4 часа. Отключается `ENABLE_SCHEDULER=false`.

## Быстрый запуск (локально)

```bash
./scripts/start-daemon.sh   # фоном + проверка health
./scripts/status.sh         # адреса (локально / для телефона)
./scripts/stop.sh
```

Или вручную:

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp ../.env.example ../.env
uvicorn app.main:app --host 0.0.0.0 --port 8010
```

Откройте http://127.0.0.1:8010 и нажмите «Войти в демо».
С телефона/другого ПК в той же Wi-Fi: http://<IP-Mac>:8010 (см. `./scripts/status.sh`).

## Тесты, линтер, миграции

```bash
cd backend && source .venv/bin/activate
python -m pytest tests -q     # 37 тестов: API, советник, MOEX, BKS-синк, alembic
ruff check app tests          # стиль/ошибки

# миграции
alembic revision --autogenerate -m "описание"   # новая миграция
alembic upgrade head                             # применить
alembic current                                  # текущая ревизия
```

Схема: на старте приложение создаёт таблицы (`create_all`) и проставляет `alembic_version=head`,
поэтому существующие БД корректно принимают будущие миграции. На чистой БД можно сразу `alembic upgrade head`.

## Запуск 24/7

### Вариант 1: Docker Compose (рекомендуется для сервера)

```bash
cp .env.example .env
# отредактируйте .env: SECRET_KEY, ENCRYPTION_KEY, DATABASE_URL при необходимости
docker compose up -d --build
```

Приложение: http://localhost:8000. Данные SQLite — volume `backend/data/`, автоперезапуск `restart: unless-stopped`,
healthcheck по `/api/health`.

### Вариант 2: macOS launchd (локально 24/7)

```bash
cp scripts/com.bks.bond-planner.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.bks.bond-planner.plist
```

> Замечание: из каталога с TCC-ограничением (например, `Documents`) launchd может отдавать
> «Operation not permitted» — тогда используйте вариант 3.

### Вариант 3: фоновый процесс (сейчас используется)

```bash
./scripts/start-daemon.sh    # nohup + PID в backend/data/app.pid
./scripts/stop.sh
```

## Git

Репозиторий уже опубликован: https://github.com/macromax2/bks-bond-planner

```bash
git add -A && git commit -m "описание" && git push origin main
```

`.env`, `*.db`, `.venv`, `node_modules`, egg-info игнорируются `.gitignore`.

## Основные API

- `GET /api/health`
- `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`
- `POST /api/demo/login`
- `GET /api/dashboard/summary`, `GET /api/dashboard/calendar?months=12`,
  `GET /api/dashboard/calendar/weeks?weeks=52`
- `GET /api/portfolio/positions`, `GET /api/portfolio/transactions?kind=`, `POST /api/portfolio/enrich`
- `POST /api/bks/connect`, `GET /api/bks/status`, `POST /api/bks/sync`, `GET /api/bks/limits`
- `GET/PUT /api/settings`
- `GET /api/advisor/recommendations`, `POST /api/advisor/ladder`
- `GET /api/advisor/plan`, `GET /api/advisor/goal`

## Безопасность

- Не коммитьте `.env` и БД.
- Refresh token БКС хранится только зашифрованно (Fernet по `ENCRYPTION_KEY`), API только на чтение (`trade-api-read`).
- Перед публичным деплоем смените `SECRET_KEY`/`ENCRYPTION_KEY`, ограничьте CORS и доступ к порту.

## Синхронизация БКС: нюансы

- `startDateTime/endDateTime` у BKS требуют формат `yyyy-MM-dd'T'HH:mm:ss.SSSZ`
  (с миллисекундами и таймзоной) — иначе эндпоинты сделок/операций отдают `422`.
- Портфель БКС не всегда содержит ISIN. Для облигаций в `positions.isin` подставляется
  тикер (на MOEX это ISIN для TQCB или SECID для ОФЗ/TQOB) — тем же ключом ключуется
  обогащение MOEX, поэтому купоны и эмитенты корректно джойнятся.
- Одна бумага может лежать на нескольких счетах: на витрине эмитентов позиции
  объединяются по ISIN, чтобы не было дублей тикеров.

## Подключение БКС: если приходит 400

`POST /api/bks/connect` ходит в Keycloak БКС. Ответ `400 Bad Request` означает, что **сам BKS
отклонил refresh token**, а не ошибку приложения. Наше сообщение об ошибке теперь содержит
причину из ответа (`invalid_grant` и т.п.) и подсказку:

- `Refresh token истёк …` — получите новый в кабинете БКС (Трейд API), старый уже не обновится;
- `Похоже, вставлен Bearer-токен (access), а нужен refresh token` — скопирован не тот токен;
- `Токен выдан для client_id=…, а нужен trade-api-read` — токен от другого приложения;
- `не похоже на refresh token` — скопирован API-key/пароль вместо JWT.

Токен хранится только зашифрованным; в логи и сообщения он не попадает.

## GitHub Pages (статическая страница)

Публичная демо-страница: **https://macromax2.github.io/bks-bond-planner/**

```bash
./scripts/build-pages.sh        # снимок данных из работающего бэкенда -> pages/
git -C pages init && git -C pages add -A
git -C pages commit -m "обновление снимка"
git -C pages push -f origin gh-pages   # ветка gh-pages в этом же репо
```

Страница работает в двух режимах:

1. **Статический** — данные из `pages/data/*.json`, лесенка и план советника
   пересчитываются прямо в браузере; панель БКС отключена (синк требует бэкенда).
2. **С живым бэкендом** — добавьте к адресу `?api=http://<адрес>:8010`
   (бэкенд должен быть запущен; origin `https://macromax2.github.io` уже в CORS).

Источник страницы — копия `backend/app/static/index.html` (скрипт `build-pages.sh`
копирует её автоматически), поэтому UI всегда идентичен локальной версии.

## План доработок

- Подтягивание live-котировок в UI без ручного обогащения (сейчас — по кнопке/расписанию).
- PostgreSQL-вариант (`DATABASE_URL=postgresql+asyncpg://...`), Alembic-миграции под него.
