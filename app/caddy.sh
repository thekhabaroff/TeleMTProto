#!/usr/bin/env bash
set -Eeuo pipefail

if [[ ${EUID} -ne 0 ]]; then
    echo "Запустите переход от root." >&2
    exit 1
fi
BASE_DIR=/opt/mtproto
exec 8>/run/lock/mtproto-caddy-migrate.lock
if ! flock -n 8; then
    echo "Переход на Caddy уже выполняется." >&2
    exit 1
fi

[[ -d "$BASE_DIR" && ! -L "$BASE_DIR" && -f "$BASE_DIR/.env" && ! -L "$BASE_DIR/.env" ]] || {
    echo "Не найдена безопасная установка в $BASE_DIR." >&2
    exit 1
}
if [[ -e "$BASE_DIR/.update-in-progress" || -L "$BASE_DIR/.update-in-progress" ]]; then
    [[ -f "$BASE_DIR/.update-in-progress" && ! -L "$BASE_DIR/.update-in-progress" ]] || {
        echo "Журнал обновления некорректен; переход остановлен." >&2
        exit 1
    }
    journal_commit="$(tr -d '[:space:]' < "$BASE_DIR/.update-in-progress")"
    [[ "$journal_commit" =~ ^([0-9a-f]{40}|[0-9a-f]{64})$ && "$journal_commit" == "${MT_PROTO_UPDATE_COMMIT:-}" ]] || {
        echo "Во время другого обновления переход остановлен." >&2
        exit 1
    }
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="$BASE_DIR/backups/caddy-migration-$STAMP"
install -d -m 0700 "$BACKUP_DIR"
for rel in .env compose telemt/config.toml mask/nginx.conf mask/fullchain.pem mask/privkey.pem mask/deployed-cert.sha256 mask/Caddyfile; do
    source="$BASE_DIR/$rel"
    [[ ! -L "$source" ]] || { echo "Отказ: $source является ссылкой." >&2; exit 1; }
    if [[ -f "$source" ]]; then
        install -d -m 0700 "$BACKUP_DIR/$(dirname -- "$rel")"
        mode=0640
        case "$rel" in .env|telemt/config.toml|mask/privkey.pem|mask/Caddyfile) mode=0600 ;; esac
        install -m "$mode" "$source" "$BACKUP_DIR/$rel"
    fi
done

WAS_TIMER_ENABLED=0
WAS_TIMER_ACTIVE=0
WAS_SERVICE_ACTIVE=0
systemctl is-enabled --quiet mtproto-web-cert-renew.timer && WAS_TIMER_ENABLED=1 || true
systemctl is-active --quiet mtproto-web-cert-renew.timer && WAS_TIMER_ACTIVE=1 || true
systemctl is-active --quiet mtproto-web-cert-renew.service && WAS_SERVICE_ACTIVE=1 || true
MIGRATION_STARTED=0
ROLLING_BACK=0

read_setting() {
    python3 - "$BASE_DIR/.env" "$1" <<'PY'
from pathlib import Path
import shlex, sys
path, key = Path(sys.argv[1]), sys.argv[2]
for line in path.read_text().splitlines():
    if line.startswith(key + "="):
        values = shlex.split(line.split("=", 1)[1], comments=False, posix=True)
        print(values[0] if values else "")
        break
else:
    print("")
PY
}

DOMAIN="$(read_setting SERVER_IP)"
PROXY_PORT="$(read_setting PROXY_PORT)"
OLD_MODE="$(read_setting WEB_PROXY_MODE)"
if [[ "$OLD_MODE" == caddy ]]; then
    echo "Caddy уже указан в .env; переход не требуется."
    exit 0
fi
if [[ "$PROXY_PORT" != 443 ]]; then
    echo "Для TLS-ALPN внешний MTProto-порт должен быть 443; сейчас указан другой порт." >&2
    exit 1
