#!/usr/bin/env bash
set -Eeuo pipefail

if [[ ${EUID} -ne 0 ]]; then
    echo "Запустите установщик с sudo." >&2
    exit 1
fi
exec 9>/run/lock/mtproto-install.lock
if ! flock -n 9; then
    echo "Установщик уже выполняется в другом процессе." >&2
    exit 1
fi
PACKAGE_ROOT="${1:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)}"
PACKAGE_ROOT="$(cd -- "$PACKAGE_ROOT" && pwd)"
BASE_DIR="/opt/mtproto"
INSTALL_OWNED=0
KEEP_PARTIAL=0
INSTALL_MARKER="/run/mtproto-install-${BASHPID}.state"

cleanup_failed_install() {
    local result=$?
    if (( result != 0 && INSTALL_OWNED == 1 && KEEP_PARTIAL == 0 )) \
        && [[ -f "$INSTALL_MARKER" && ! -L "$INSTALL_MARKER" ]] \
        && [[ "$(cat "$INSTALL_MARKER" 2>/dev/null || true)" == "telemtproto-fresh-install-v1" ]]; then
        if [[ -L /usr/local/bin/mtproto && "$(readlink -- /usr/local/bin/mtproto)" == "$BASE_DIR/app/mtproto.sh" ]]; then
            rm -f -- /usr/local/bin/mtproto
        fi
        rm -rf -- "$BASE_DIR"
    fi
    return "$result"
}
trap cleanup_failed_install EXIT

if [[ -f /etc/os-release ]]; then
    # shellcheck disable=SC1091
    source /etc/os-release
    if [[ ${ID:-} != "ubuntu" ]] || [[ ${VERSION_ID:-} != "24.04" && ${VERSION_ID:-} != "26.04" ]]; then
        echo "Нужна Ubuntu 24.04 или 26.04; обнаружена ${PRETTY_NAME:-неизвестная система}." >&2
        exit 1
    fi
else
    echo "Не удалось определить операционную систему через /etc/os-release." >&2
    exit 1
fi

for required in \
    "$PACKAGE_ROOT/install.sh" \
    "$PACKAGE_ROOT/version" \
    "$PACKAGE_ROOT/compose.yaml" \
    "$PACKAGE_ROOT/Dockerfile" \
    "$PACKAGE_ROOT/.dockerignore" \
    "$PACKAGE_ROOT/.env" \
    "$PACKAGE_ROOT/.gitignore" \
    "$PACKAGE_ROOT/app/backup.py" \
    "$PACKAGE_ROOT/app/controller.py" \
    "$PACKAGE_ROOT/web/charts.js" \
    "$PACKAGE_ROOT/web/connect.js" \
    "$PACKAGE_ROOT/web/client.py" \
    "$PACKAGE_ROOT/web/diagnostics.py" \
    "$PACKAGE_ROOT/web/history.py" \
    "$PACKAGE_ROOT/web/policy.py" \
    "$PACKAGE_ROOT/web/limits.py" \
    "$PACKAGE_ROOT/web/marketing.js" \
    "$PACKAGE_ROOT/web/notifications.py" \
    "$PACKAGE_ROOT/web/panel.css" \
    "$PACKAGE_ROOT/web/navigation.css" \
    "$PACKAGE_ROOT/web/statistics.css" \
    "$PACKAGE_ROOT/web/tables.css" \
    "$PACKAGE_ROOT/web/access.css" \
    "$PACKAGE_ROOT/web/marketing.css" \
    "$PACKAGE_ROOT/web/settings.css" \
    "$PACKAGE_ROOT/web/dialogs.css" \
    "$PACKAGE_ROOT/web/responsive.css" \
    "$PACKAGE_ROOT/web/panel.js" \
    "$PACKAGE_ROOT/web/preferences.js" \
    "$PACKAGE_ROOT/web/series.py" \
    "$PACKAGE_ROOT/web/tables.js" \
    "$PACKAGE_ROOT/app/filter/handshake.lua" \
    "$PACKAGE_ROOT/web/server.py" \
    "$PACKAGE_ROOT/web/control.py" \
    "$PACKAGE_ROOT/web/config.py" \
    "$PACKAGE_ROOT/web/database.py" \
    "$PACKAGE_ROOT/web/auth.py" \
    "$PACKAGE_ROOT/web/telemt.py" \
    "$PACKAGE_ROOT/web/stats.py" \
    "$PACKAGE_ROOT/web/settings.py" \
    "$PACKAGE_ROOT/web/routes.py" \
    "$PACKAGE_ROOT/web/metrics.py" \
    "$PACKAGE_ROOT/web/updates.py" \
    "$PACKAGE_ROOT/web/changelog.json" \
    "$PACKAGE_ROOT/web/index.html" \
    "$PACKAGE_ROOT/web/cover.html" \
    "$PACKAGE_ROOT/app/setup.sh" \
    "$PACKAGE_ROOT/app/Caddyfile" \
    "$PACKAGE_ROOT/backups/.gitkeep" \
    "$PACKAGE_ROOT/data/.gitkeep" \
    "$PACKAGE_ROOT/telemt/config.toml" \
    "$PACKAGE_ROOT/web/connect.sh" \
    "$PACKAGE_ROOT/web/page.sh" \
    "$PACKAGE_ROOT/app/caddy.sh" \
    "$PACKAGE_ROOT/app/update.sh" \
    "$PACKAGE_ROOT/app/mtproto.sh" \
    "$PACKAGE_ROOT/app/proxy.py" \
    "$PACKAGE_ROOT/app/project.py" \
    "$PACKAGE_ROOT/app/policy.py" \
    "$PACKAGE_ROOT/app/filter/Dockerfile" \
    "$PACKAGE_ROOT/app/filter/entrypoint.sh" \
    "$PACKAGE_ROOT/app/filter/prepare.sh" \
    "$PACKAGE_ROOT/app/filter/profile.lua"; do
    [[ -f "$required" && ! -L "$required" ]] || { echo "В пакете не найден обязательный безопасный файл: $required" >&2; exit 1; }
