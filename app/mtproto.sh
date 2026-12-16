#!/usr/bin/env bash
set -Eeuo pipefail

BASE_DIR="/opt/mtproto"
SELF="$(readlink -f -- "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")"
TMP_DIR=""

cleanup() {
    local result=$?
    trap - EXIT
    if [[ -n "$TMP_DIR" && -d "$TMP_DIR" ]]; then
        rm -rf -- "$TMP_DIR"
    fi
    exit "$result"
}
trap cleanup EXIT

if [[ ${EUID} -ne 0 ]]; then
    if command -v sudo >/dev/null 2>&1; then
        exec sudo "$SELF" "$@"
    fi
    echo "Для управления Telemtproto нужны права root." >&2
    exit 1
fi

if [[ ! -s "$BASE_DIR/.env" || ! -f "$BASE_DIR/app/update.sh" ]]; then
    echo "Telemtproto не установлен в $BASE_DIR." >&2
    exit 1
fi

read_env() {
    python3 - "$BASE_DIR/.env" "$1" <<'PY'
from pathlib import Path
import shlex
import sys

path, wanted = Path(sys.argv[1]), sys.argv[2]
for line in path.read_text().splitlines():
    if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
        continue
    key, value = line.split("=", 1)
    if key.strip() == wanted:
        parts = shlex.split(value, comments=False, posix=True)
        print(parts[0] if parts else "")
        break
PY
}

print_help() {
    cat <<'EOF'
Управление Telemtproto:
  mtproto                 открыть меню
  mtproto status          показать состояние панели и прокси
  mtproto logs controller журналы контроллера
  mtproto logs panel      журналы панели
  mtproto logs telemt     журналы прокси
  mtproto logs filter       журналы Фильтр MTProto
  mtproto panel restart   перезапустить только панель
  mtproto proxy start     включить прокси
  mtproto proxy stop      приостановить новые подключения, сохранив HTTPS
  mtproto proxy restart   перезапустить прокси
  mtproto setup           перегенерировать конфигурацию и запустить сервисы
  mtproto cert status     показать состояние сертификата Caddy
  mtproto access          собрать ссылку первого входа из .env
  mtproto backup create|list создать копию или показать список
  mtproto backup verify ID проверить копию
  mtproto restore ID --check проверить план восстановления
  mtproto restore ID      восстановить после подтверждения
  mtproto restore --recover завершить прерванный откат
  mtproto update          обновить код панели из master
  mtproto help            показать эту справку
EOF
}

show_status() {
    local domain port panel_port panel_state telemt_state mask_state filter_state health cert
    domain="$(read_env PANEL_DOMAIN)"
    port="$(read_env PROXY_PORT)"
    panel_port="$(read_env PANEL_PORT)"
    [[ -n "$panel_port" ]] || panel_port=9088
    panel_state="не установлен"
    telemt_state="не установлен"
    mask_state="не установлен"
    filter_state="не установлен"
    if command -v docker >/dev/null 2>&1; then
        panel_state="$(docker container inspect --format '{{.State.Status}}{{if .State.Health}} / {{.State.Health.Status}}{{end}}' telemtproto 2>/dev/null || printf 'не установлен')"
        telemt_state="$(docker container inspect --format '{{.State.Status}}{{if .State.Health}} / {{.State.Health.Status}}{{end}}' telemt 2>/dev/null || printf 'не установлен')"
        mask_state="$(docker container inspect --format '{{.State.Status}}' caddy 2>/dev/null || printf 'не установлен')"
        filter_state="$(docker container inspect --format '{{.State.Status}}{{if .State.Health}} / {{.State.Health.Status}}{{end}}' filter 2>/dev/null || printf 'не установлен')"
    fi
    health="не отвечает"
    if command -v curl >/dev/null 2>&1 && curl -fsS --max-time 3 "http://127.0.0.1:${panel_port}/healthz" >/dev/null 2>&1; then
        health="отвечает"
    fi
    printf 'Панель: %s; HTTP health: %s\n' "$panel_state" "$health"
    printf 'Контроллер: %s\n' "$(docker container inspect --format '{{.State.Status}}{{if .State.Health}} / {{.State.Health.Status}}{{end}}' controller 2>/dev/null || printf 'не установлен')"
    printf 'Прокси: %s на %s:%s\n' "$telemt_state" "$domain" "$port"
    printf 'Фильтр MTProto: %s\n' "$filter_state"
    printf 'Caddy-маскировщик: %s\n' "$mask_state"
    cert="$(timeout 8 openssl s_client -connect "127.0.0.1:${port}" -servername "$domain" -alpn http/1.1 </dev/null 2>/dev/null \
        | openssl x509 -noout -enddate 2>/dev/null || true)"
    printf 'Публичный сертификат: %s\n' "${cert:-не получен/не читается}"
    if command -v ufw >/dev/null 2>&1; then
        printf 'UFW: %s\n' "$(ufw status 2>/dev/null | sed -n '1p')"
    fi
}