fi
if [[ ! "$DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]]; then
    echo "В .env указан некорректный домен." >&2
    exit 1
fi
if ! getent ahosts "$DOMAIN" >/dev/null 2>&1; then
    echo "Домен $DOMAIN не разрешается в DNS; переход остановлен." >&2
    exit 1
fi
if command -v ufw >/dev/null 2>&1; then
    "$BASE_DIR/scripts/ufw-port-policy.py" check-denied 80
fi
if ss -H -ltn 'sport = :80' | grep -q .; then
    echo "На 80/tcp уже есть слушатель; порт должен оставаться закрытым." >&2
    exit 1
fi

STAGING_PORT=18444
python3 - "$STAGING_PORT" <<'PY'
import socket, sys
port = int(sys.argv[1])
with socket.socket() as sock:
    try:
        sock.bind(("127.0.0.1", port))
    except OSError as exc:
        raise SystemExit(f"Временный loopback-порт {port} занят: {exc}")
PY

restore_legacy() {
    (( ROLLING_BACK )) && return 0
    ROLLING_BACK=1
    trap - ERR INT TERM HUP
    set +e
    echo "Проверка Caddy не прошла; возвращаю Nginx и прежнюю конфигурацию." >&2
    for rel in .env compose telemt/config.toml mask/nginx.conf mask/fullchain.pem mask/privkey.pem mask/deployed-cert.sha256 mask/Caddyfile; do
        if [[ -f "$BACKUP_DIR/$rel" && ! -L "$BACKUP_DIR/$rel" ]]; then
            install -d -m 0755 "$BASE_DIR/$(dirname -- "$rel")"
            mode=0644
            case "$rel" in .env|telemt/config.toml|mask/nginx.conf|mask/privkey.pem|mask/Caddyfile|mask/deployed-cert.sha256) mode=0600 ;; esac
            temporary="$(mktemp "$BASE_DIR/$rel.tmp.XXXXXX")"
            install -m "$mode" "$BACKUP_DIR/$rel" "$temporary"
            mv -f -- "$temporary" "$BASE_DIR/$rel"
        elif [[ "$rel" == mask/Caddyfile ]]; then
            rm -f -- "$BASE_DIR/$rel"
        fi
    done
    docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose" up -d --force-recreate telemt >/dev/null 2>&1 || true
    systemctl daemon-reload >/dev/null 2>&1 || true
    if (( WAS_TIMER_ENABLED )); then systemctl enable mtproto-web-cert-renew.timer >/dev/null 2>&1 || true; fi
    if (( WAS_TIMER_ACTIVE )); then systemctl start mtproto-web-cert-renew.timer >/dev/null 2>&1 || true; fi
    if (( WAS_SERVICE_ACTIVE )); then systemctl start mtproto-web-cert-renew.service >/dev/null 2>&1 || true; fi
    echo "Откат выполнен. Резервная копия: $BACKUP_DIR" >&2
    return 0
}

on_failure() {
    local code=$?
    if (( MIGRATION_STARTED )); then restore_legacy; fi
    exit "$code"
}
trap on_failure ERR
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

MIGRATION_STARTED=1
if (( WAS_TIMER_ACTIVE || WAS_TIMER_ENABLED )); then
    systemctl disable --now mtproto-web-cert-renew.timer
fi
if (( WAS_SERVICE_ACTIVE )); then
    systemctl stop mtproto-web-cert-renew.service
fi

apply_caddy_settings() {
    local port="$1" ca_url="$2"
    python3 - "$BASE_DIR" "$port" "$ca_url" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import server
env = server.load_env()
env["WEB_PROXY_MODE"] = "caddy"
env["MTPROTO_MASK_HOST"] = "127.0.0.1"
env["MTPROTO_MASK_PORT"] = sys.argv[2]
env["CADDY_ACME_CA"] = sys.argv[3]
env.setdefault("CADDY_DATA_VOLUME", "mtproto-caddy-data")
env.setdefault("CADDY_CONFIG_VOLUME", "mtproto-caddy-config")
if not server.apply_runtime_config(env=env, manage_proxy=False):
    raise SystemExit("Не удалось сгенерировать конфигурацию Caddy и Telemt.")
PY
    docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose" config --quiet
    docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose" run --rm --no-deps mtproto-mask \
        caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
}

wait_for_public_site() {
    local expected="$1" timeout_seconds="$2" issuer="" response=""
    for _ in $(seq 1 "$timeout_seconds"); do
        issuer="$(timeout 8 openssl s_client -connect 127.0.0.1:443 -servername "$DOMAIN" -alpn http/1.1 </dev/null 2>/dev/null \
            | openssl x509 -noout -issuer 2>/dev/null || true)"
        response="$(curl --silent --show-error --insecure --max-time 5 \
            --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/healthz" -o /dev/null -w '%{http_code}' 2>/dev/null || true)"
        if [[ "$response" == 200 ]]; then
            if [[ "$expected" == staging && "$issuer" =~ (STAGING|Fake.LE|Pretend.Pear) ]]; then return 0; fi
            if [[ "$expected" == production ]] && curl --silent --show-error --fail --max-time 5 \
                --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/healthz" -o /dev/null 2>/dev/null; then
                return 0
            fi
        fi
        if ! docker inspect --format '{{.State.Running}}' mtproto-mask 2>/dev/null | grep -qx true; then
            break
        fi
        sleep 1
    done
    echo "Caddy не подтвердил доступность публичного сайта/сертификата ($expected)." >&2
    docker logs --tail 100 mtproto-mask >&2 || true
    return 1
}

start_telemt_before_mask() {
    local ready=0
    docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose" up -d --force-recreate telemt
    for _ in $(seq 1 90); do
        if [[ "$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' telemt 2>/dev/null || true)" == "healthy" ]]; then
            ready=1
            break
        fi
        sleep 1
    done
    if (( ready == 0 )); then
        docker logs --tail 100 telemt >&2 || true
        echo "Telemt не перешёл в рабочее состояние; Caddy не запускался." >&2
        return 1
    fi
    docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose" up -d --force-recreate mtproto-mask
}

echo "Проверяю TLS-ALPN на временном loopback-порту $STAGING_PORT; порт 80 остаётся закрытым."
apply_caddy_settings "$STAGING_PORT" "https://acme-staging-v02.api.letsencrypt.org/directory"
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose" pull mtproto-mask
start_telemt_before_mask
wait_for_public_site staging 240

echo "Staging-сертификат получен через публичный 443. Запрашиваю рабочий сертификат Let's Encrypt."
apply_caddy_settings "$STAGING_PORT" ""
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose" up -d --force-recreate mtproto-mask
wait_for_public_site production 300

systemctl disable --now mtproto-web-cert-renew.timer >/dev/null 2>&1 || true
systemctl stop mtproto-web-cert-renew.service >/dev/null 2>&1 || true
systemctl daemon-reload
if ss -H -ltn 'sport = :80' | grep -q .; then
    echo "На 80/tcp неожиданно появился слушатель после перехода." >&2
    false
fi

trap - ERR INT TERM HUP
MIGRATION_STARTED=0
echo "Переход завершён: Telemt остался на $DOMAIN:443, внутренний Caddy слушает loopback:$STAGING_PORT."
echo "Caddy автоматически обслуживает и продлевает сертификат; Certbot timer выключен."
echo "Резервная копия Nginx и прежней конфигурации: $BACKUP_DIR"
