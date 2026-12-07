# BKS Bond Planner

> Репозиторий: https://github.com/macromax2/bks-bond-planner

Локальное веб-приложение для личного облигационного портфеля БКС: реальные позиции, корректный баланс счёта, купонный календарь (месяцы / 52 недели), синхронизация с БКС и обогащение MOEX.

## Что реализовано

- **FastAPI + SQLite (async) + SQLAlchemy 2**, статика UI отдаётся FastAPI (`/`).
- **Портфель**: облигации, фонды и денежные средства показаны отдельно; стоимость позиции — из БКС (цена + НКД), баланс счёта — с учётом расчётов T+1. Одна бумага не дублируется по срокам `T0/T1/T2/T365`.
- **Дашборд и календарь купонов**: стоимость облигаций, купон в месяц, ближайшая выплата, деньги и итог по счёту; календарь **по месяцам** и **52-недельный** вид (недели пн–вс, клик по неделе — выплаты по бумагам).
- **Реальный синк БКС** (read-only refresh token):
  - `POST /api/bks/connect` — обмен refresh token → access token (хранение зашифровано);
  - `POST /api/bks/sync` — `portfolio` + `limits` → `positions`, `trades` + `operations` → `transactions`
    (идемпотентно по `external_id`, окно до 1825 дней);
  - `GET /api/bks/limits`, `GET /api/bks/status`.
- **MOEX ISS enrichment** (`POST /api/portfolio/enrich`, `/api/bks/sync?enrich=true`):
  - резолв ISIN→SECID (поиск ISS), эмитент/ИНН, листинг;
  - котировки: цена ₽/шт, НКД, купон, YTM, дюрация, **NUMTRADES/VALTODAY → живая ликвидность**;
  - полный график купонов из bondization (пейджинг), НКД считается из графика;
  - ошибки по отдельной бумаге не валят весь пакет: `{"enriched": [...], "failed": [...], "not_found": [...]}`.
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

Откройте http://127.0.0.1:8010 — войдите по email и паролю или зарегистрируйтесь.
Портфель и токен БКС привязываются к аккаунту: токен вводится один раз и хранится зашифрованным.
С телефона/другого ПК в той же Wi-Fi: http://<IP-Mac>:8010 (см. `./scripts/status.sh`).

## Тесты, линтер, миграции

```bash
cd backend && source .venv/bin/activate
python -m pytest tests -q     # 40 тестов: API, аккаунты, портфель, MOEX, BKS-синк, alembic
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
- `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`, `PATCH /api/auth/me`
- `POST /api/auth/session` — только вне production (локальный быстрый вход)
- `GET /api/dashboard/summary`, `GET /api/dashboard/calendar?months=12`,
  `GET /api/dashboard/calendar/weeks?weeks=52`
- `GET /api/portfolio/positions`, `GET /api/portfolio/transactions?kind=`, `POST /api/portfolio/enrich`
- `POST /api/bks/connect`, `GET /api/bks/status`, `POST /api/bks/sync`, `GET /api/bks/limits`
- `GET/PUT /api/settings`

## Безопасность

- Не коммитьте `.env` и БД.
- Refresh token БКС хранится только зашифрованно (Fernet по `ENCRYPTION_KEY`), API только на чтение (`trade-api-read`).
- Аккаунты: email + пароль (bcrypt), токен БКС привязан к пользователю; `PATCH /api/auth/me` меняет почту/пароль.
- `POST /api/auth/session` (вход без пароля) работает только при `APP_ENV != production` — на публичном сервере он отключён.
- Перед публичным деплоем смените `SECRET_KEY`/`ENCRYPTION_KEY`, ограничьте CORS и доступ к порту, включите HTTPS.

## Синхронизация БКС: нюансы

- `startDateTime/endDateTime` у BKS требуют формат `yyyy-MM-dd'T'HH:mm:ss.SSSZ`
  (с миллисекундами и таймзоной) — иначе эндпоинты сделок/операций отдают `422`.
- Портфель БКС не всегда содержит ISIN. Для облигаций в `positions.isin` подставляется
  тикер (на MOEX это ISIN для TQCB или SECID для ОФЗ/TQOB) — тем же ключом ключуется
  обогащение MOEX, поэтому купоны и эмитенты корректно джойнятся.
- БКС отдаёт каждую бумагу несколько раз — по срокам расчётов `T0/T1/T2/T365`.
  Это не разные позиции: синк берёт один снимок `T1` (ближайший расчёт), иначе
  стоимость портфеля завышается в 3–4 раза.
- Деньги (`RUB`) и фонды (`LQDT`) хранятся в `positions` отдельными строками с типом
  `CURRENCY`/`ETF`, не попадают в облигационную часть и не участвуют в купонном календаре.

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

Публичная страница: **https://macromax2.github.io/bks-bond-planner/**

На странице **нет данных портфеля** — только интерфейс с нулевой сводкой.
Это сделано намеренно: публичный репозиторий не должен содержать чей-либо портфель.

```bash
./scripts/build-pages.sh        # пустая страница без данных -> pages/
git -C pages add -A
git -C pages commit -m "empty"
git -C pages push -f origin "HEAD:gh-pages"   # ветка gh-pages в этом же репо
```

Как пользователь видит свой портфель:

1. Поднимает бэкенд (локально или на своём сервере).
2. На странице вводит адрес сервера в поле «Подключить сервер» (или `?api=https://...`).
3. Регистрируется по email и входит.
4. Один раз вставляет refresh-токен БКС в панели «Подключение БКС».
   Токен хранится на сервере зашифрованным и привязан к аккаунту — повторно вводить не нужно.

Origin `https://macromax2.github.io` уже разрешён в CORS. Источник страницы — копия
`backend/app/static/index.html` (скрипт `build-pages.sh` копирует её автоматически).

Публичный сервер (доступ с любого устройства):

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/macromax2/bks-bond-planner)

Пошагово (Neon + Render, бесплатно): `docs/deploy.md`.

## План доработок

- Подтягивание live-котировок в UI без ручного обогащения (сейчас — по кнопке/расписанию).
- PostgreSQL-вариант (`DATABASE_URL=postgresql+asyncpg://...`), Alembic-миграции под него.
