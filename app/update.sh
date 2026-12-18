#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

if [[ ${EUID} -ne 0 ]]; then
    echo "Запустите обновление от root." >&2
    exit 1
fi

PACKAGE_ROOT="${1:-}"
NEW_COMMIT="${2:-local-build}"
[[ -n "$PACKAGE_ROOT" && -d "$PACKAGE_ROOT" ]] || {
    echo "Укажите каталог пакета TeleMTProto." >&2
    exit 2
}
PACKAGE_ROOT="$(cd -- "$PACKAGE_ROOT" && pwd -P)"
BASE_DIR="/opt/mtproto"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)-$$"
BACKUP_DIR="$BASE_DIR/backups/structure-migration-$STAMP"
OLD_COMPOSE=""
OLD_CLI_TARGET=""
OLD_CLI_PRESENT=0
OLD_PANEL_CONTAINER=""
OLD_PANEL_IMAGE=""
OLD_PANEL_IMAGE_REF=""
OLD_PANEL_RUNNING=0
OLD_PANEL_TAG_PRESENT=0
OLD_PANEL_TAG_IMAGE=""
OLD_PANEL_LEGACY_TAG_IMAGE=""
OLD_MEKO_IMAGE=""
OLD_FILTER_IMAGE=""
OLD_MASK_CONTAINER=""
OLD_MASK_IMAGE=""
OLD_MASK_IMAGE_REF=""
OLD_MASK_RUNNING=0
OLD_FILTER_RUNNING=0
OLD_FILTER_CONTAINER=""
OLD_FILTER_SERVICE=""
OLD_FILTER_IMAGE_REF=""
OLD_FILTER_MODULE_PRESENT=0
OLD_FILTER_TAG_PRESENT=0
OLD_FILTER_TAG_IMAGE=""
OLD_FILTER_MODULES_FILE_PRESENT=0
OLD_FILTER_SYSCTL_FILE_PRESENT=0
OLD_CADDY_DATA_VOLUME=""
OLD_CADDY_CONFIG_VOLUME=""
OLD_CADDY_NESTED_CONFIG_PRESENT=0
DB_SOURCE_REL=""
MUTATION_STARTED=0
COMMITTED=0
COVER_TARGET="/var/www/html/index.html"
COVER_TARGET_EXISTED=0
COVER_DIR_EXISTED=0
COVER_SYNC_STARTED=0
COVER_TEMP=""

if [[ ! "$NEW_COMMIT" =~ ^([0-9a-f]{40}|[0-9a-f]{64}|local-[A-Za-z0-9._-]+)$ ]]; then
    echo "SHA коммита должен содержать 40 или 64 шестнадцатеричных символа." >&2
    exit 2
fi
[[ -d "$BASE_DIR" && ! -L "$BASE_DIR" && -f "$BASE_DIR/.env" && ! -L "$BASE_DIR/.env" ]] || {
    echo "Не найдена установленная конфигурация $BASE_DIR/.env." >&2
    exit 1
}
exec 8>/run/lock/mtproto-update.lock
if ! flock -n 8; then
    echo "Обновление уже выполняется в другом процессе." >&2
    exit 1
fi

for rel in \
    .dockerignore .gitignore compose.yaml Dockerfile install.sh version \
    app/Caddyfile app/mtproto.sh app/project.py app/setup.sh app/update.sh app/caddy.sh app/proxy.py app/policy.py \
    app/backup.py app/controller.py web/charts.js \
    web/connect.js web/client.py web/diagnostics.py \
    web/history.py web/policy.py web/limits.py \
    web/marketing.js web/notifications.py web/panel.css \
    web/navigation.css web/statistics.css web/tables.css web/access.css \
    web/marketing.css web/settings.css web/dialogs.css web/responsive.css \
    web/panel.js web/preferences.js web/series.py \
    web/tables.js \
    web/server.py web/control.py web/config.py web/database.py web/auth.py web/telemt.py web/stats.py \
    web/settings.py web/routes.py web/metrics.py web/updates.py web/changelog.json web/index.html web/cover.html web/connect.sh web/page.sh \
    telemt/config.toml data/.gitkeep backups/.gitkeep \
    app/filter/Dockerfile app/filter/entrypoint.sh app/filter/prepare.sh \
    app/filter/profile.lua app/filter/handshake.lua; do
    source="$PACKAGE_ROOT/$rel"
    [[ -f "$source" && ! -L "$source" ]] || {
        echo "В пакете не найден безопасный обязательный файл: $rel" >&2
        exit 1
    }
done

# The panel and controller communicate over one shared Unix-socket volume.
# Reject mismatched archives before creating backups or changing live services.
if ! PACKAGE_SERVICES="$(docker compose --env-file "$BASE_DIR/.env" -f "$PACKAGE_ROOT/compose.yaml" config --services 2>/dev/null)"; then
    echo "Не удалось проверить Compose-файл из архива; обновление отменено до изменения служб." >&2
    exit 1
fi
if ! grep -Fxq controller <<<"$PACKAGE_SERVICES" \
    || ! grep -Fxq panel <<<"$PACKAGE_SERVICES" \
    || [[ "$(grep -Ec '^[[:space:]]+- control:/run/mtproto(:ro)?$' "$PACKAGE_ROOT/compose.yaml" || true)" -lt 2 ]] \
    || ! awk '
        /^  panel:$/ { in_panel=1; next }
        in_panel && /^  [[:alnum:]_-]+:$/ { in_panel=0; in_dep=0 }
        in_panel && /^    depends_on:$/ { in_dep=1; next }
        in_panel && in_dep && /^      controller:$/ { has_controller=1 }
        in_panel && in_dep && /^        condition: service_healthy$/ { waits_for_health=1 }
        END { exit !(has_controller && waits_for_health) }
    ' "$PACKAGE_ROOT/compose.yaml"; then
    echo "В архиве не согласованы panel и controller: нужны сервисы, общий том control:/run/mtproto и ожидание controller health. Обновление отменено до изменения служб." >&2
    exit 1
fi
if ! grep -Fqx 'COPY app/controller.py app/backup.py /app/' "$PACKAGE_ROOT/Dockerfile"; then
    echo "Dockerfile из архива не копирует controller.py и backup.py в образ; обновление отменено до изменения служб." >&2
    exit 1
fi

if [[ -L /var/www/html || ( -e /var/www/html && ! -d /var/www/html ) ]]; then
    echo "Каталог /var/www/html занят ссылкой или не является каталогом; обновление отменено." >&2
    exit 1
fi
if [[ -d /var/www/html ]]; then
    COVER_DIR_EXISTED=1
fi
if [[ -L "$COVER_TARGET" || ( -e "$COVER_TARGET" && ! -f "$COVER_TARGET" ) ]]; then
    echo "$COVER_TARGET занят ссылкой или не является обычным файлом; обновление отменено." >&2
    exit 1
fi
if [[ -f "$COVER_TARGET" ]]; then
    COVER_TARGET_EXISTED=1
fi
for rel in .env compose.yaml compose docker-compose.yml app web data telemt; do
    target="$BASE_DIR/$rel"
    [[ ! -L "$target" ]] || {
        echo "Отказ: установленный путь $target является символической ссылкой." >&2
        exit 1
    }
done
for path in "$BASE_DIR/data/caddy" "$BASE_DIR/data/caddy-config" "$BASE_DIR/data/caddy/config" \
    "$BASE_DIR/data/caddy/caddy" "$BASE_DIR/data/caddy/config/caddy"; do
    [[ ! -L "$path" ]] || {
        echo "Отказ: путь $path является символической ссылкой." >&2
        exit 1
    }
    [[ ! -e "$path" || -d "$path" ]] || {
        echo "Отказ: путь $path существует, но не является каталогом." >&2
        exit 1
    }
