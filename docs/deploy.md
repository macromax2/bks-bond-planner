# Публичный сервер (доступ из интернета)

Развёрнуто и работает:

- **Приложение:** https://bks-bond-planner.vercel.app (Vercel, бесплатный план)
- **База:** Neon Postgres (подключена через маркетплейс Vercel, бесплатный план)
- **Публичная страница:** https://macromax2.github.io/bks-bond-planner/
  (адрес сервера вшит в страницу, вводить его не нужно)

Схема: браузер → Vercel (HTTPS) → Neon (Postgres). Токен БКС хранится в базе
в зашифрованном виде (Fernet, ключ выводится из `SECRET_KEY`).

## Как пользоваться

1. Открыть https://macromax2.github.io/bks-bond-planner/
2. «Регистрация» → почта и пароль (минимум 8 символов).
3. В блоке «Подключение БКС» вставить refresh-токен (права только «чтение»),
   нажать «Подключить», затем «Синхронизировать».
4. Обновить страницу — портфель загрузится сам. Токен больше вводить не нужно.

Портфель сам обновляется при открытии страницы, если синхронизация старше
20 минут; дата и время свежей синхронизации показаны над карточками.

## Переменные окружения (Vercel → Project → Settings → Environment Variables)

| Переменная | Значение |
|---|---|
| `DATABASE_URL` | выдаётся автоматически интеграцией Neon |
| `APP_ENV` | `production` (отключает вход без пароля) |
| `SECRET_KEY` | стабильная случайная строка; **менять нельзя** — от неё зависит расшифровка токена БКС |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `10080` (сессия 7 дней) |
| `ENABLE_SCHEDULER` | `false` (serverless: синхронизация по кнопке) |
| `CORS_ORIGINS` | `["https://macromax2.github.io"]` |

`SECRET_KEY` сохранён локально в `.vercel-secrets.txt` (в git не попадает).

## Обновление приложения

```bash
cd "/Users/aleksandr/Documents/сервис бкс"
~/Library/Application\ Support/com.vercel.cli/bin/vercel deploy --prod
```

Первый деплой из пустого репозитория удобнее делать через CLI (так и сделано):

```bash
vercel link --yes --project bks-bond-planner
vercel install neon --name bks-db      # база + DATABASE_URL
```

## Обновление публичной страницы

```bash
./scripts/build-pages.sh              # адрес сервера вшивается автоматически
git -C pages add -A && git -C pages commit -m "empty"
git -C pages push -f origin HEAD:gh-pages
```

Переопределить адрес сервера: `API_BASE=https://... ./scripts/build-pages.sh`.

## Ограничения бесплатного плана

- Функция засыпает после простоя: первый запрос может занять 5–15 секунд
  (страница это переживает — показывает «Сервер просыпается» и повторяет попытку).
- Лимит выполнения — 60 секунд. Поэтому синхронизация идёт без MOEX
  (`?enrich=false`), а котировки обновляются отдельной кнопкой «MOEX».
- Обогащение MOEX идёт порциями (`/api/portfolio/enrich?limit_isin=4`),
  кнопка может выполнить несколько запросов подряд с прогрессом.
- `iss.moex.com` подписан сертификатом Russian Trusted CA (Минцифры): в
  стандартном наборе Python его нет, поэтому корни вшиты в
  `backend/app/integrations/moex_ca.py` и подмешиваются к certifi.
- Планировщик выключен: автосинка по расписанию нет.

## Если нужен «всегда включённый» сервер

VPS (Timeweb/Beget, ~200–300 ₽/мес) или Fly.io (~$2–3/мес):

```bash
docker build -t bks-planner .
docker run -d --restart=always -p 8000:8000 \
  -e APP_ENV=production -e SECRET_KEY=... \
  -v $PWD/backend/data:/app/backend/data bks-planner
```

Перед Caddy/nginx проксируйте HTTPS на `127.0.0.1:8000`.
В этом варианте можно включить `ENABLE_SCHEDULER=true` и использовать SQLite.

## Безопасность

- Регистрация открыта — для личного использования ок. Чтобы закрыть,
  уберите кнопку «Регистрация» и создавайте аккаунты вручную.
- Нет подтверждения email и восстановления пароля.
- Токен БКС — только на чтение, в базе зашифрован, в браузер не отдаётся.