done

if [[ -e "$BASE_DIR" || -L "$BASE_DIR" ]]; then
    echo "$BASE_DIR уже существует. Установщик не перезаписывает существующие данные." >&2
    echo "Для завершения незаконченной установки запустите: sudo mtproto setup" >&2
    echo "Для обновления используйте: sudo mtproto update" >&2
    exit 1
fi

if [[ -e /usr/local/bin/mtproto && ! -L /usr/local/bin/mtproto ]]; then
    echo "/usr/local/bin/mtproto уже занят другим файлом; отказ от перезаписи." >&2
    exit 1
fi
if [[ -L /usr/local/bin/mtproto ]]; then
    current_target="$(readlink -f -- /usr/local/bin/mtproto || true)"
    if [[ "$current_target" != "$BASE_DIR/app/mtproto.sh" ]]; then
        echo "/usr/local/bin/mtproto уже указывает на другую программу; отказ от изменения." >&2
        exit 1
    fi
fi

if ! exec 3<>/dev/tty 2>/dev/null; then
    echo "Для мастера установки нужен интерактивный терминал." >&2
    exit 1
fi

prompt_value() {
    local label="$1" default="$2" value=""
    if [[ -n "$default" ]]; then
        read -r -p "$label [$default]: " value <&3 || true
        printf '%s' "${value:-$default}"
    else
        read -r -p "$label: " value <&3 || true
        printf '%s' "$value"
    fi
}

DOMAIN="$(prompt_value 'Домен прокси, FakeTLS и панели (например tg.example.com)' '')"
DOMAIN="${DOMAIN,,}"
if [[ ! "$DOMAIN" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]]; then
    echo "Введите публичный домен, например tg.example.com." >&2
    exit 2
fi

PORT="$(prompt_value 'Публичный порт MTProto (для TLS-ALPN обязателен 443)' '443')"
if [[ ! "$PORT" =~ ^[0-9]{1,5}$ ]]; then
    echo "Порт должен быть числом от 1 до 65535." >&2
    exit 2