done
[[ -d "$BASE_DIR/data/caddy/config" ]] && OLD_CADDY_NESTED_CONFIG_PRESENT=1
[[ -d "$BASE_DIR/app/filter" && ! -L "$BASE_DIR/app/filter" ]] && OLD_FILTER_MODULE_PRESENT=1

if [[ -e /usr/local/bin/mtproto || -L /usr/local/bin/mtproto ]]; then
    if [[ -L /usr/local/bin/mtproto ]]; then
        OLD_CLI_PRESENT=1
        OLD_CLI_TARGET="$(readlink -- /usr/local/bin/mtproto)"
        case "$OLD_CLI_TARGET" in
            "$BASE_DIR/scripts/mtproto"|"$BASE_DIR/app/mtproto.sh") ;;
            *)
                echo "/usr/local/bin/mtproto указывает на посторонний файл; отказываюсь его заменять." >&2
                exit 1
                ;;
        esac
    else
        echo "/usr/local/bin/mtproto уже занят обычным файлом; отказываюсь его заменять." >&2
        exit 1
    fi
fi

if [[ -f "$BASE_DIR/compose" && ! -L "$BASE_DIR/compose" ]]; then
    OLD_COMPOSE="$BASE_DIR/compose"
elif [[ -f "$BASE_DIR/docker-compose.yml" && ! -L "$BASE_DIR/docker-compose.yml" ]]; then
    OLD_COMPOSE="$BASE_DIR/docker-compose.yml"
elif [[ -f "$BASE_DIR/compose.yaml" && ! -L "$BASE_DIR/compose.yaml" ]]; then
    OLD_COMPOSE="$BASE_DIR/compose.yaml"
fi
[[ -n "$OLD_COMPOSE" ]] || {
    echo "Не найден прежний Compose-файл; обновление остановлено." >&2
    exit 1
}

# Only migrate containers that belong to this exact Compose installation.
OLD_CONTROLLER_RUNNING=0
controller_owned() {
    local labels
    labels="$(docker container inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}|{{ index .Config.Labels "com.docker.compose.service" }}|{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' controller 2>/dev/null)" || return 1
    [[ "$labels" == "mtproto|controller|$BASE_DIR" ]]
}
if docker container inspect controller >/dev/null 2>&1; then
    controller_owned || { echo "Имя controller занято другим проектом." >&2; exit 1; }
    if [[ "$(docker container inspect --format '{{.State.Running}}' controller)" == true ]]; then
        OLD_CONTROLLER_RUNNING=1
    fi
fi

for candidate in telemtproto mtproto-panel; do
    if docker container inspect "$candidate" >/dev/null 2>&1; then
        candidate_project="$(docker container inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' "$candidate" 2>/dev/null || true)"
        candidate_service="$(docker container inspect --format '{{ index .Config.Labels "com.docker.compose.service" }}' "$candidate" 2>/dev/null || true)"
        candidate_dir="$(docker container inspect --format '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' "$candidate" 2>/dev/null || true)"
        if [[ "$candidate_project" != mtproto || "$candidate_service" != panel || "$candidate_dir" != "$BASE_DIR" ]]; then
            echo "Контейнер $candidate уже занят другой установкой; переименование панели отменено без изменений." >&2
            exit 1
        fi
        if [[ -n "$OLD_PANEL_CONTAINER" ]]; then
            echo "Одновременно найдены контейнеры telemtproto и mtproto-panel. Устраните неоднозначность вручную; службы не изменены." >&2
            exit 1
        fi
        OLD_PANEL_CONTAINER="$candidate"
        [[ "$(docker container inspect --format '{{.State.Running}}' "$candidate" 2>/dev/null || true)" == true ]] && OLD_PANEL_RUNNING=1
        OLD_PANEL_IMAGE="$(docker container inspect --format '{{.Image}}' "$candidate" 2>/dev/null || true)"
        OLD_PANEL_IMAGE_REF="$(docker container inspect --format '{{.Config.Image}}' "$candidate" 2>/dev/null || true)"
    fi
done

for candidate in caddy mtproto-mask; do
    if docker container inspect "$candidate" >/dev/null 2>&1; then
        candidate_project="$(docker container inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' "$candidate" 2>/dev/null || true)"
        candidate_service="$(docker container inspect --format '{{ index .Config.Labels "com.docker.compose.service" }}' "$candidate" 2>/dev/null || true)"
        candidate_dir="$(docker container inspect --format '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' "$candidate" 2>/dev/null || true)"
        if [[ "$candidate_project" != mtproto || "$candidate_service" != mtproto-mask || "$candidate_dir" != "$BASE_DIR" ]]; then
            echo "Контейнер $candidate уже занят другой установкой; переименование Caddy отменено без изменений." >&2
            exit 1
        fi
        if [[ -n "$OLD_MASK_CONTAINER" ]]; then
            echo "Одновременно найдены контейнеры caddy и mtproto-mask. Устраните неоднозначность вручную; службы не изменены." >&2
            exit 1
        fi
        OLD_MASK_CONTAINER="$candidate"
        [[ "$(docker container inspect --format '{{.State.Running}}' "$candidate" 2>/dev/null || true)" == true ]] && OLD_MASK_RUNNING=1
        OLD_MASK_IMAGE="$(docker container inspect --format '{{.Image}}' "$candidate" 2>/dev/null || true)"
        OLD_MASK_IMAGE_REF="$(docker container inspect --format '{{.Config.Image}}' "$candidate" 2>/dev/null || true)"
    fi
done

OLD_PANEL_TAG_IMAGE="$(docker image inspect --format '{{.Id}}' telemtproto:latest 2>/dev/null || true)"
if [[ -n "$OLD_PANEL_TAG_IMAGE" ]]; then
    OLD_PANEL_TAG_PRESENT=1
    panel_tag_title="$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.title"}}' telemtproto:latest 2>/dev/null || true)"
    if [[ "$OLD_PANEL_TAG_IMAGE" != "$OLD_PANEL_IMAGE" && "$panel_tag_title" != "TeleMTProto panel" && "$panel_tag_title" != "TeleMTProto" ]]; then
        echo "Образ telemtproto:latest уже принадлежит другой сборке. Освободите имя или переименуйте образ; установка не изменена." >&2
        exit 1
    fi
fi
if [[ "$OLD_PANEL_CONTAINER" == telemtproto && "$OLD_PANEL_IMAGE_REF" == telemtproto:latest \
    && "$OLD_PANEL_TAG_PRESENT" == 1 && "$OLD_PANEL_TAG_IMAGE" != "$OLD_PANEL_IMAGE" ]]; then
    echo "Тег telemtproto:latest отличается от работающего образа панели; оба образа будут сохранены перед обновлением."
fi
OLD_PANEL_LEGACY_TAG_IMAGE="$(docker image inspect --format '{{.Id}}' mtproto-panel:latest 2>/dev/null || true)"

for candidate in filter mtproto-filter; do
    if docker container inspect "$candidate" >/dev/null 2>&1; then
        candidate_project="$(docker container inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' "$candidate" 2>/dev/null || true)"
        candidate_service="$(docker container inspect --format '{{ index .Config.Labels "com.docker.compose.service" }}' "$candidate" 2>/dev/null || true)"
        candidate_dir="$(docker container inspect --format '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' "$candidate" 2>/dev/null || true)"
        if [[ "$candidate_project" != mtproto || "$candidate_service" != "$candidate" || "$candidate_dir" != "$BASE_DIR" ]]; then
            echo "Контейнер $candidate уже занят другой установкой; переименование фильтра отменено без изменений." >&2
            exit 1
        fi
        if [[ -n "$OLD_FILTER_CONTAINER" ]]; then
            echo "Одновременно найдены контейнеры filter и mtproto-filter. Устраните неоднозначность вручную; службы не изменены." >&2
            exit 1
        fi
        OLD_FILTER_CONTAINER="$candidate"
        OLD_FILTER_SERVICE="$candidate_service"
        OLD_FILTER_RUNNING=0
        [[ "$(docker container inspect --format '{{.State.Running}}' "$candidate" 2>/dev/null || true)" == true ]] && OLD_FILTER_RUNNING=1
        OLD_FILTER_IMAGE="$(docker container inspect --format '{{.Image}}' "$candidate" 2>/dev/null || true)"
        OLD_FILTER_IMAGE_REF="$(docker container inspect --format '{{.Config.Image}}' "$candidate" 2>/dev/null || true)"
    fi
