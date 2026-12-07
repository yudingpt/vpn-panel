# Разработка

## Из чего состоит проект

| Сервис | Что делает |
|---|---|
| `panel-api` | FastAPI: REST, WebSocket, миграции базы при старте |
| `panel-web` | собирает React SPA в общий том и завершается |
| `caddy` | отдаёт SPA, фото и проксирует API |
| `bot` | aiogram 3: продажи, продления, оплата, поддержка, рассылки |
| `postgres` | база панели и бота |
| `redis` | FSM бота, кэш метрик, команды панели боту |

```
backend/   FastAPI, Alembic, бизнес-логика панели
bot/       aiogram-бот: хендлеры, воркеры, платежи
frontend/  React + Vite + Tailwind
shared/    модели БД, клиенты Remnawave/3x-ui, платежи, тексты бота
caddy/     конфиги Caddy для домена, IP и Nginx-режима
deploy/    вспомогательные инструкции и snippets
docs/      документация
```

Клиент Remnawave генерируется из спецификации в `shared/openapi/`.
Клиент 3x-ui лежит в `shared/xui/`. Оба клиента отдают одинаковые модели,
поэтому остальной код не знает, какая панель подключена.

## Что нужно для разработки

- Python 3.12+
- Node.js 22+
- Docker и Docker Compose

## Локальный запуск

1. Скопируйте пример окружения:

   ```bash
   cp .env.example .env
   ```

2. Сгенерируйте секреты и вставьте их в `.env`:

   ```bash
   openssl rand -hex 24                      # POSTGRES_PASSWORD
   openssl rand -hex 32                      # SECRET_KEY
   openssl rand -base64 32 | tr '+/' '-_'    # ENCRYPTION_KEY
   ```

   Остальные значения можно оставить как в примере. Для локального
   запуска подойдёт `DEPLOY_MODE=ip` и `PANEL_PORT=4250`.

3. Соберите и запустите контейнеры из исходников:

   ```bash
   docker compose \
     -f docker-compose.yml \
     -f docker-compose.ip.yml \
     -f docker-compose.build.yml \
     up -d --build
   ```

4. Откройте `http://localhost:4250` и создайте администратора:

   ```bash
   ADMIN_LOGIN=admin ADMIN_PASSWORD='пароль_от_12_символов' \
     docker compose exec -T -e ADMIN_LOGIN -e ADMIN_PASSWORD panel-api \
     python -m app.cli create-admin
   ```

Если нужен режим с доменом, используйте `docker-compose.domain.yml`
вместо `docker-compose.ip.yml` и настройте домен.

## Тесты

### Backend

```bash
cd backend
python -m venv .venv
. .venv/bin/activate
pip install $(python -c "import tomllib; print(' '.join(tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']))") pytest pytest-asyncio aiosqlite
python -m pytest -q
```

### Bot

```bash
cd bot
python -m venv .venv
. .venv/bin/activate
pip install $(python -c "import tomllib; print(' '.join(tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']))") pytest pytest-asyncio aiosqlite
python -m pytest -q
```

### Frontend

```bash
cd frontend
npm ci
npm run build
npm run lint
```

Тесты также запускаются в GitHub Actions на каждый push и pull request:
`.github/workflows/tests.yml`.

## Сборка образов и релиз

Обычная установка скачивает готовые образы из GHCR. Для сборки из
исходников:

```bash
docker compose \
  -f docker-compose.yml \
  -f docker-compose.ip.yml \
  -f docker-compose.build.yml \
  build
```

Релиз:

1. Обновите версию и проверьте тесты.
2. Поставьте тег `v*` и отправьте его в GitHub.
3. Workflow `.github/workflows/release.yml` соберёт три образа
   (`panel-api`, `bot`, `panel-web`) и опубликует их в GHCR.
4. Теги образов: версия и `latest`.

## Правила для изменений

- Ветка от `main`, затем pull request.
- Не коммитьте `.env`, ключи, токены и реальные ссылки подписок.
- Для примеров используйте `panel.example.com` и `<токен>`.
- Перед PR прогоните тесты своего компонента и `npm run build`.
- Если меняете тексты бота, проверьте `shared/botcopy.py` и панель
  «Тексты сообщений».
- Если меняете схему БД, добавьте миграцию Alembic.

## Безопасность

Правила и порядок сообщения об уязвимостях — в [SECURITY.md](../SECURITY.md).