show_cert_status() {
    local domain port info
    domain="$(read_env SERVER_IP)"
    port="$(read_env PROXY_PORT)"
    [[ -n "$port" ]] || port=443
    info="$(timeout 8 openssl s_client -connect "127.0.0.1:${port}" -servername "$domain" -alpn http/1.1 </dev/null 2>/dev/null \
        | openssl x509 -noout -subject -issuer -dates 2>/dev/null || true)"
    if [[ -n "$info" ]]; then
        printf '%s\n' "$info"
    else
        echo "Caddy пока не отдаёт сертификат для $domain:$port."
        echo "Проверьте: sudo mtproto logs caddy"
        return 1
    fi
}

show_logs() {
    case "${1:-panel}" in
        controller) docker logs --tail 100 controller ;;
        panel) docker logs --tail 100 telemtproto ;;
        telemt) docker logs --tail 100 telemt ;;
        caddy|mask) docker logs --tail 100 caddy ;;
        filter) docker logs --tail 100 filter ;;
        *) echo "Выберите журнал: panel, controller, telemt, filter или caddy." >&2; return 2 ;;
    esac
}

resume_setup() {
    local panel_port ready=0 domain proxy_port telemt_ready=0 filter_ready=0 mask_ready=0
    python3 - "$BASE_DIR" <<'PY'
import sys
from pathlib import Path
web = Path(sys.argv[1]) / "web"
sys.path.insert(0, str(web))
import control
sys.modules["mtproto_control"] = control
import server
env = server.load_env()
if env.get("WEB_PROXY_MODE") != "caddy":
    raise SystemExit("Установка ещё не перешла на Caddy; выполните обновление проекта.")
if not server.apply_runtime_config(env=env, manage_proxy=False):
    raise SystemExit("Не удалось сгенерировать конфигурацию Telemt и Caddy.")
PY
    docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" config --quiet
    docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" run --rm --no-deps mtproto-mask \
        caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
    docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" build --pull panel filter
    docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d panel
    docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --force-recreate telemt
    for _ in $(seq 1 90); do
        if [[ "$(docker container inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' telemt 2>/dev/null || true)" == "healthy" ]]; then
            telemt_ready=1
            break
        fi
        sleep 1
    done
    if (( telemt_ready == 0 )); then
        docker logs --tail 100 telemt >&2 || true
        echo "Telemt не перешёл в рабочее состояние; Caddy не запускался." >&2
        return 1
    fi
    if docker container inspect mtproto-filter >/dev/null 2>&1 \
        && [[ "$(docker container inspect --format '{{.State.Running}}' mtproto-filter 2>/dev/null || true)" == "true" ]]; then
        docker stop --time 15 mtproto-filter >/dev/null
    fi
    filter_status="$(docker container inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' filter 2>/dev/null || true)"
    if [[ "$filter_status" != "healthy" ]]; then
        if [[ "$(docker container inspect --format '{{.State.Running}}' filter 2>/dev/null || true)" == "true" ]]; then
            docker stop --time 15 filter >/dev/null
        fi
        bash "$BASE_DIR/app/filter/prepare.sh"
    fi
    docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --force-recreate filter
    for _ in $(seq 1 60); do
        if [[ "$(docker container inspect --format '{{.State.Health.Status}}' filter 2>/dev/null || true)" == "healthy" ]]; then
            filter_ready=1
            break
        fi
        sleep 1
    done
    if (( filter_ready == 0 )); then
        docker logs --tail 100 filter >&2 || true
        echo "Фильтр MTProto не прошёл проверку здоровья; Caddy не запускается." >&2
        return 1
    fi
    docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --force-recreate mtproto-mask
    for _ in $(seq 1 30); do
        if [[ "$(docker container inspect --format '{{.State.Running}}' caddy 2>/dev/null || true)" == "true" ]]; then
            mask_ready=1
            break
        fi
        sleep 1
    done
    if (( mask_ready == 0 )); then
        docker logs --tail 100 caddy >&2 || true
        echo "Caddy не перешёл в рабочее состояние после готовности Telemt." >&2
        return 1
    fi
    panel_port="$(read_env PANEL_PORT)"
    [[ "$panel_port" =~ ^[0-9]{1,5}$ ]] || panel_port=9088
    for _ in $(seq 1 30); do
        if curl --silent --show-error --fail --max-time 2 "http://127.0.0.1:${panel_port}/healthz" >/dev/null 2>&1; then
            ready=1
            break
        fi
        sleep 1
    done
    if (( ready == 0 )); then
        docker logs --tail 100 telemtproto >&2 || true
        echo "Панель не ответила на /healthz. Проверьте: sudo mtproto logs panel" >&2
        return 1
    fi
    domain="$(read_env SERVER_IP)"
    proxy_port="$(read_env PROXY_PORT)"
    [[ -n "$proxy_port" ]] || proxy_port=443
    for _ in $(seq 1 240); do
        if curl --silent --show-error --fail --max-time 5 \
            --resolve "$domain:$proxy_port:127.0.0.1" "https://$domain:$proxy_port/healthz" >/dev/null 2>&1; then
            echo "Панель, прокси и Caddy готовы; порт 80 остаётся закрытым."
            return 0
        fi
        sleep 1
    done
    docker logs --tail 100 caddy >&2 || true
    echo "Caddy не подтвердил HTTPS через TLS-ALPN. DNS-01 не включён." >&2
    return 1
}