done

OLD_FILTER_TAG_IMAGE="$(docker image inspect --format '{{.Id}}' filter:latest 2>/dev/null || true)"
if [[ -n "$OLD_FILTER_TAG_IMAGE" ]]; then
    OLD_FILTER_TAG_PRESENT=1
    filter_tag_title="$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.title"}}' filter:latest 2>/dev/null || true)"
    if [[ "$OLD_FILTER_TAG_IMAGE" != "$OLD_FILTER_IMAGE" && "$filter_tag_title" != "TeleMTProto filter" ]]; then
        echo "Образ filter:latest уже принадлежит другой сборке. Освободите имя или переименуйте образ; установка не изменена." >&2
        exit 1
    fi
fi
if [[ "$OLD_FILTER_CONTAINER" == filter && "$OLD_FILTER_IMAGE_REF" == filter:latest \
    && "$OLD_FILTER_TAG_PRESENT" == 1 && "$OLD_FILTER_TAG_IMAGE" != "$OLD_FILTER_IMAGE" ]]; then
    echo "Контейнер filter запущен не из текущего filter:latest. Сначала согласуйте тег и контейнер; установка не изменена." >&2
    exit 1
fi
expected_modules=$'nf_conntrack\nnf_conntrack_netlink\nnfnetlink_queue'
expected_sysctl='net.netfilter.nf_conntrack_acct=1'
for host_file in /etc/modules-load.d/telemtproto_filter.conf /etc/sysctl.d/90-telemtproto_filter.conf; do
    [[ -e "$host_file" || -L "$host_file" ]] || continue
    [[ -f "$host_file" && ! -L "$host_file" ]] || {
        echo "Файл $host_file занят ссылкой или не является обычным файлом; обновление отменено." >&2
        exit 1
    }
    case "$host_file" in
        */modules-load.d/*) expected="$expected_modules"; OLD_FILTER_MODULES_FILE_PRESENT=1 ;;
        */sysctl.d/*) expected="$expected_sysctl"; OLD_FILTER_SYSCTL_FILE_PRESENT=1 ;;
    esac
    if [[ "$(cat -- "$host_file")" != "$expected" ]]; then
        echo "Файл $host_file уже содержит другие настройки; обновление отменено без изменений." >&2
        exit 1
    fi
done

[[ ! -L "$BASE_DIR/backups" && ! -L "$BASE_DIR/backups/.lock" ]] || exit 1
install -d -m 0700 "$BASE_DIR/backups"
exec 9>>"$BASE_DIR/backups/.lock"
if ! flock -n 9 || [[ -e "$BASE_DIR/backups/.restore" ]]; then
    echo "Выполняется резервирование или требуется завершить откат." >&2
    exit 1
fi
if [[ -f "$BASE_DIR/telemt/mtproto.db" && -f "$BASE_DIR/app/backup.py" ]]; then
    python3 "$BASE_DIR/app/backup.py" pre-update
fi
mkdir -m 0700 -- "$BACKUP_DIR"
install -d -m 0700 "$BACKUP_DIR/legacy-root" "$BACKUP_DIR/caddy-data" "$BACKUP_DIR/caddy-config" "$BACKUP_DIR/telemt"
cp -p -- "$BASE_DIR/.env" "$BACKUP_DIR/.env"
chmod 0600 "$BACKUP_DIR/.env"
if (( COVER_TARGET_EXISTED )); then
    cp -p -- "$COVER_TARGET" "$BACKUP_DIR/www-index-before.html"
fi
tar -C "$BASE_DIR" --exclude='./backups' --exclude='./telemt/mtproto.db*' \
    --exclude='./data/mtproto.db*' --exclude='./mtproto.db*' -czf "$BACKUP_DIR/project-before.tar.gz" .
chmod 0600 "$BACKUP_DIR/project-before.tar.gz"

OLD_MEKO_IMAGE="$(docker container inspect --format '{{.Image}}' mtproto-meko 2>/dev/null || true)"
OLD_TELEMT_RUNNING=0
OLD_MEKO_RUNNING=0
[[ "$(docker container inspect --format '{{.State.Running}}' telemt 2>/dev/null || true)" == true ]] && OLD_TELEMT_RUNNING=1
[[ "$(docker container inspect --format '{{.State.Running}}' mtproto-meko 2>/dev/null || true)" == true ]] && OLD_MEKO_RUNNING=1
# A mutable local tag may have moved since the running container was created.
if (( OLD_TELEMT_RUNNING )); then
    current_id="$(docker container inspect --format '{{.Image}}' telemt)"
    current_ref="$(docker container inspect --format '{{.Config.Image}}' telemt)"
    configured_ref="$(docker compose --env-file "$BASE_DIR/.env" -f "$PACKAGE_ROOT/compose.yaml" config --images telemt)"
    if [[ "$current_ref" != "$configured_ref" || "$(docker image inspect --format '{{.Id}}' "$configured_ref")" != "$current_id" ]]; then
        echo "Образ Telemt изменился вне панели. Сначала согласуйте тег и работающий образ." >&2
        exit 1
    fi
fi
if [[ -n "$OLD_MASK_CONTAINER" ]]; then
    OLD_CADDY_DATA_VOLUME="$(docker container inspect --format '{{range .Mounts}}{{if or (eq .Destination "/data") (eq .Destination "/data/caddy")}}{{.Name}}{{end}}{{end}}' "$OLD_MASK_CONTAINER" 2>/dev/null || true)"
    OLD_CADDY_CONFIG_VOLUME="$(docker container inspect --format '{{range .Mounts}}{{if or (eq .Destination "/config") (eq .Destination "/config/caddy")}}{{.Name}}{{end}}{{end}}' "$OLD_MASK_CONTAINER" 2>/dev/null || true)"
fi
if [[ -n "$OLD_PANEL_IMAGE" ]]; then
    docker tag "$OLD_PANEL_IMAGE" "telemtproto:rollback-$STAMP"
fi
if (( OLD_PANEL_TAG_PRESENT )); then
    docker tag "$OLD_PANEL_TAG_IMAGE" "telemtproto:previous-$STAMP"
fi
if [[ -n "$OLD_MEKO_IMAGE" ]]; then
    docker tag "$OLD_MEKO_IMAGE" "mtproto-meko:rollback-$STAMP"
fi
if [[ -n "$OLD_FILTER_IMAGE" ]]; then
    docker tag "$OLD_FILTER_IMAGE" "filter:rollback-$STAMP"
fi
if (( OLD_FILTER_TAG_PRESENT )); then
    docker tag "$OLD_FILTER_TAG_IMAGE" "filter:previous-$STAMP"
fi
if [[ -n "$OLD_MASK_IMAGE" ]]; then
    docker tag "$OLD_MASK_IMAGE" "caddy:rollback-$STAMP"
fi
if [[ -n "$OLD_MASK_CONTAINER" ]]; then
    docker cp "$OLD_MASK_CONTAINER:/data/." "$BACKUP_DIR/caddy-data/" >/dev/null
    docker cp "$OLD_MASK_CONTAINER:/config/." "$BACKUP_DIR/caddy-config/" >/dev/null 2>&1 || true
fi

rollback_wait_container() {
    local name="$1" state=""
    for _ in $(seq 1 90); do
        state="$(docker container inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$name" 2>/dev/null || true)"
        if [[ "$state" == "healthy" || "$state" == "running" ]]; then
            return 0
        fi
        sleep 1
    done
    echo "Не удалось восстановить контейнер $name (последнее состояние: ${state:-нет контейнера})." >&2
    return 1
}

rollback() {
    local code="${1:-1}" rollback_failed=0 restore_tmp=""
    if (( MUTATION_STARTED && ! COMMITTED )); then
        trap - ERR INT TERM HUP
        set +e
        echo "Проверка новой структуры не прошла; возвращаю прежнее состояние. Резервная копия: $BACKUP_DIR" >&2

        if controller_owned; then
            docker stop --time 20 controller >/dev/null || rollback_failed=1
            if (( ! OLD_CONTROLLER_RUNNING )); then
                docker rm controller >/dev/null || rollback_failed=1
            fi
        fi
        for name in caddy mtproto-mask filter mtproto-filter mtproto-meko telemt telemtproto mtproto-panel; do
            if docker container inspect "$name" >/dev/null 2>&1; then
                docker stop --time 15 "$name" >/dev/null 2>&1 || rollback_failed=1
            fi
        done

        if [[ -f "$BACKUP_DIR/project-before.tar.gz" ]]; then
            tar -C "$BASE_DIR" -xzf "$BACKUP_DIR/project-before.tar.gz" || rollback_failed=1
        else
            echo "Не найдена резервная копия файлов проекта." >&2
            rollback_failed=1
        fi
        if (( COVER_SYNC_STARTED )); then
            if [[ -L /var/www/html || ( -e /var/www/html && ! -d /var/www/html ) ]]; then
                rollback_failed=1
            elif (( COVER_TARGET_EXISTED )); then
                if [[ -L "$COVER_TARGET" || ( -e "$COVER_TARGET" && ! -f "$COVER_TARGET" ) \
                    || ! -f "$BACKUP_DIR/www-index-before.html" || -L "$BACKUP_DIR/www-index-before.html" ]]; then
                    rollback_failed=1
                elif restore_tmp="$(mktemp /var/www/html/.index.html.rollback.XXXXXXXX)"; then
                    if ! cp -p -- "$BACKUP_DIR/www-index-before.html" "$restore_tmp" \
                        || ! mv -f -- "$restore_tmp" "$COVER_TARGET"; then
                        rm -f -- "$restore_tmp"
                        rollback_failed=1
                    fi
                else
                    rollback_failed=1
                fi
            elif [[ -L "$COVER_TARGET" || ( -e "$COVER_TARGET" && ! -f "$COVER_TARGET" ) ]]; then
                rollback_failed=1
            else
                rm -f -- "$COVER_TARGET" || rollback_failed=1
            fi
            if (( ! COVER_DIR_EXISTED )); then
                rmdir -- /var/www/html >/dev/null 2>&1 || true
            fi
        fi
        if [[ -n "$COVER_TEMP" ]]; then
            rm -f -- "$COVER_TEMP" || rollback_failed=1
        fi
        if [[ "$OLD_PANEL_CONTAINER" != telemtproto ]] && docker container inspect telemtproto >/dev/null 2>&1; then
            docker rm -f telemtproto >/dev/null 2>&1 || rollback_failed=1
        fi
        if [[ "$OLD_MASK_CONTAINER" != caddy ]] && docker container inspect caddy >/dev/null 2>&1; then
            docker rm -f caddy >/dev/null 2>&1 || rollback_failed=1
        fi
        if (( ! OLD_FILTER_MODULE_PRESENT )) && [[ -d "$BASE_DIR/app/filter" && ! -L "$BASE_DIR/app/filter" ]]; then
            rm -rf -- "$BASE_DIR/app/filter" || rollback_failed=1
        fi
        if (( ! OLD_CADDY_NESTED_CONFIG_PRESENT )) && [[ -d "$BASE_DIR/data/caddy/config" && ! -L "$BASE_DIR/data/caddy/config" ]]; then
            rm -rf -- "$BASE_DIR/data/caddy/config" || rollback_failed=1
        fi
        if (( ! OLD_FILTER_MODULES_FILE_PRESENT )) && [[ -f /etc/modules-load.d/telemtproto_filter.conf ]] \
            && [[ "$(cat -- /etc/modules-load.d/telemtproto_filter.conf)" == "$expected_modules" ]]; then
            rm -f -- /etc/modules-load.d/telemtproto_filter.conf || rollback_failed=1
        fi
        if (( ! OLD_FILTER_SYSCTL_FILE_PRESENT )) && [[ -f /etc/sysctl.d/90-telemtproto_filter.conf ]] \
            && [[ "$(cat -- /etc/sysctl.d/90-telemtproto_filter.conf)" == "$expected_sysctl" ]]; then
            rm -f -- /etc/sysctl.d/90-telemtproto_filter.conf || rollback_failed=1
        fi
        if [[ -n "$DB_SOURCE_REL" && -f "$BACKUP_DIR/database-before.sqlite" ]]; then
            python3 - "$BASE_DIR" "$DB_SOURCE_REL" "$BACKUP_DIR/database-before.sqlite" <<'PY' || rollback_failed=1
from pathlib import Path
import shutil, sys
base, rel, source = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
target = base / rel
target.parent.mkdir(parents=True, exist_ok=True)
for suffix in ("-wal", "-shm"):
    Path(str(target) + suffix).unlink(missing_ok=True)
shutil.copy2(source, target)
target.chmod(0o600)
PY
        fi
        cp -p -- "$BACKUP_DIR/.env" "$BASE_DIR/.env" || rollback_failed=1
        chmod 0600 "$BASE_DIR/.env" || rollback_failed=1

        if [[ -n "$OLD_PANEL_IMAGE" && -n "$OLD_PANEL_IMAGE_REF" ]]; then
            docker tag "$OLD_PANEL_IMAGE" "$OLD_PANEL_IMAGE_REF" || rollback_failed=1
        fi
        if (( OLD_PANEL_TAG_PRESENT )) && [[ "$OLD_PANEL_TAG_IMAGE" == "$OLD_PANEL_IMAGE" \
            || "$OLD_PANEL_IMAGE_REF" != telemtproto:latest ]]; then
            docker tag "$OLD_PANEL_TAG_IMAGE" telemtproto:latest || rollback_failed=1
        elif (( ! OLD_PANEL_TAG_PRESENT )); then
            docker image rm telemtproto:latest >/dev/null 2>&1 || true
        fi
        [[ -z "$OLD_MEKO_IMAGE" ]] || docker tag "$OLD_MEKO_IMAGE" mtproto-meko:latest || rollback_failed=1
        if [[ -n "$OLD_FILTER_IMAGE" && -n "$OLD_FILTER_IMAGE_REF" ]]; then
            docker tag "$OLD_FILTER_IMAGE" "$OLD_FILTER_IMAGE_REF" || rollback_failed=1
        fi
        if [[ "$OLD_FILTER_CONTAINER" != filter ]] && docker container inspect filter >/dev/null 2>&1; then
            docker rm -f filter >/dev/null 2>&1 || rollback_failed=1
        fi
        if (( OLD_FILTER_TAG_PRESENT )); then
            docker tag "$OLD_FILTER_TAG_IMAGE" filter:latest || rollback_failed=1
        else
            docker image rm filter:latest >/dev/null 2>&1 || true
        fi
        [[ -z "$OLD_MASK_IMAGE" ]] || docker tag "$OLD_MASK_IMAGE" caddy:latest || rollback_failed=1
        if [[ -n "$OLD_MASK_IMAGE" && -n "$OLD_MASK_IMAGE_REF" && "$OLD_MASK_IMAGE_REF" != *@* ]]; then
            docker tag "$OLD_MASK_IMAGE" "$OLD_MASK_IMAGE_REF" || rollback_failed=1
        fi

        if (( OLD_CLI_PRESENT )); then
            ln -sfn "$OLD_CLI_TARGET" /usr/local/bin/mtproto || rollback_failed=1
        elif [[ -L /usr/local/bin/mtproto ]] && [[ "$(readlink -- /usr/local/bin/mtproto)" == "$BASE_DIR/app/mtproto.sh" ]]; then
            rm -f -- /usr/local/bin/mtproto || rollback_failed=1
        fi

        if [[ -n "$OLD_COMPOSE" && -f "$OLD_COMPOSE" ]]; then
            local service
            local -a restore_services=()
            (( OLD_TELEMT_RUNNING )) && restore_services+=(telemt)
            (( OLD_CONTROLLER_RUNNING )) && restore_services+=(controller)
            (( OLD_PANEL_RUNNING )) && restore_services+=(panel)
            (( OLD_FILTER_RUNNING )) && [[ -n "$OLD_FILTER_SERVICE" ]] && restore_services+=("$OLD_FILTER_SERVICE")
            (( OLD_MEKO_RUNNING )) && restore_services+=(mtproto-meko)
            (( OLD_MASK_RUNNING )) && restore_services+=(mtproto-mask)
            local restore_container
            for service in "${restore_services[@]}"; do
                if ! docker compose --env-file "$BASE_DIR/.env" -f "$OLD_COMPOSE" \
                    up -d --no-build --no-deps --force-recreate "$service"; then
                    echo "Не удалось запустить прежнюю службу $service." >&2
                    rollback_failed=1
                    continue
                fi
                case "$service" in
                    panel) restore_container="$OLD_PANEL_CONTAINER" ;;
                    telemt) restore_container=telemt ;;
                    mtproto-mask) restore_container="$OLD_MASK_CONTAINER" ;;
                    filter|mtproto-filter) restore_container="$OLD_FILTER_CONTAINER" ;;
                    mtproto-meko) restore_container=mtproto-meko ;;
                    *) restore_container="$service" ;;
                esac
                if ! rollback_wait_container "$restore_container"; then
                    rollback_failed=1
                fi
            done
        else
            echo "Не найден прежний Compose-файл для восстановления служб." >&2
            rollback_failed=1
        fi

        if (( rollback_failed )); then
            echo "Откат выполнен не полностью. Проверьте службы и резервную копию вручную." >&2
        else
            docker image rm "telemtproto:rollback-$STAMP" "telemtproto:previous-$STAMP" >/dev/null 2>&1 || true
            docker image rm "filter:rollback-$STAMP" "filter:previous-$STAMP" >/dev/null 2>&1 || true
            echo "Предыдущий запуск восстановлен, все службы, работавшие до обновления, прошли проверку." >&2
        fi
    elif (( ! COMMITTED )); then
        # A failed preflight build must leave live services and their data alone.
        set +e
        if [[ -n "$OLD_PANEL_IMAGE" && -n "$OLD_PANEL_IMAGE_REF" ]]; then
            docker tag "$OLD_PANEL_IMAGE" "$OLD_PANEL_IMAGE_REF" >/dev/null 2>&1
        fi
        if (( OLD_PANEL_TAG_PRESENT )) && [[ "$OLD_PANEL_TAG_IMAGE" == "$OLD_PANEL_IMAGE" \
            || "$OLD_PANEL_IMAGE_REF" != telemtproto:latest ]]; then
            docker tag "$OLD_PANEL_TAG_IMAGE" telemtproto:latest >/dev/null 2>&1
        elif (( ! OLD_PANEL_TAG_PRESENT )); then
            docker image rm telemtproto:latest >/dev/null 2>&1 || true
        fi
        [[ -z "$OLD_MEKO_IMAGE" ]] || docker tag "$OLD_MEKO_IMAGE" mtproto-meko:latest >/dev/null 2>&1
        if [[ -n "$OLD_FILTER_IMAGE" && -n "$OLD_FILTER_IMAGE_REF" ]]; then
            docker tag "$OLD_FILTER_IMAGE" "$OLD_FILTER_IMAGE_REF" >/dev/null 2>&1
        fi
        if (( OLD_FILTER_TAG_PRESENT )); then
            docker tag "$OLD_FILTER_TAG_IMAGE" filter:latest >/dev/null 2>&1
        else
            docker image rm filter:latest >/dev/null 2>&1 || true
        fi
        [[ -z "$OLD_MASK_IMAGE" ]] || docker tag "$OLD_MASK_IMAGE" caddy:latest >/dev/null 2>&1
        if [[ -n "$OLD_MASK_IMAGE" && -n "$OLD_MASK_IMAGE_REF" && "$OLD_MASK_IMAGE_REF" != *@* ]]; then
            docker tag "$OLD_MASK_IMAGE" "$OLD_MASK_IMAGE_REF" >/dev/null 2>&1
        fi
        docker image rm "telemtproto:candidate-$STAMP" "telemtproto:rollback-$STAMP" "telemtproto:previous-$STAMP" \
            "filter:rollback-$STAMP" "filter:previous-$STAMP" >/dev/null 2>&1 || true
    fi
    exit "$code"
}

handle_signal() {
    local code="${1:-130}"
    if (( ! COMMITTED )); then
        rollback "$code"
    fi
    exit "$code"
}

trap 'rollback "$?"' ERR
trap 'handle_signal 130' INT
trap 'handle_signal 143' TERM
trap 'handle_signal 129' HUP

echo "Собираю образы панели и фильтра MTProto до переключения служб..."
docker build --pull --tag "telemtproto:candidate-$STAMP" "$PACKAGE_ROOT"
docker compose --env-file "$BASE_DIR/.env" -f "$PACKAGE_ROOT/compose.yaml" build --pull filter

MUTATION_STARTED=1
if (( OLD_PANEL_RUNNING )); then
    docker stop --time 20 "$OLD_PANEL_CONTAINER" >/dev/null
fi
if (( OLD_CONTROLLER_RUNNING )); then
    docker stop --time 20 controller >/dev/null
fi

echo "Сохраняю SQLite и переношу рабочую копию в telemt/..."
DB_SOURCE_REL="$(python3 - "$BASE_DIR" "$BACKUP_DIR" <<'PY'
from pathlib import Path
import os, sqlite3, sys
base, backup = map(Path, sys.argv[1:3])
candidates = (base / "telemt" / "mtproto.db", base / "data" / "mtproto.db", base / "mtproto.db")
source_path = next((p for p in candidates if p.exists() or p.is_symlink()), None)
if source_path is None:
    print("")
    raise SystemExit(0)
if source_path.is_symlink() or not source_path.is_file():
    raise SystemExit("Найден небезопасный файл базы SQLite.")
backup_file = backup / "database-before.sqlite"
target = base / "telemt" / "mtproto.db"
target.parent.mkdir(parents=True, exist_ok=True)
def copy_database(src, dst):
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=15)
    try:
        source.execute("PRAGMA busy_timeout=15000")
        destination = sqlite3.connect(dst, timeout=15)
        try:
            source.backup(destination)
            result = destination.execute("PRAGMA quick_check").fetchone()
            if not result or result[0] != "ok":
                raise SystemExit("Резервная копия SQLite не прошла quick_check.")
        finally:
            destination.close()
    finally:
        source.close()
copy_database(source_path, backup_file)
os.chmod(backup_file, 0o600)
if source_path != target:
    temporary = target.with_name(f".mtproto.db.migrate.{os.getpid()}")
    temporary.unlink(missing_ok=True)
    copy_database(source_path, temporary)
    os.chmod(temporary, 0o600)
    for suffix in ("-wal", "-shm"):
        Path(str(target) + suffix).unlink(missing_ok=True)
    os.replace(temporary, target)
os.chmod(target, 0o600)
os.chmod(target.parent, 0o700)
print(str(source_path.relative_to(base)))
PY
)"

echo "Переношу файлы без замены .env, базы и конфигурации Telemt..."
python3 - "$PACKAGE_ROOT" "$BASE_DIR" <<'PY'
from pathlib import Path
import shutil, sys
source, target = map(Path, sys.argv[1:3])
skip = {".env", ".git", "backups", "data", "telemt"}
def copy_entry(src, dst):
    if src.is_symlink():
        raise SystemExit(f"В пакете обнаружена символическая ссылка: {src}")
    if src.is_dir():
        if dst.exists() and (dst.is_symlink() or not dst.is_dir()):
            raise SystemExit(f"Нельзя безопасно заменить каталог: {dst}")
        dst.mkdir(parents=True, exist_ok=True)
        for child in src.iterdir():
            copy_entry(child, dst / child.name)
        shutil.copystat(src, dst, follow_symlinks=False)
    elif src.is_file():
        if dst.is_symlink():
            raise SystemExit(f"Нельзя безопасно заменить ссылку: {dst}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
for entry in source.iterdir():
    if entry.name not in skip:
        copy_entry(entry, target / entry.name)
for name in ("data", "backups", "telemt"):
    (target / name).mkdir(parents=True, exist_ok=True)
for rel in ("data/.gitkeep", "backups/.gitkeep"):
    src, dst = source / rel, target / rel
    if src.is_file() and not dst.exists():
        shutil.copy2(src, dst)
src = source / "telemt" / "config.toml"
dst = target / "telemt" / "config.toml"
if src.is_file() and not dst.exists():
    shutil.copy2(src, dst)
PY
install -d -m 0700 "$BASE_DIR/data/caddy" "$BASE_DIR/data/caddy/config"
if [[ -d "$BACKUP_DIR/caddy-data/caddy" ]]; then
    cp -a -- "$BACKUP_DIR/caddy-data/caddy/." "$BASE_DIR/data/caddy/"
else
    cp -a -- "$BACKUP_DIR/caddy-data/." "$BASE_DIR/data/caddy/"
fi
if [[ -d "$BASE_DIR/data/caddy/caddy" ]]; then
    cp -a -- "$BASE_DIR/data/caddy/caddy/." "$BASE_DIR/data/caddy/"
fi
if [[ -d "$BASE_DIR/data/caddy/config/caddy" ]]; then
    cp -a -- "$BASE_DIR/data/caddy/config/caddy/." "$BASE_DIR/data/caddy/config/"
fi
if [[ -d "$BASE_DIR/data/caddy-config/caddy" ]]; then
    cp -a -- "$BASE_DIR/data/caddy-config/caddy/." "$BASE_DIR/data/caddy/config/"
elif [[ -d "$BASE_DIR/data/caddy-config" ]]; then
    cp -a -- "$BASE_DIR/data/caddy-config/." "$BASE_DIR/data/caddy/config/"
fi
if [[ -d "$BACKUP_DIR/caddy-config/caddy" ]]; then
    cp -a -- "$BACKUP_DIR/caddy-config/caddy/." "$BASE_DIR/data/caddy/config/"
else
    cp -a -- "$BACKUP_DIR/caddy-config/." "$BASE_DIR/data/caddy/config/"
fi
chmod 0700 "$BASE_DIR/data" "$BASE_DIR/backups" "$BASE_DIR/data/caddy" "$BASE_DIR/data/caddy/config" "$BASE_DIR/telemt"

python3 - "$BASE_DIR/.env" "$NEW_COMMIT" <<'PY'
from pathlib import Path
import os, shlex, sys, tempfile
path, commit = Path(sys.argv[1]), sys.argv[2]
if path.is_symlink() or not path.is_file():
    raise SystemExit("Файл .env отсутствует или небезопасен.")
lines, seen, found = [], set(), False
for line in path.read_text(encoding="utf-8").splitlines():
    if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
        lines.append(line)
        continue
    key = line.split("=", 1)[0].strip()
    if key in seen:
        raise SystemExit(f"В .env повторяется ключ {key}.")
    seen.add(key)
    if key in {"CADDY_DATA_VOLUME", "CADDY_CONFIG_VOLUME"}:
        continue
    if key == "PROJECT_COMMIT":
        lines.append("PROJECT_COMMIT=" + shlex.quote(commit))
        found = True
    else:
        lines.append(line)
if not found:
    lines.append("PROJECT_COMMIT=" + shlex.quote(commit))
fd, name = tempfile.mkstemp(prefix=".env.", dir=str(path.parent))
try:
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write("\n".join(lines) + "\n")
        out.flush()
        os.fsync(out.fileno())
    os.replace(name, path)
    os.chmod(path, 0o600)
finally:
    try: os.unlink(name)
    except FileNotFoundError: pass
PY

python3 - "$BASE_DIR" <<'PY'
from pathlib import Path
import sys
base = Path(sys.argv[1])
sys.path.insert(0, str(base / "web"))
import control
sys.modules["mtproto_control"] = control
import server
server.init_db()
if not server.apply_runtime_config(env=server.load_env(), manage_proxy=False):
    raise SystemExit("Не удалось создать конфигурацию Telemt из сохранённых данных.")
PY

docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" config --quiet
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" run --rm --no-deps mtproto-mask \
    caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" pull mtproto-mask
docker image tag "telemtproto:candidate-$STAMP" telemtproto:latest

echo "Запускаю панель и Telemt; Caddy включу после проверки Telemt."
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --no-build panel
PANEL_PORT="$(python3 - "$BASE_DIR/.env" <<'PY'
from pathlib import Path
import shlex, sys
for line in Path(sys.argv[1]).read_text().splitlines():
    if line.startswith("PANEL_PORT="):
        values = shlex.split(line.split("=", 1)[1], comments=False, posix=True)
        print(values[0] if values else "9088")
        break
else:
    print("9088")
PY
)"
[[ "$PANEL_PORT" =~ ^[0-9]{1,5}$ ]] && (( PANEL_PORT > 0 && PANEL_PORT <= 65535 ))
panel_ready=0
for _ in $(seq 1 45); do
    if curl --silent --fail --max-time 2 "http://127.0.0.1:$PANEL_PORT/healthz" >/dev/null 2>&1 \
        && [[ "$(docker container inspect --format '{{.State.Health.Status}}' telemtproto 2>/dev/null || true)" == healthy ]]; then
        panel_ready=1
        break
    fi
    sleep 1
done
if (( ! panel_ready )); then
    docker logs --tail 100 telemtproto >&2 || true
    echo "Панель не прошла проверку здоровья." >&2
    false
fi


docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --pull never --force-recreate telemt
telemt_ready=0
for _ in $(seq 1 100); do
    if [[ "$(docker container inspect --format '{{.State.Health.Status}}' telemt 2>/dev/null || true)" == healthy ]]; then
        telemt_ready=1
        break
    fi
    sleep 1
done
if (( ! telemt_ready )); then
    echo "Результаты Docker healthcheck Telemt:" >&2
    docker inspect --format '{{if .State.Health}}{{range .State.Health.Log}}{{printf "exit=%d output=%s\n" .ExitCode .Output}}{{end}}{{else}}У контейнера нет healthcheck.{{end}}' telemt >&2 || true
    echo "Ответ Telemt API /v1/health:" >&2
    python3 - <<'PYHEALTH' >&2 || true
import json
from urllib import error, request

try:
    response = request.urlopen("http://127.0.0.1:9091/v1/health", timeout=3)
    status = response.status
    body = response.read(4096)
except error.HTTPError as exc:
    status = exc.code
    body = exc.read(4096)
except Exception as exc:
    print(f"API недоступен: {type(exc).__name__}: {exc}")
else:
    response.close()

if "status" in globals():
    print(f"HTTP {status}")
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        print(body.decode("utf-8", "replace")[:1024])
    else:
        if isinstance(payload, dict) and payload.get("ok") is False:
            print(json.dumps({"error": payload.get("error"), "request_id": payload.get("request_id")}, ensure_ascii=False))
        else:
            print(json.dumps(payload, ensure_ascii=False))
PYHEALTH
    docker logs --tail 100 telemt >&2 || true
    echo "Telemt не прошёл проверку здоровья; Caddy не будет переключён." >&2
    false
fi

# Освобождаем NFQUEUE перед запуском нового контейнера.
for name in mtproto-filter filter mtproto-meko; do
    if docker container inspect "$name" >/dev/null 2>&1; then
        docker stop --time 15 "$name" >/dev/null
    fi
done
if command -v nft >/dev/null 2>&1; then
    nft delete table ip telemtproto_meiko 2>/dev/null || true
fi
for _ in $(seq 1 15); do
    if ! awk '$1 == 201 { found=1 } END { exit found ? 0 : 1 }' /proc/net/netfilter/nfnetlink_queue 2>/dev/null; then
        break
    fi
    sleep 1
done
if awk '$1 == 201 { found=1 } END { exit found ? 0 : 1 }' /proc/net/netfilter/nfnetlink_queue 2>/dev/null; then
    echo "NFQUEUE 201 осталась занята после остановки старого фильтра; переключение отменено." >&2
    false
fi

bash "$BASE_DIR/app/filter/prepare.sh"
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --force-recreate filter
filter_ready=0
for _ in $(seq 1 60); do
    if [[ "$(docker container inspect --format '{{.State.Health.Status}}' filter 2>/dev/null || true)" == healthy ]]; then
        filter_ready=1
        break
    fi
    sleep 1
done
if (( ! filter_ready )); then
    docker logs --tail 100 filter >&2 || true
    echo "Фильтр MTProto не прошёл проверку здоровья; Caddy не будет переключён." >&2
    false
fi
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --force-recreate mtproto-mask
mask_ready=0
for _ in $(seq 1 45); do
    if [[ "$(docker container inspect --format '{{.State.Health.Status}}' caddy 2>/dev/null || true)" == healthy ]]; then
        mask_ready=1
        break
    fi
    sleep 1
done
if (( ! mask_ready )); then
    docker logs --tail 100 caddy >&2 || true
    echo "Caddy не прошёл проверку здоровья." >&2
    false
fi

read_env_value() {
    python3 - "$BASE_DIR/.env" "$1" <<'PY'
from pathlib import Path
import shlex, sys
path, wanted = Path(sys.argv[1]), sys.argv[2]
for line in path.read_text(encoding="utf-8").splitlines():
    if line.startswith(wanted + "="):
        values = shlex.split(line.split("=", 1)[1], comments=False, posix=True)
        print(values[0] if values else "")
        break
else:
    print("")
PY
}
DOMAIN="$(read_env_value SERVER_IP)"
PANEL_DOMAIN="$(read_env_value PANEL_DOMAIN)"
[[ -n "$PANEL_DOMAIN" ]] || PANEL_DOMAIN="$DOMAIN"
PROXY_PORT="$(read_env_value PROXY_PORT)"
[[ -n "$PROXY_PORT" ]] || PROXY_PORT=443
[[ "$DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]]
[[ "$PROXY_PORT" =~ ^[0-9]{1,5}$ ]] && (( PROXY_PORT > 0 && PROXY_PORT <= 65535 ))

https_ready=0
for _ in $(seq 1 120); do
    if curl --silent --show-error --fail --max-time 5 \
        --resolve "$DOMAIN:$PROXY_PORT:127.0.0.1" \
        "https://$DOMAIN:$PROXY_PORT/healthz" >/dev/null 2>&1; then
        https_ready=1
        break
    fi
    sleep 1
done
if (( ! https_ready )); then
    echo "HTTPS через Telemt и Caddy не прошёл локальную проверку." >&2
    docker logs --tail 100 caddy >&2 || true
    false
fi

access_info="$(python3 - "$BASE_DIR" <<'PY'
from pathlib import Path
import sys
base = Path(sys.argv[1])
sys.path.insert(0, str(base / "web"))
import config
config.ENV_FILE = base / ".env"
from auth import panel_access_url
env = config.load_env()
url = panel_access_url(env)
if not url:
    raise SystemExit("Не удалось собрать ссылку панели из .env.")
print(url)
print(env.get("PANEL_COOKIE_NAME", ""))
print(env.get("PANEL_COOKIE_VALUE", ""))
PY
)"
ACCESS_URL="$(printf '%s\n' "$access_info" | sed -n '1p')"
COOKIE_NAME="$(printf '%s\n' "$access_info" | sed -n '2p')"
COOKIE_VALUE="$(printf '%s\n' "$access_info" | sed -n '3p')"
login_headers="$BACKUP_DIR/login.headers"
login_code="$(curl --silent --show-error --max-time 8 \
    --resolve "$PANEL_DOMAIN:$PROXY_PORT:127.0.0.1" \
    --dump-header "$login_headers" --output /dev/null --write-out '%{http_code}' "$ACCESS_URL")"
[[ "$login_code" == 302 ]]
tr -d '\r' < "$login_headers" | grep -Eiq '^Location:[[:space:]]*/[[:space:]]*$'
grep -Fqi "Set-Cookie: $COOKIE_NAME=$COOKIE_VALUE;" "$login_headers"
panel_body="$BACKUP_DIR/panel.html"
panel_code="$(curl --silent --show-error --fail --max-time 8 \
    --resolve "$PANEL_DOMAIN:$PROXY_PORT:127.0.0.1" \
    --header "Cookie: $COOKIE_NAME=$COOKIE_VALUE" \
    --output "$panel_body" --write-out '%{http_code}' "https://$PANEL_DOMAIN:$PROXY_PORT/")"
