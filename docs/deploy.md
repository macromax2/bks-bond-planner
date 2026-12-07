# Публичный сервер (доступ из интернета)

Задача: дашборд открывается с любого устройства, пользователь регистрируется по email,
один раз вставляет refresh-токен БКС — дальше портфель подтягивается сам.

Важно: **не переносите локальную БД на публичный сервер** без необходимости — в ней
токен и портфель. На сервере лучше начать с чистой базы и подключить БКС заново.

## 1. Секреты

Сгенерируйте свои значения (на сервере, не в репозитории):

```bash
python3 -c "import secrets; print('SECRET_KEY=' + secrets.token_urlsafe(48))"
python3 -c "from cryptography.fernet import Fernet; print('ENCRYPTION_KEY=' + Fernet.generate_key().decode())"
```

Обязательные переменные для продакшена:

```env
APP_ENV=production          # отключает /api/auth/session (вход без пароля)
SECRET_KEY=<случайные 48+ байт>
ENCRYPTION_KEY=<Fernet-ключ>
ACCESS_TOKEN_EXPIRE_MINUTES=10080
DATABASE_URL=sqlite+aiosqlite:////app/backend/data/app.db
ENABLE_SCHEDULER=true
```

CORS уже разрешает `https://macromax2.github.io`; если фронтенд на другом домене —
добавьте его в `CORS_ORIGINS` (JSON-список).

## 2. Вариант A: Fly.io (проще всего, HTTPS из коробки)

В репозитории есть `Dockerfile`. SQLite живёт на volume.

```bash
fly launch --no-deploy --name bks-planner-<ваш-суффикс>
fly volumes create data --size 1
fly secrets set \
  APP_ENV=production \
  SECRET_KEY=... \
  ENCRYPTION_KEY=... \
  ACCESS_TOKEN_EXPIRE_MINUTES=10080 \
  DATABASE_URL=sqlite+aiosqlite:////app/backend/data/app.db
fly deploy
```

В `fly.toml` добавьте монтирование volume:

```toml
[mounts]
  source = "data"
  destination = "/app/backend/data"
```

Проверка:

```bash
curl https://bks-planner-<суффикс>.fly.dev/api/health
```

Дальше откройте этот адрес (там же отдаётся UI) или на GitHub Pages введите его
в поле «Подключить сервер».

## 3. Вариант B: свой VPS (Docker Compose + Caddy)

На сервере с Docker:

```bash
git clone https://github.com/macromax2/bks-bond-planner.git
cd bks-bond-planner
cp .env.example .env   # впишите секреты и APP_ENV=production
docker compose up -d --build
```

HTTPS проще всего через Caddy:

```caddyfile
bks.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Firewall: наружу открыты только 80/443, порт 8000 — только локально.

## 4. После деплоя

1. Откройте сайт, зарегистрируйтесь по email и войдите.
2. В блоке «Подключение БКС» вставьте refresh-токен (права только на чтение).
3. Нажмите «Синхронизировать». Токен сохранится зашифрованным и привязанным к аккаунту.
4. При следующем входе портфель загрузится сам — токен вводить не нужно.
5. GitHub Pages: в поле «Подключить сервер» укажите `https://bks.example.com`.

## 5. Ограничения текущей версии

- SQLite рассчитан на один инстанс приложения (не масштабируется горизонтально).
- Нет подтверждения email и восстановления пароля — для личного/семейного использования ок.
- Публичная регистрация открыта: при желании закройте её (например, уберите кнопку
  «Регистрация» и создавайте аккаунты вручную).