show_access() {
    python3 - "$BASE_DIR" <<'PY'
from pathlib import Path
import sys
base = Path(sys.argv[1])
sys.path.insert(0, str(base / "web"))
import config
config.ENV_FILE = base / ".env"
from auth import panel_access_url
url = panel_access_url(config.load_env())
if not url:
    raise SystemExit("В .env не заполнены PANEL_DOMAIN и параметры входной cookie.")
print(url)
PY
}

update_project() (
    set -Eeuo pipefail
    # app/update.sh owns the lock for the entire migration transaction.
    local current_commit="$(read_env PROJECT_COMMIT)" new_commit="" temp_dir=""
    temp_dir="$(mktemp -d /tmp/telemtproto-update.XXXXXX)"
    chmod 0700 "$temp_dir"
    trap 'rm -rf -- "$temp_dir"' EXIT
    if [[ "$current_commit" == local-* ]]; then
        echo "Текущая версия собрана локально. Сначала опубликуйте её в GitHub master; обновлять её кодом старого master небезопасно." >&2
        exit 1
    fi
    echo "Получаю текущий master и проверяю архив..."
    if ! new_commit="$(python3 "$BASE_DIR/app/project.py" --output "$temp_dir/source")"; then
        exit 1
    fi
    if [[ ! -f "$temp_dir/source/compose.yaml" ]] \
        || [[ ! -f "$temp_dir/source/app/Caddyfile" ]] \
        || [[ ! -f "$temp_dir/source/telemt/config.toml" ]] \
        || ! grep -Fq 'image: telemtproto:latest' "$temp_dir/source/compose.yaml" \
        || ! grep -Fq 'COPY web/ /app/' "$temp_dir/source/Dockerfile"; then
        echo "В GitHub master ещё не опубликована версия с новой структурой проекта. Сначала опубликуйте её, затем повторите обновление." >&2
        exit 1
    fi
    if [[ "$new_commit" == "$current_commit" ]]; then
        echo "Установлен последний commit master: ${new_commit:0:12}."
        exit 0
    fi
    echo "Устанавливаю commit ${new_commit:0:12}; настройки, база и сертификаты сохраняются."
    if ! bash "$temp_dir/source/app/update.sh" "$temp_dir/source" "$new_commit"; then
        echo "Обновление проекта завершилось ошибкой." >&2
        exit 1
    fi
    echo "Код панели обновлён. Образ Telemt не изменялся."
)

run_command() {
    case "${1:-menu}" in
        menu) return 0 ;;
        status) show_status ;;
        logs) show_logs "${2:-panel}" ;;
        panel)
            if [[ "${2:-}" == "restart" ]]; then
                docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" restart panel
                echo "Панель перезапущена."
            else
                echo "Использование: mtproto panel restart" >&2
                return 2
            fi
            ;;
        proxy)
            case "${2:-}" in
                start|stop|restart) python3 "$BASE_DIR/app/proxy.py" "${2}" ;;
                *) echo "Использование: mtproto proxy {start|stop|restart}" >&2; return 2 ;;
            esac
            ;;
        setup) resume_setup ;;
        cert)
            if [[ "${2:-status}" == "status" ]]; then show_cert_status
            else echo "Использование: mtproto cert status" >&2; return 2; fi
            ;;
        access) show_access ;;
        backup)
            case "${2:-}" in
                create|list|verify) python3 "$BASE_DIR/app/backup.py" "${@:2}" ;;
                *) print_help >&2; return 2 ;;
            esac ;;
        restore) python3 "$BASE_DIR/app/backup.py" "$@" ;;
        update) update_project ;;
        help|-h|--help) print_help ;;
        *) print_help >&2; return 2 ;;
    esac
}