[[ "$panel_code" == 200 ]]
grep -qi '<title>MTProto Proxy</title>' "$panel_body"

# Do not retain the authentication cookie in the backup.
rm -f -- "$login_headers" "$panel_body"

docker exec controller python3 -c 'import control,sys; sys.exit(0 if control.verify_runtime() else 1)' || {
    echo "Не подтверждены готовность Telemt, состояния ключей и доступ к панели." >&2
    false
}

if [[ -L /var/www/html || ( -e /var/www/html && ! -d /var/www/html ) ]]; then
    echo "Не удалось безопасно обновить SpeedCheck: /var/www/html не является обычным каталогом." >&2
    exit 1
fi
if [[ ! -d /var/www/html ]]; then
    install -d -m 0755 /var/www/html
fi
if [[ -L "$COVER_TARGET" || ( -e "$COVER_TARGET" && ! -f "$COVER_TARGET" ) ]]; then
    echo "Не удалось безопасно обновить SpeedCheck: $COVER_TARGET должен быть обычным файлом." >&2
    exit 1
fi
COVER_SYNC_STARTED=1
COVER_TEMP="$(mktemp /var/www/html/.index.html.telemtproto.XXXXXXXX)"
install -m 0644 "$BASE_DIR/web/cover.html" "$COVER_TEMP"
mv -f -- "$COVER_TEMP" "$COVER_TARGET"
COVER_TEMP=""
cmp -s -- "$BASE_DIR/web/cover.html" "$COVER_TARGET"

