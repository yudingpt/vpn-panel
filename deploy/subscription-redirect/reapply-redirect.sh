#!/usr/bin/env bash
# Идемпотентно добавляет location /miniapp/redirect.html в nginx.conf
# Remnawave и перезагружает nginx. Нужен после обновления reverse-proxy:
# установщик eGames создаёт nginx.conf заново и теряет ручные правки.
set -euo pipefail

CONTAINER="${CONTAINER:-remnawave-nginx}"

usage() {
    cat <<'EOF'
Usage: reapply-redirect.sh [nginx.conf] [domain]

Добавляет location = /miniapp/redirect.html в nginx.conf, если его нет,
проверяет конфиг через nginx -t и перезагружает nginx.

Аргументы:
  nginx.conf  путь к конфигу Remnawave
              (по умолчанию определяется по контейнеру remnawave-nginx)
  domain      домен подписок; если не указан, скрипт ищет его в nginx.conf
              (server_name в блоке с proxy_pass http://json)

Переменные окружения:
  CONTAINER   имя nginx-контейнера (по умолчанию remnawave-nginx)

Файл redirect.html и volume ./redirect:/srv/redirect:ro этот скрипт
не создаёт — см. README.md.
EOF
}

case "${1:-}" in
    -h|--help)
        usage
        exit 0
        ;;
esac

if [[ $# -ge 1 ]]; then
    CONF="$1"
else
    DIR=$(docker inspect "$CONTAINER" \
        --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' \
        2>/dev/null || true)
    if [[ -z "$DIR" ]]; then
        echo "Не удалось определить каталог Remnawave по контейнеру $CONTAINER." >&2
        echo "Укажите путь к nginx.conf первым аргументом." >&2
        exit 2
    fi
    CONF="$DIR/nginx.conf"
fi

[[ -f "$CONF" ]] || {
    echo "Нет файла: $CONF" >&2
    exit 2
}

if grep -q 'location = /miniapp/redirect.html' "$CONF"; then
    echo "Блок уже есть в $CONF — ничего не делаю."
    exit 0
fi

if ! docker inspect "$CONTAINER" >/dev/null 2>&1; then
    echo "Контейнер $CONTAINER не найден." >&2
    exit 2
fi

if ! docker exec "$CONTAINER" test -r /srv/redirect/redirect.html; then
    echo "В контейнере $CONTAINER нет /srv/redirect/redirect.html." >&2
    echo "Сначала создайте файл и смонтируйте ./redirect:/srv/redirect:ro." >&2
    exit 2
fi

# Домен подписок — это server_name в блоке, который проксирует запросы
# на upstream json. Так скрипт не зависит от конкретного домена.
detect_domain() {
    awk '
        /^[[:space:]]*server[[:space:]]*\{/ {
            in_block = 1
            name = ""
            is_sub = 0
        }
        in_block && $0 !~ /^[[:space:]]*#/ && $0 ~ /^[[:space:]]*server_name[[:space:]]+/ {
            name = $2
            sub(/;$/, "", name)
        }
        in_block && $0 !~ /^[[:space:]]*#/ && $0 ~ /proxy_pass[[:space:]]+http:\/\/json/ {
            is_sub = 1
        }
        in_block && /^[[:space:]]*}/ {
            if (is_sub && name != "") {
                print name
                exit
            }
            in_block = 0
        }
    ' "$1"
}

if [[ -n "${2:-}" ]]; then
    DOMAIN="$2"
else
    DOMAIN=$(detect_domain "$CONF")
    if [[ -z "$DOMAIN" ]]; then
        echo "Не удалось определить домен подписок в $CONF." >&2
        echo "Укажите его вторым аргументом, например: sub.example.com" >&2
        exit 2
    fi
    echo "Домен подписок: $DOMAIN"
fi

TMP=$(mktemp)
trap 'rm -f "$TMP"' EXIT

if ! awk -v domain="$DOMAIN" '
    $0 !~ /^[[:space:]]*#/ && index($0, "server_name " domain ";") > 0 {
        in_server = 1
        is_ssl = 0
    }
    in_server && $0 ~ /^[[:space:]]*listen[[:space:]]+[^;]*443[[:space:]]+ssl/ {
        is_ssl = 1
    }
    in_server && is_ssl && $0 ~ /^[[:space:]]*location[[:space:]]+\/[[:space:]]*\{/ {
        match($0, /^[[:space:]]*/)
        indent = substr($0, 1, RLENGTH)
        print indent "location = /miniapp/redirect.html {"
        print indent "    alias /srv/redirect/redirect.html;"
        print indent "    default_type text/html;"
        print indent "    charset utf-8;"
        print indent "    add_header Cache-Control \"no-store\";"
        print indent "}"
        print ""
        done = 1
        in_server = 0
        is_ssl = 0
    }
    { print }
    END { if (!done) exit 2 }
' "$CONF" > "$TMP"; then
    echo "Не найден server_name $DOMAIN с listen 443 ssl и location / в $CONF." >&2
    exit 2
fi

BACKUP="${CONF}.bak-$(date +%Y%m%d-%H%M%S)"
cp -a "$CONF" "$BACKUP"
cat "$TMP" > "$CONF"
echo "Обновлён $CONF; бэкап: $BACKUP"

if ! docker exec "$CONTAINER" nginx -t; then
    echo "nginx -t не прошёл — возвращаю бэкап." >&2
    cat "$BACKUP" > "$CONF"
    exit 1
fi

if ! docker exec "$CONTAINER" nginx -s reload; then
    echo "nginx -s reload не удался — возвращаю бэкап." >&2
    cat "$BACKUP" > "$CONF"
    exit 1
fi

echo "nginx перезагружен."
