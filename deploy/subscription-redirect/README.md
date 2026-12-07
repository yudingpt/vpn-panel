# Редиректор подписки для Happ и INCY

Telegram не открывает ссылки `happ://` и `incy://` напрямую, поэтому бот
даёт обычный `https`-адрес, который перебрасывает в приложение.

Страница ставится на сервер, где работает `remnawave-nginx` — тот же, что
отдаёт страницу подписки Remnawave.

> В примерах используется `sub.example.com`. Замените его на свой домен
> подписок — и в `redirect.html`, и в командах проверки.

## Что делает бот

Формирует цель и кодирует её в параметр `url`:

```
happ://add/https://sub.example.com/<ключ>
incy://import/https://sub.example.com/<ключ>
```
```
https://sub.example.com/miniapp/redirect.html?url=<urlencoded-target>
```

Домен бот подставляет из самой ссылки подписки. Страница должна пускать
ровно этот домен — переменная `domain` в `redirect.html` должна совпадать
с доменом подписок, вместе с завершающим слэшем.

## Установка

### 1. Найдите каталог Remnawave

```bash
DIR=$(docker inspect remnawave-nginx \
  --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}')
echo "$DIR"
cd "$DIR"
```

Если `DIR` пустой, посмотрите `/opt/remnawave` или `/opt/subscription`.

### 2. Положите страницу

```bash
mkdir -p redirect
cp /path/to/redirect.html redirect/redirect.html
grep -n "var domain" redirect/redirect.html
```

Ожидается:

```
var domain = 'https://sub.example.com/';
```

Если домен подписок другой — поменяйте строку в `redirect.html`.

### 3. Смонтируйте папку в nginx

Если файла `docker-compose.override.yml` ещё нет:

```bash
cat > docker-compose.override.yml <<'YAML'
services:
  remnawave-nginx:
    volumes:
      - ./redirect:/srv/redirect:ro
YAML
```

Если файл уже есть — добавьте volume в существующий сервис
`remnawave-nginx` вручную, не создавая второй `services:`.

Примените и проверьте mount:

```bash
docker compose up -d remnawave-nginx
docker inspect remnawave-nginx \
  --format '{{range .Mounts}}{{println .Source "->" .Destination}}{{end}}' \
  | grep /srv/redirect
```

Ожидается строка вида `/opt/remnawave/redirect -> /srv/redirect`.
Пересоздание nginx — короткий разрыв соединений на 443; лучше делать
в окно низкой нагрузки.

### 4. Добавьте location в nginx

Автоматически — скопируйте скрипт в каталог Remnawave и запустите:

```bash
cp /path/to/reapply-redirect.sh .
chmod +x reapply-redirect.sh
./reapply-redirect.sh nginx.conf
```

Скрипт сам найдёт домен подписок в `nginx.conf` — это `server_name` в блоке,
который проксирует на `http://json`. Если не найдёт, передайте домен вторым
аргументом:

```bash
./reapply-redirect.sh nginx.conf sub.example.com
```

Скрипт:

- проверяет, что `/srv/redirect/redirect.html` виден внутри контейнера;
- вставляет `nginx.snippet` перед `location /` в server-блоке
  `server_name sub.example.com;` с `listen 443 ssl`;
- делает бэкап `nginx.conf.bak-...`;
- запускает `nginx -t`; при ошибке возвращает бэкап;
- перезагружает nginx.

Вручную: вставьте содержимое `nginx.snippet` в `nginx.conf` перед
`location /` в нужном server-блоке, затем:

```bash
docker compose exec remnawave-nginx nginx -t
docker compose exec remnawave-nginx nginx -s reload
```

### 5. Проверьте страницу

```bash
curl -sS -o /dev/null -w '%{http_code} %{content_type}\n' \
  'https://sub.example.com/miniapp/redirect.html?url=test'
```

Ожидается `200 text/html; charset=utf-8`.

```bash
curl -sS 'https://sub.example.com/miniapp/redirect.html?url=test' \
  | grep -o 'Некорректная ссылка для подключения.'
```

Ожидается `Некорректная ссылка для подключения.` — параметр `test` не
проходит проверку домена, и это правильно.

Отдельно откройте в браузере свою реальную ссылку подписки: должна
открыться страница подписки, а не пустой ответ/444. Ссылку с ключом в чат
не вставляйте.

### 6. Включите настройку в панели

В панели, раздел «Настройки», включите
«Открывать приложение по кнопке „Подключиться“». Бот подхватывает
изменение без перезапуска, обычно в течение 10 секунд.

## После обновления Remnawave

Установщик eGames создаёт `nginx.conf` заново и теряет ручные правки.
Папка `redirect/` и `docker-compose.override.yml` при этом сохраняются.
После обновления выполните:

```bash
cd /opt/remnawave   # или ваш $DIR
./reapply-redirect.sh nginx.conf
```

Скрипт идемпотентный: если блок уже есть, он ничего не меняет.

## Вариант для Caddy

Если страницу отдаёт Caddy, а не nginx:

1. Смонтируйте `./redirect:/srv/redirect:ro`.
2. Добавьте `Caddyfile.snippet` **до** `reverse_proxy`, иначе запрос уйдёт
   на страницу подписки и вернётся 502.
3. Проверьте и примените:

```bash
docker compose exec caddy caddy validate --config /etc/caddy/Caddyfile
docker compose up -d caddy
```

## Безопасность

Страница пускает ровно два префикса — `happ://add/<домен>` и
`incy://import/<домен>`. Всё остальное показывает ошибку и никуда не ведёт,
поэтому подставить чужой адрес через параметр `url` нельзя. Не заменяйте
проверку на `includes()` или поиск домена в середине строки — только
проверка с начала строки и с завершающим слэшем.

## Если не работает

| Симптом | Что проверить |
|---|---|
| `404` или пустой ответ | location не вставлен или не смонтирован `./redirect:/srv/redirect:ro` |
| `403` | nginx не может прочитать `redirect.html`; проверьте права `644` |
| Страница пишет «Некорректная ссылка» | `var domain` в `redirect.html` не совпадает с доменом подписки |
| После обновления Remnawave всё сломалось | запустите `reapply-redirect.sh` заново |