echo "Все службы прошли проверку; закрепляю новую структуру."
chmod 0755 "$BASE_DIR/app/mtproto.sh"
ln -sfn "$BASE_DIR/app/mtproto.sh" /usr/local/bin/mtproto
rm -f -- /root/mtproto-initial-access.txt
rm -f -- "$BASE_DIR/data/mtproto.db" "$BASE_DIR/data/mtproto.db-wal" "$BASE_DIR/data/mtproto.db-shm"
rm -f -- "$BASE_DIR/mtproto.db" "$BASE_DIR/mtproto.db-wal" "$BASE_DIR/mtproto.db-shm"

allowed_files='.dockerignore .env .gitignore compose.yaml Dockerfile install.sh LICENSE README.md version'
allowed_dirs='backups app web data telemt'
for path in "$BASE_DIR"/* "$BASE_DIR"/.[!.]* "$BASE_DIR"/..?*; do
    [[ -e "$path" || -L "$path" ]] || continue
    name="${path##*/}"
    case " $allowed_files " in *" $name "*) continue ;; esac
    case " $allowed_dirs " in *" $name "*) continue ;; esac
    mv -- "$path" "$BACKUP_DIR/legacy-root/$name"
done
find "$BASE_DIR/data" "$BASE_DIR/telemt" "$BASE_DIR/backups" -maxdepth 1 -type f -name '.gitkeep' -exec chmod 0644 {} \;
chmod 0600 "$BASE_DIR/.env"
if [[ -d "$BASE_DIR/data/caddy/caddy" ]]; then
    mv -- "$BASE_DIR/data/caddy/caddy" "$BACKUP_DIR/legacy-root/data-caddy-inner"