fi
PORT=$((10#$PORT))
if (( PORT != 443 )); then
    echo "Для выпуска и продления сертификата через TLS-ALPN публичный порт MTProto должен быть 443." >&2
    exit 2
fi

EMAIL="$(prompt_value "E-mail для Let's Encrypt (например admin@example.com)" '')"
if [[ ! "$EMAIL" =~ ^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$ ]]; then
    echo "Введите действующий e-mail, например admin@example.com." >&2
    exit 2
fi
SSH_DEFAULT="$(sshd -T 2>/dev/null | awk '$1 == "port" { print $2; exit }' || true)"
[[ "$SSH_DEFAULT" =~ ^[0-9]{1,5}$ ]] || SSH_DEFAULT=22
SSH_PORT="$(prompt_value 'Порт SSH, чтобы сохранить доступ при включении UFW' "$SSH_DEFAULT")"
if [[ ! "$SSH_PORT" =~ ^[0-9]{1,5}$ ]]; then
    echo "Порт SSH должен быть числом от 1 до 65535." >&2
    exit 2
fi
SSH_PORT=$((10#$SSH_PORT))
if (( SSH_PORT < 1 || SSH_PORT > 65535 )); then
    echo "Порт SSH должен быть от 1 до 65535." >&2
    exit 2
fi
if (( SSH_PORT == PORT || SSH_PORT == 80 || SSH_PORT == 9088 || SSH_PORT == 9090 || SSH_PORT == 9091 || SSH_PORT == 18443 || SSH_PORT == 18444 )); then
    echo "Порт SSH не может совпадать с портом прокси или внутренним портом проекта." >&2
    exit 2
fi

if ! getent ahosts "$DOMAIN" >/dev/null 2>&1; then
    echo "Домен $DOMAIN пока не разрешается в DNS. Настройте A/AAAA на адрес VPS и повторите установку." >&2
    exit 2
fi

python3 - "$PORT" <<'PY'
import errno
import socket
import sys

port = int(sys.argv[1])
for candidate in (80, port):
    families = [(socket.AF_INET, ("0.0.0.0", candidate))]
    if socket.has_ipv6:
        families.append((socket.AF_INET6, ("::", candidate)))
    for family, address in families:
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            sock.bind(address)
        except OSError as exc:
            if family == socket.AF_INET6 and exc.errno in (errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL):
                continue
            label = "HTTP (входящий 80 должен оставаться закрытым)" if candidate == 80 else "MTProto"
            raise SystemExit(f"Порт {candidate}/tcp занят; освободите его перед установкой ({label}).")
        finally:
            sock.close()
PY

if ! command -v curl >/dev/null 2>&1 || ! command -v ufw >/dev/null 2>&1 || ! command -v openssl >/dev/null 2>&1; then
    apt-get update
    missing=()
    command -v curl >/dev/null 2>&1 || missing+=(curl)
    command -v ufw >/dev/null 2>&1 || missing+=(ufw)
    command -v openssl >/dev/null 2>&1 || missing+=(openssl)
    if (( ${#missing[@]} )); then
        DEBIAN_FRONTEND=noninteractive apt-get install -y "${missing[@]}"
    fi
fi

ufw_status="$(ufw status)"
SSH_UFW_ACTION=needs-allow
PROXY_UFW_ACTION=needs-allow
if grep -q '^Status: active' <<<"$ufw_status"; then
    python3 "$PACKAGE_ROOT/app/policy.py" check-denied 80
    SSH_UFW_ACTION="$(python3 "$PACKAGE_ROOT/app/policy.py" check-port "$SSH_PORT")"
    PROXY_UFW_ACTION="$(python3 "$PACKAGE_ROOT/app/policy.py" check-port "$PORT")"
fi
ufw_rule_has_action() {
    local status="$1" wanted_port="$2" wanted_action="$3"
    awk -v wanted_port="$wanted_port" -v wanted_action="$wanted_action" '
        NR <= 2 { next }
        {
            action = ""
            for (j = 2; j <= NF; j++) {
                if ($j == "ALLOW" || $j == "DENY" || $j == "REJECT" || $j == "LIMIT") {
                    action = $j
                    break
                }
            }
            if (action != wanted_action) next
            count = split($1, entries, ",")
            for (i = 1; i <= count; i++) {
                entry = entries[i]
                if (entry ~ /\/udp$/) continue
                sub(/\/tcp$/, "", entry)
                if (entry == wanted_port) found = 1
                if (entry ~ /^[0-9]+:[0-9]+$/) {
                    split(entry, bounds, ":")
                    if (wanted_port + 0 >= bounds[1] + 0 && wanted_port + 0 <= bounds[2] + 0) found = 1
                }
            }
        }
        END { exit !found }
    ' <<<"$status"
}
ufw_rule_is_exact_action() {
    local status="$1" wanted_port="$2" wanted_action="$3"
    awk -v wanted_port="$wanted_port" -v wanted_action="$wanted_action" '
        NR <= 2 { next }
        {
            action = ""
            for (j = 2; j <= NF; j++) {
                if ($j == "ALLOW" || $j == "DENY" || $j == "REJECT" || $j == "LIMIT") {
                    action = $j
                    break
                }
            }
            if (action != wanted_action) next
            count = split($1, entries, ",")
            if (count != 1) next
            if (entries[1] == wanted_port "/tcp") found = 1
        }
        END { exit !found }
    ' <<<"$status"
}
ufw_rule_has_nonexact_action() {
    local status="$1" wanted_port="$2" wanted_action="$3"
    awk -v wanted_port="$wanted_port" -v wanted_action="$wanted_action" '
        NR <= 2 { next }
        {
            action = ""
            for (j = 2; j <= NF; j++) {
                if ($j == "ALLOW" || $j == "DENY" || $j == "REJECT" || $j == "LIMIT") {
                    action = $j
                    break
                }
            }
            if (action != wanted_action) next
            count = split($1, entries, ",")
            for (i = 1; i <= count; i++) {
                raw = entries[i]
                if (raw ~ /\/udp$/) continue
                entry = raw
                sub(/\/tcp$/, "", entry)
                matches = (entry == wanted_port)
                if (entry ~ /^[0-9]+:[0-9]+$/) {
                    split(entry, bounds, ":")
                    matches = (wanted_port + 0 >= bounds[1] + 0 && wanted_port + 0 <= bounds[2] + 0)
                }
                if (matches && raw != wanted_port "/tcp") found = 1
            }
        }
        END { exit !found }
    ' <<<"$status"
}
ufw_rule_has_action "$ufw_status" 80 ALLOW && {
    echo "В UFW уже есть правило, разрешающее 80/tcp (включая диапазоны портов). Исправьте его вручную, затем повторите установку." >&2
    exit 1
}
if ufw_rule_has_nonexact_action "$ufw_status" 80 DENY; then
    echo "UFW блокирует 80/tcp групповым правилом или диапазоном. Создайте отдельное правило deny 80/tcp и повторите установку." >&2
    exit 1
fi

if grep -q '^Status: active' <<<"$ufw_status"; then
    for requested_port in "$SSH_PORT" "$PORT"; do
        if ufw_rule_has_action "$ufw_status" "$requested_port" DENY; then
            echo "UFW явно блокирует ${requested_port}/tcp. Исправьте это правило перед установкой." >&2
            exit 1
        fi
        if [[ "$requested_port" == "$SSH_PORT" ]]; then
            existing_action="$SSH_UFW_ACTION"
        else
            existing_action="$PROXY_UFW_ACTION"
        fi
        if [[ "$existing_action" == "already-allowed" ]]; then
            echo "Сохраняю существующее разрешающее правило для ${requested_port}/tcp."
        else
            ufw allow "${requested_port}/tcp"
        fi
    done
    if ! ufw_rule_is_exact_action "$ufw_status" 80 DENY; then
        ufw deny 80/tcp
    fi
else
    existing_rules="$(ufw show added 2>/dev/null | awk '/^ufw / { print }')"
    if [[ -n "$existing_rules" ]]; then
        echo "UFW выключен, но в нём уже настроены правила. Чтобы не менять существующую политику, включите и проверьте UFW вручную, затем повторите установку." >&2
        exit 1
    fi
    ufw default deny incoming
    ufw default allow outgoing
    ufw allow "${SSH_PORT}/tcp"
    ufw allow "${PORT}/tcp"
    ufw deny 80/tcp
    ufw --force enable
fi

if ! command -v docker >/dev/null 2>&1; then
    echo "Устанавливаю Docker официальным скриптом..."
    curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker.service
docker compose version >/dev/null

mkdir -m 0755 -- "$BASE_DIR"
INSTALL_OWNED=1
printf '%s\n' 'telemtproto-fresh-install-v1' > "$INSTALL_MARKER"
chmod 0600 "$INSTALL_MARKER"
install -d -m 0755 "$BASE_DIR/app" "$BASE_DIR/web" "$BASE_DIR/telemt" "$BASE_DIR/data" "$BASE_DIR/backups"
install -d -m 0755 /var/www/html
while IFS= read -r -d '' package_entry; do
    package_name="${package_entry##*/}"
    case "$package_name" in
        .git|docs|tests) continue ;;
    esac
    cp -a -- "$package_entry" "$BASE_DIR/"
done < <(find "$PACKAGE_ROOT" -mindepth 1 -maxdepth 1 -print0)

python3 - "$BASE_DIR/.env" "$DOMAIN" "$PORT" "$EMAIL" <<'PY'
from pathlib import Path
import os
import secrets
import shlex
import sys
import tempfile

path = Path(sys.argv[1])
domain, port, email = sys.argv[2:]
raw_secret = secrets.token_hex(16)
updates = {
    "PROXY_PORT": port,
    "MTPROTO_LISTEN_PORT": "",
    "PROXY_SECRET": "ee" + raw_secret + domain.lower().encode("utf-8").hex(),
    "TELEMT_SECRET": raw_secret,
    "SERVER_IP": domain,
    "PANEL_DOMAIN": domain,
    "CONNECT_DOMAIN": domain,
    "CONNECT_PUBLIC_URL": "",
    "FAKE_DOMAIN": domain,
    "WEB_PROXY_MODE": "caddy",
    "CADDY_ACME_CA": "",
    "MTPROTO_MASK_HOST": "127.0.0.1",
    "MTPROTO_MASK_PORT": "18443",
    "TELEMT_IMAGE_TAG": "latest",
    "TELEMT_DATA_VOLUME": "mtproto-telemt-data",
    "PROXY_NAME": "MTProto Proxy",
    "PROXY_DESCRIPTION": "",
    "PROXY_LOGO_URL": "",
    "PROXY_COMMENT_LOGO": "0",
    "PROXY_HIDE_TITLE": "0",
    "PROXY_HIDE_LOGO": "0",
    "PROXY_SHOW_AD_LABEL": "0",
    "PROXY_HIDE_CONNECT_BUTTON": "0",
    "PROXY_HIDE_LOADER": "0",
    "PROXY_CONNECT_ANIMATION": "0",
    "PROXY_CONNECT_LABEL": "0",
    "PROXY_CONNECT_ANIMATION_STYLE": "line",
    "PROXY_CONNECT_ANIMATION_POSITION": "bottom",
    "PROXY_SHOW_TELEGRAM_LOGO": "0",
    "PROXY_SHOW_SERVICE_LOGO": "0",
    "PROXY_BACKGROUND_ENABLED": "0",
    "PROXY_BACKGROUND_URL": "",
    "PROXY_BACKGROUND_MODE": "width",
    "PROXY_APPLY_THEME": "0",
    "PROXY_THEME": "standard",
    "PROXY_SHOW_DISCORD_LINK": "0",
    "PROXY_DISCORD_URL": "",
    "PROXY_SHOW_TELEGRAM_LINK": "0",
    "PROXY_TELEGRAM_URL": "",
    "PROXY_PAGE_LAYOUT": "",
    "PANEL_PORT": "9088",
    "PANEL_BIND_ADDRESS": "127.0.0.1",
    "PANEL_COOKIE_NAME": "mtproto_" + secrets.token_hex(8),
    "PANEL_COOKIE_VALUE": secrets.token_urlsafe(32),
    "ACME_EMAIL": email,
    "TELEGRAM_ALERT_TOKEN": "",
    "TELEGRAM_ALERT_CHAT_ID": "",
    "PROJECT_COMMIT": os.environ.get("TELEMPROTO_COMMIT", "local-build"),
}
expected = {
    "PROXY_PORT", "MTPROTO_LISTEN_PORT", "PROXY_SECRET", "TELEMT_SECRET",
    "SERVER_IP", "PANEL_DOMAIN", "CONNECT_DOMAIN", "CONNECT_PUBLIC_URL", "FAKE_DOMAIN",
    "TELEMT_IMAGE_TAG", "TELEMT_DATA_VOLUME", "PROXY_NAME", "PROXY_DESCRIPTION", "PROXY_LOGO_URL",
    "PROXY_COMMENT_LOGO", "PROXY_HIDE_TITLE", "PROXY_HIDE_LOGO", "PROXY_SHOW_AD_LABEL",
    "PROXY_HIDE_CONNECT_BUTTON", "PROXY_HIDE_LOADER", "PROXY_CONNECT_ANIMATION", "PROXY_CONNECT_LABEL",
    "PROXY_CONNECT_ANIMATION_STYLE", "PROXY_CONNECT_ANIMATION_POSITION", "PROXY_SHOW_TELEGRAM_LOGO",
    "PROXY_SHOW_SERVICE_LOGO", "PROXY_BACKGROUND_ENABLED", "PROXY_BACKGROUND_URL", "PROXY_BACKGROUND_MODE",
    "PROXY_APPLY_THEME", "PROXY_THEME", "PROXY_SHOW_DISCORD_LINK", "PROXY_DISCORD_URL",
    "PROXY_SHOW_TELEGRAM_LINK", "PROXY_TELEGRAM_URL", "PROXY_PAGE_LAYOUT", "ACME_EMAIL", "WEB_PROXY_MODE",
    "CADDY_ACME_CA", "PROJECT_COMMIT", "TELEGRAM_ALERT_TOKEN", "TELEGRAM_ALERT_CHAT_ID",
    "MTPROTO_MASK_HOST", "MTPROTO_MASK_PORT", "PANEL_PORT", "PANEL_BIND_ADDRESS", "PANEL_COOKIE_NAME",
    "PANEL_COOKIE_VALUE",
}
lines = path.read_text(encoding="utf-8").splitlines()
output = []
seen = set()
for line in lines:
    if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
        output.append(line)
        continue
    key = line.split("=", 1)[0].strip()
    if key in seen:
        raise SystemExit(f"Duplicate .env key: {key}")
    seen.add(key)
    if key in updates:
        output.append(f"{key}={shlex.quote(updates[key])}")
    else:
        output.append(line)
missing = expected - seen
if missing:
    raise SystemExit("The packaged .env is missing keys: " + ", ".join(sorted(missing)))
fd, temp_name = tempfile.mkstemp(prefix=".env.", dir=str(path.parent))
try:
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as target:
        target.write("\n".join(output) + "\n")
        target.flush()
        os.fsync(target.fileno())
    os.replace(temp_name, path)
    os.chmod(path, 0o600)
finally:
    try:
        os.unlink(temp_name)
    except FileNotFoundError:
        pass
PY
chmod 0700 "$BASE_DIR/data" "$BASE_DIR/backups" "$BASE_DIR/telemt"
chmod 0600 "$BASE_DIR/.env"
chmod 0755 "$BASE_DIR/app/mtproto.sh"
ln -sfn "$BASE_DIR/app/mtproto.sh" /usr/local/bin/mtproto

rm -f -- "$INSTALL_MARKER"
KEEP_PARTIAL=1
install -d -m 0700 "$BASE_DIR/data/caddy" "$BASE_DIR/data/caddy/config"
python3 - "$BASE_DIR" <<'PY'
import sys
from pathlib import Path
web = Path(sys.argv[1]) / "web"
sys.path.insert(0, str(web))
import control
sys.modules["mtproto_control"] = control
import server
server.init_db()
if not server.apply_runtime_config(env=server.load_env(), manage_proxy=False):
    raise SystemExit("Не удалось сгенерировать конфигурацию Telemt и Caddy.")
PY
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" config --quiet
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" build --pull panel filter
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d panel
PANEL_READY=0
for _ in $(seq 1 30); do
    if curl --silent --show-error --fail --max-time 2 http://127.0.0.1:9088/healthz >/dev/null 2>&1; then
        PANEL_READY=1
        break
    fi
    sleep 1
done
if (( PANEL_READY == 0 )); then
    docker logs --tail 100 telemtproto >&2 || true
    echo "Панель не ответила на /healthz. Проверьте: sudo mtproto logs panel" >&2
    exit 1
fi

docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" pull mtproto-mask
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" run --rm --no-deps mtproto-mask \
    caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --force-recreate telemt

TELEMT_READY=0
for _ in $(seq 1 90); do
    telemt_health="$(docker container inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' telemt 2>/dev/null || true)"
    if [[ "$telemt_health" == "healthy" ]]; then
        TELEMT_READY=1
        break
    fi
    sleep 1
done
if (( TELEMT_READY == 0 )); then
    docker logs --tail 100 telemt >&2 || true
    echo "Telemt не перешёл в рабочее состояние; Caddy не запускался." >&2
    echo "Проверьте: sudo mtproto status; sudo mtproto logs telemt" >&2
    exit 1
fi

bash "$BASE_DIR/app/filter/prepare.sh"
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --force-recreate filter
FILTER_READY=0
for _ in $(seq 1 60); do
    if [[ "$(docker container inspect --format '{{.State.Health.Status}}' filter 2>/dev/null || true)" == "healthy" ]]; then
        FILTER_READY=1
        break
    fi
    sleep 1
done
if (( FILTER_READY == 0 )); then
    docker logs --tail 100 filter >&2 || true
    echo "Фильтр MTProto не прошёл проверку здоровья после готовности Telemt; Caddy не запускается." >&2
    exit 1
fi

docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --force-recreate mtproto-mask
MASK_READY=0
for _ in $(seq 1 30); do
    if [[ "$(docker container inspect --format '{{.State.Running}}' caddy 2>/dev/null || true)" == "true" ]]; then
        MASK_READY=1
        break
    fi
    sleep 1
done
if (( MASK_READY == 0 )); then
    docker logs --tail 100 caddy >&2 || true
    echo "Caddy не перешёл в рабочее состояние после готовности Telemt." >&2
    exit 1
fi

CERT_READY=0
for _ in $(seq 1 240); do
    if curl --silent --show-error --fail --max-time 5 \
        --resolve "$DOMAIN:$PORT:127.0.0.1" "https://$DOMAIN:$PORT/healthz" >/dev/null 2>&1; then
        CERT_READY=1
        break
    fi
    if ! docker container inspect --format '{{.State.Running}}' caddy 2>/dev/null | grep -qx true; then
        break
    fi
    sleep 1
done
if (( CERT_READY == 0 )); then
    docker logs --tail 100 caddy >&2 || true
    echo "Caddy не выпустил сертификат через TLS-ALPN на 443/tcp." >&2
    echo "Проверьте DNS, внешний доступ к 443/tcp и повторите: sudo mtproto setup" >&2
    echo "Порт 80 остаётся закрытым; DNS-01 не настраивается." >&2
    exit 1
fi

COVER_TARGET="/var/www/html/index.html"
if [[ -L "$COVER_TARGET" || ( -e "$COVER_TARGET" && ! -f "$COVER_TARGET" ) ]]; then
    echo "Не удалось безопасно заменить $COVER_TARGET: ожидается обычный файл." >&2
    exit 1
fi
if [[ -f "$COVER_TARGET" ]] && ! cmp -s "$BASE_DIR/web/cover.html" "$COVER_TARGET"; then
    COVER_BACKUP="$(mktemp "$BASE_DIR/backups/www-index-before.XXXXXXXX")"
    cp -p -- "$COVER_TARGET" "$COVER_BACKUP"
    chmod 0600 "$COVER_BACKUP"
    echo "Предыдущий сайт сохранён: $COVER_BACKUP"
fi
install -m 0644 "$BASE_DIR/web/cover.html" "$COVER_TARGET"

cat <<EOF

Установка завершена.
- Панель и прокси настроены на $DOMAIN:$PORT.
- Сертификат выпускает и продлевает Caddy через TLS-ALPN на 443/tcp; входящий 80/tcp остаётся закрытым.
- Чтобы прочитать cookie-ссылку первоначального доступа к панели: sudo mtproto access
- Откройте ссылку и создайте администратора в браузере.
- Для меню управления выполните: sudo mtproto
EOF
