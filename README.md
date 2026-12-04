# BKS Bond Planner

> Репозиторий: https://github.com/macromax2/bks-bond-planner

Локальное веб-приложение для планирования облигационного портфеля БКС: демо-режим, дашборд, структура, календарь купонов, радар событий, настройки диверсификации и «Умный советник» (лесенка/цель по купонному доходу).

## Что реализовано (MVP/demo)

- **FastAPI + SQLite + SQLAlchemy async**; статика UI отдаётся FastAPI (`/`).
- **Демо-вход**: `POST /api/demo/login` (seed демо-портфеля и купонов).
- **Дашборд**: стоимость, P&L, структура, 12м купоны, ближайший купон.
- **Эмитенты/риски**: концентрация, порог диверсификации (настраиваемый), карточка бумаги/НКД, радар событий 30 дней (оферта/погашение).
- **Календарь купонов**: помесячно, раскрываемые дни.
- **Умный советник**:
  - **Лесенка**: цель по количеству штук на каждого эмитента, сохранение целей, шкала выполнения.
  - **Купонный доход**: цель в месяц/год, горизонт, ежемесячный взнос, план покупок/пропорций, замены при погашении.

> BKS real sync / MOEX live enrichment / полноценные тесты и миграции — следующие итерации.

## Быстрый запуск (локально)

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
cp ../.env.example ../.env   # при необходимости заполните SECRET_KEY/ENCRYPTION_KEY
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Откройте http://127.0.0.1:8000 и нажмите «Войти в демо».

## Запуск 24/7

### Вариант 1: Docker Compose (рекомендуется для сервера)

```bash
cp .env.example .env
# отредактируйте .env: SECRET_KEY, ENCRYPTION_KEY, DATABASE_URL при необходимости
docker compose up -d --build
```

Приложение: http://localhost:8000. Данные SQLite сохраняются в `backend/data/` (volume). Перезапуск автоматический (`restart: unless-stopped`).

### Вариант 2: macOS launchd (локально 24/7)

```bash
chmod +x scripts/run_prod.sh
cp scripts/com.bks.bond-planner.plist ~/Library/LaunchAgents/
launchctl unload ~/Library/LaunchAgents/com.bks.bond-planner.plist 2>/dev/null || true
launchctl load ~/Library/LaunchAgents/com.bks.bond-planner.plist
```

Логи: `backend/data/launchd.out.log`, `backend/data/launchd.err.log`. Остановить: `launchctl unload ~/Library/LaunchAgents/com.bks.bond-planner.plist`.

### Вариант 3: простой фоновой процесс

```bash
chmod +x scripts/run_prod.sh
PORT=8000 nohup ./scripts/run_prod.sh > backend/data/app.log 2>&1 &
```

## Git

Репозиторий не привязан к remote. Для публикации:

```bash
git init
git add .
git commit -m "Initial MVP: BKS bond planner demo"
git branch -M main
git remote add origin <YOUR_REPO_URL>
git push -u origin main
```

`.env`, `*.db`, `.venv`, `node_modules`, egg-info игнорируются `.gitignore`.

## Основные API

- `GET /api/health`
- `POST /api/demo/login`
- `GET /api/dashboard/summary`
- `GET /api/dashboard/calendar?months=12`
- `GET/PUT /api/settings`
- `GET /api/advisor/recommendations`
- `POST /api/advisor/ladder`
- `GET /api/advisor/plan`

## Безопасность

- Не коммитьте `.env` и БД.
- Refresh token БКС должен храниться только зашифрованным (модель/поля предусмотрены).
- Перед публичным деплоем смените `SECRET_KEY` и `ENCRYPTION_KEY`, ограничьте CORS/доступ.