fi
if [[ -d "$BASE_DIR/data/caddy/config/caddy" ]]; then
    mv -- "$BASE_DIR/data/caddy/config/caddy" "$BACKUP_DIR/legacy-root/data-caddy-config-inner"
fi
if [[ -d "$BASE_DIR/data/caddy-config" ]]; then
    mv -- "$BASE_DIR/data/caddy-config" "$BACKUP_DIR/legacy-root/data-caddy-config"
fi
chmod 0700 "$BASE_DIR/backups" "$BASE_DIR/data" "$BASE_DIR/data/caddy" "$BASE_DIR/data/caddy/config"

COMMITTED=1
trap - ERR INT TERM HUP
if docker container inspect mtproto-meko >/dev/null 2>&1; then
    docker rm -f mtproto-meko >/dev/null 2>&1 || true
fi
if docker container inspect mtproto-filter >/dev/null 2>&1; then
    docker rm -f mtproto-filter >/dev/null 2>&1 || true
fi
docker image rm "mtproto-meko:rollback-$STAMP" mtproto-meko:latest >/dev/null 2>&1 || true
docker image rm "filter:rollback-$STAMP" >/dev/null 2>&1 || true
docker image rm "filter:previous-$STAMP" \
    "telemtproto:candidate-$STAMP" "telemtproto:rollback-$STAMP" "telemtproto:previous-$STAMP" >/dev/null 2>&1 || true