if [[ "${1:-menu}" != "menu" ]]; then
    run_command "$@"
    exit $?
fi

if [[ ! -r /dev/tty ]]; then
    print_help
    echo "Интерактивное меню доступно только в терминале." >&2
    exit 2
fi
if ! exec 3<>/dev/tty 2>/dev/null; then
    print_help
    echo "Не удалось открыть управляющий терминал." >&2
    exit 2
fi

ORIGINAL_STTY="$(stty -g <&3)"
restore_terminal() {
    if [[ -n "${ORIGINAL_STTY:-}" ]]; then
        stty "$ORIGINAL_STTY" <&3 2>/dev/null || true
        printf '\033[?25h' >&3 2>/dev/null || true
    fi
}
trap restore_terminal EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

MENU_ITEMS=(
    "Статус панели, прокси и сертификата"
    "Журнал панели"
    "Журнал Telemt"
    "Перезапустить панель"
    "Включить прокси"
    "Приостановить новые подключения, сохранив HTTPS"
    "Продолжить первичную HTTPS-настройку"
    "Проверить сертификат Caddy"
    "Обновить код панели из GitHub"
    "Показать ссылку первого входа"
)
MENU_INDEX=0

set_menu_mode() {
    stty -icanon -echo min 1 time 0 <&3
    printf '\033[?25l' >&3
}

pause_for_enter() {
    restore_terminal
    printf '\nНажмите Enter, чтобы вернуться в меню...' >&3
    IFS= read -r _ <&3 || true
    set_menu_mode
}

menu_action() {
    case "$1" in
        0) show_status ;;
        1) show_logs panel ;;
        2) show_logs telemt ;;
        3) docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" restart panel && echo "Панель перезапущена." ;;
        4) python3 "$BASE_DIR/app/proxy.py" start ;;
        5) python3 "$BASE_DIR/app/proxy.py" stop ;;
        6) resume_setup ;;
        7) show_cert_status ;;
        8) update_project ;;
        9) show_access ;;
    esac
}

set_menu_mode
while true; do
    printf '\033[2J\033[H' >&3
    printf '\033[1mTelemtproto — управление сервером\033[0m\n\n' >&3
    for i in "${!MENU_ITEMS[@]}"; do
        number=$((i + 1))
        (( i == 9 )) && number=0
        if (( i == MENU_INDEX )); then
            printf '  \033[36m> %s. %s\033[0m\n' "$number" "${MENU_ITEMS[$i]}" >&3
        else
            printf '    %s. %s\n' "$number" "${MENU_ITEMS[$i]}" >&3
        fi
    done
    printf '\nСтрелки и Enter — выбор; цифра — быстрый выбор; Esc — выход.\n' >&3

    key=""
    if ! IFS= read -r -s -N 1 -t 1 key <&3; then
        continue
    fi
    case "$key" in
        $'\x1b')
            sequence=""
            if IFS= read -r -s -N 1 -t 0.12 sequence <&3; then
                case "$sequence" in
                    '['|'O')
                        direction=""
                        IFS= read -r -s -N 1 -t 0.12 direction <&3 || true
                        case "$direction" in
                            A) MENU_INDEX=$(((MENU_INDEX + ${#MENU_ITEMS[@]} - 1) % ${#MENU_ITEMS[@]})) ;;
                            B) MENU_INDEX=$(((MENU_INDEX + 1) % ${#MENU_ITEMS[@]})) ;;
                        esac
                        ;;
                esac
            else
                break
            fi
            ;;
        $'\r'|$'\n')
            restore_terminal
            printf '\033[2J\033[H'
            action_result=0
            menu_action "$MENU_INDEX" || action_result=$?
            if (( action_result != 0 )); then
                printf '\nДействие завершилось с ошибкой (код %s).\n' "$action_result"
            fi
            pause_for_enter
            ;;
        0) MENU_INDEX=9 ;;
        [1-9]) MENU_INDEX=$((10#$key - 1)) ;;
    esac
done
