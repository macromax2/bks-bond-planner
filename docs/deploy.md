# Публичный сервер (доступ из интернета)

Цель: открыл ссылку с любого устройства → зарегистрировался по email → один раз
вставил refresh-токен БКС → портфель работает, токен больше не вводится.

Понадобятся два бесплатных аккаунта (карта не нужна):

- **Neon** — база данных Postgres (бесплатно, без срока действия);
- **Render** — сервер приложения (бесплатный web-сервис, HTTPS из коробки).

Всё уже подготовлено: `Dockerfile` слушает `$PORT`, `render.yaml` описывает сервис,
`DATABASE_URL` можно вставлять строкой Neon как есть (`postgresql://...?sslmode=require`).

## Шаг 1. База данных Neon (2 минуты)

1. https://neon.tech → Sign up (проще через GitHub).
2. Create project → регион **Frankfurt** (ближе к Render).
3. На странице проекта нажмите **Connect** и скопируйте строку вида:
   ```
   postgresql://user:password@ep-xxx.eu-central-1.aws.neon.tech/neondb?sslmode=require
   ```
   Пароль показывается один раз — сохраните строку.

## Шаг 2. Сервер Render (2 минуты)

1. Откройте кнопку деплоя:
   **https://render.com/deploy?repo=https://github.com/macromax2/bks-bond-planner**
2. Войдите через GitHub (доступ к репозиторию `bks-bond-planner`).
3. Render прочитает `render.yaml` и спросит `DATABASE_URL` — вставьте строку из Neon.
4. Нажмите **Apply / Deploy** и дождитесь статуса **Live** (2–5 минут).

Получите адрес вида:

```
https://bks-bond-planner.onrender.com
```

Проверка: `https://bks-bond-planner.onrender.com/api/health` → `{"status":"ok",...}`.

## Шаг 3. Подключить адрес к GitHub Pages

1. Откройте https://macromax2.github.io/bks-bond-planner/
2. В поле «Подключить сервер» вставьте `https://bks-bond-planner.onrender.com`
   и нажмите «Подключить сервер».
3. Зарегистрируйтесь по email, войдите.
4. В блоке «Подключение БКС» вставьте refresh-токен (права только на чтение)
   и нажмите «Синхронизировать».

Готово. При следующем входе портфель загрузится сам, токен вводить не нужно.

## Как это устроено

- Браузер общается с Render по HTTPS; токен БКС лежит в Postgres в зашифрованном
  виде (Fernet). Ключ шифрования выводится из `SECRET_KEY`, который Render
  генерирует один раз.
- **Не меняйте `SECRET_KEY`** после подключения БКС: иначе сохранённый токен
  станет нечитаемым и его придётся вставить заново.
- На бесплатном Render сервис засыпает после ~15 минут простоя: первый запрос
  после паузы может занять 30–60 секунд.
- Планировщик на free-плане выключен (`ENABLE_SCHEDULER=false`): синхронизация
  запускается кнопкой в интерфейсе. Если нужен автоматический синк — переведите
  сервис на платный план и включите переменную.

## Вариант с Fly.io (платно, ~$2–3/мес)

Если не хотите cold start и нужен SQLite на диске:

```bash
fly launch --no-deploy --name bks-planner-<суффикс>
fly volumes create data --size 1
fly secrets set APP_ENV=production SECRET_KEY=... \
  DATABASE_URL=sqlite+aiosqlite:////app/backend/data/app.db
fly deploy
```

В `fly.toml`:

```toml
[mounts]
  source = "data"
  destination = "/app/backend/data"
```

## Ограничения

- SQLite-вариант (локально/Fly) — один инстанс приложения.
- Нет подтверждения email и восстановления пароля; для личного использования ок.
- Регистрация открыта. Если нужно закрыть — уберите кнопку «Регистрация» в UI
  и создавайте аккаунты вручную.