if [[ -n "$OLD_FILTER_IMAGE" ]]; then
    if [[ -n "$OLD_FILTER_IMAGE_REF" && "$OLD_FILTER_IMAGE_REF" != filter:latest ]]; then
        docker image rm "$OLD_FILTER_IMAGE_REF" >/dev/null 2>&1 || true
    fi
fi
# Compose normally removes replaced containers itself. Clean up the old explicit
# names only if they still exist and still carry this installation's labels.
remove_owned_legacy_container() {
    local name="$1" service="$2" project="" actual_service="" working_dir=""
    docker container inspect "$name" >/dev/null 2>&1 || return 0
    project="$(docker container inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' "$name" 2>/dev/null || true)"
    actual_service="$(docker container inspect --format '{{ index .Config.Labels "com.docker.compose.service" }}' "$name" 2>/dev/null || true)"
    working_dir="$(docker container inspect --format '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' "$name" 2>/dev/null || true)"
    if [[ "$project" == mtproto && "$actual_service" == "$service" && "$working_dir" == "$BASE_DIR" ]]; then
        docker rm -f "$name" >/dev/null 2>&1 || true
    else
        echo "Старое имя контейнера $name оставлено: Docker больше не подтверждает его принадлежность этому проекту." >&2
    fi
}

if [[ "$OLD_PANEL_CONTAINER" == mtproto-panel ]]; then
    remove_owned_legacy_container mtproto-panel panel
fi
if [[ "$OLD_MASK_CONTAINER" == mtproto-mask ]]; then
    remove_owned_legacy_container mtproto-mask mtproto-mask
fi
if [[ -n "$OLD_PANEL_LEGACY_TAG_IMAGE" && "$OLD_PANEL_LEGACY_TAG_IMAGE" == "$OLD_PANEL_IMAGE" \
    && "$OLD_PANEL_IMAGE_REF" == mtproto-panel:latest ]]; then
    docker image rm mtproto-panel:latest >/dev/null 2>&1 || true
fi
docker image rm "caddy:rollback-$STAMP" >/dev/null 2>&1 || true
while IFS= read -r legacy_image; do
    [[ -n "$legacy_image" ]] || continue
    docker image rm "$legacy_image" >/dev/null 2>&1 || true
done < <(docker image ls --format '{{.Repository}}:{{.Tag}}' | awk 'index($0, "mtproto-meko:") == 1 || index($0, "mtproto-filter:") == 1')
if [[ -d "$BASE_DIR/app/mtproto-filter" && ! -L "$BASE_DIR/app/mtproto-filter" ]]; then
    mv -- "$BASE_DIR/app/mtproto-filter" "$BACKUP_DIR/legacy-root/app-mtproto-filter"
fi
if [[ -d "$BASE_DIR/app/meko" && ! -L "$BASE_DIR/app/meko" ]]; then
    rm -rf -- "$BASE_DIR/app/meko"
fi
legacy_host_backup="$BACKUP_DIR/host-config/legacy-filter"
install -d -m 0700 "$legacy_host_backup"
for config_dir in /etc/modules-load.d /etc/sysctl.d; do
    [[ -d "$config_dir" ]] || continue
    while IFS= read -r -d '' legacy_file; do
        [[ -f "$legacy_file" && ! -L "$legacy_file" ]] || continue
        case "$config_dir" in
            */modules-load.d)
                expected=$'nf_conntrack\nnf_conntrack_netlink\nnfnetlink_queue'
                ;;
            */sysctl.d)
                expected='net.netfilter.nf_conntrack_acct=1'
                ;;
        esac
        if [[ "$(cat -- "$legacy_file")" == "$expected" ]]; then
            cp -p -- "$legacy_file" "$legacy_host_backup/$(basename "$config_dir")-$(basename "$legacy_file")"
            rm -f -- "$legacy_file"
        fi
    done < <(find "$config_dir" -maxdepth 1 -type f \( -iname '*telemtproto*meko*' -o -iname '*telemtproto*meiko*' \) -print0)
done
for legacy_file in /etc/modules-load.d/telemtproto-filter.conf /etc/sysctl.d/90-telemtproto-filter.conf; do
    [[ -f "$legacy_file" && ! -L "$legacy_file" ]] || continue
    case "$legacy_file" in
        */modules-load.d/*) expected=$'nf_conntrack\nnf_conntrack_netlink\nnfnetlink_queue' ;;
        */sysctl.d/*) expected='net.netfilter.nf_conntrack_acct=1' ;;
    esac
    if [[ "$(cat -- "$legacy_file")" == "$expected" ]]; then
        cp -p -- "$legacy_file" "$legacy_host_backup/$(basename "$legacy_file")"
        rm -f -- "$legacy_file"
    fi
done
 rmdir "$legacy_host_backup" 2>/dev/null || true
if [[ -n "$OLD_CADDY_DATA_VOLUME" ]]; then
    docker volume rm "$OLD_CADDY_DATA_VOLUME" >/dev/null 2>&1 || true
fi
if [[ -n "$OLD_CADDY_CONFIG_VOLUME" && "$OLD_CADDY_CONFIG_VOLUME" != "$OLD_CADDY_DATA_VOLUME" ]]; then
    docker volume rm "$OLD_CADDY_CONFIG_VOLUME" >/dev/null 2>&1 || true
fi
if ! printf '%s\n' "${BACKUP_DIR##*/}" > "$BACKUP_DIR/.completed" \
    || ! python3 "$BASE_DIR/app/backup.py" rotate-migrations "${BACKUP_DIR##*/}"; then
    echo "Обновление установлено. Ротация резервных каталогов не завершена." >&2
fi
echo "Структура TeleMTProto перенесена. Резервная копия: $BACKUP_DIR"
