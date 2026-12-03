#!/usr/bin/env bash
set -Eeuo pipefail

if [[ ${EUID} -ne 0 ]]; then echo "Запустите от root: sudo $0 /путь/к/пакету/admin" >&2; exit 1; fi
PACKAGE_ROOT="${1:-}"
[[ -n "$PACKAGE_ROOT" && -d "$PACKAGE_ROOT" ]] || { echo "Укажите каталог пакета Telemtproto." >&2; exit 2; }
PACKAGE_ROOT="$(cd -- "$PACKAGE_ROOT" && pwd)"
BASE_DIR=/opt/mtproto
STAMP="$(date -u +%Y%m%dT%H%M%S%NZ)"
BACKUP_DIR="$BASE_DIR/backups/panel-update-$STAMP"
JOURNAL="$BASE_DIR/.update-in-progress"
ROLLING_BACK=0
PANEL_SWITCH_STARTED=0
OLD_PANEL_UNIT_PRESENT=0
OLD_PANEL_WAS_ACTIVE=0
OLD_PANEL_WAS_ENABLED=0
OLD_PANEL_CONTAINER_PRESENT=0
OLD_PANEL_CONTAINER_RUNNING=0
OLD_PANEL_IMAGE_ID=""
ROLLBACK_IMAGE_TAG=""
BUILD_CONTEXT=""
OLD_CERT_TIMER_WAS_ACTIVE=0
OLD_CERT_TIMER_WAS_ENABLED=0
OLD_CERT_SERVICE_WAS_ACTIVE=0

cleanup_build_context() {
    if [[ -n "$BUILD_CONTEXT" && -d "$BUILD_CONTEXT" ]]; then rm -rf -- "$BUILD_CONTEXT"; fi
}
trap cleanup_build_context EXIT

atomic_install() {
    local source="$1" destination="$2" mode="$3" temporary
    install -d -m 0755 "$(dirname -- "$destination")"
    temporary="$(mktemp "${destination}.tmp.XXXXXX")"
    if ! install -m "$mode" "$source" "$temporary"; then
        rm -f -- "$temporary"
        return 1
    fi
    sync -f "$temporary"
    mv -f -- "$temporary" "$destination"
    sync -f "$(dirname -- "$destination")"
}

atomic_text() {
    local destination="$1" contents="$2" mode="${3:-600}"
    python3 - "$destination" "$contents" "$mode" <<'PY'
from pathlib import Path
import os, sys, tempfile
path = Path(sys.argv[1]); data = sys.argv[2].encode(); mode = int(sys.argv[3], 8)
fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
try:
    os.fchmod(fd, mode)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data); stream.flush(); os.fsync(stream.fileno())
    os.replace(name, path)
    dirfd = os.open(path.parent, os.O_RDONLY)
    try: os.fsync(dirfd)
    finally: os.close(dirfd)
finally:
    try: os.unlink(name)
    except FileNotFoundError: pass
PY
}

remove_journal() {
    python3 - "$JOURNAL" <<'PY'
from pathlib import Path
import os, sys
path = Path(sys.argv[1]); path.unlink(missing_ok=True)
fd = os.open(path.parent, os.O_RDONLY)
try: os.fsync(fd)
finally: os.close(fd)
PY
}

[[ -d "$BASE_DIR" && ! -L "$BASE_DIR" && -f "$BASE_DIR/.env" && ! -L "$BASE_DIR/.env" ]] || {
    echo "Не найдена безопасная установленная панель в $BASE_DIR." >&2; exit 1;
}
[[ ! -L "$BASE_DIR/.env.example" ]] || { echo "Файл $BASE_DIR/.env.example является ссылкой; отказ от удаления." >&2; exit 1; }
for rel in compose docker-compose.yml; do
    [[ ! -L "$BASE_DIR/$rel" ]] || { echo "Файл $BASE_DIR/$rel является ссылкой; отказ от миграции." >&2; exit 1; }
done
[[ ! -L "$BASE_DIR/panel" ]] || { echo "Каталог $BASE_DIR/panel является ссылкой; отказ от миграции." >&2; exit 1; }
for rel in server.py mtproto_control.py config.py database.py auth.py telemt.py stats.py settings.py routes.py updates.py panel/server.py panel/mtproto_control.py; do
    [[ ! -L "$BASE_DIR/$rel" ]] || { echo "Файл $BASE_DIR/$rel является ссылкой; отказ от миграции." >&2; exit 1; }
done
[[ ! -L /etc/systemd/system/mtproto-panel.service ]] || {
    echo "Старая systemd-служба панели является символической ссылкой; автоматическая миграция остановлена." >&2; exit 1;
}
[[ ! -L "$BASE_DIR/systemd/mtproto-panel.service" ]] || {
    echo "Старая копия unit-файла панели является символической ссылкой; автоматическая миграция остановлена." >&2; exit 1;
}
[[ -f "$BASE_DIR/server.py" || -f "$BASE_DIR/panel/server.py" ]] || {
    echo "Не найдены файлы панели в плоском или прежнем каталоге $BASE_DIR." >&2; exit 1;
}
[[ -f "$PACKAGE_ROOT/.source-commit" && ! -L "$PACKAGE_ROOT/.source-commit" ]] || { echo "В пакете нет SHA исходного commit." >&2; exit 1; }
NEW_COMMIT="$(tr -d '[:space:]' < "$PACKAGE_ROOT/.source-commit")"
[[ "$NEW_COMMIT" =~ ^([0-9a-f]{40}|[0-9a-f]{64})$ ]] || { echo "Некорректный SHA исходного commit." >&2; exit 1; }
for required in \
    README.md install.sh version \
    compose .env web/server.py \
    Dockerfile .dockerignore \
    web/control.py web/config.py web/database.py web/auth.py web/telemt.py \
    web/stats.py web/settings.py web/routes.py web/updates.py web/changelog.json web/index.html \
    app/setup.sh web/connect.sh \
    web/page.sh app/caddy.sh \
    app/update.sh app/mtproto.sh app/proxy.py \
    app/project.py app/policy.py; do
    [[ -f "$PACKAGE_ROOT/$required" && ! -L "$PACKAGE_ROOT/$required" ]] || {
        echo "В пакете отсутствует обязательный безопасный файл $required." >&2; exit 1;
    }
done
if [[ -e /usr/local/bin/mtproto && ! -L /usr/local/bin/mtproto ]]; then
    echo "/usr/local/bin/mtproto занят другим файлом; отказ от перезаписи." >&2; exit 1
fi
if [[ -L /usr/local/bin/mtproto && "$(readlink -- /usr/local/bin/mtproto)" != "$BASE_DIR/scripts/mtproto" ]]; then
    echo "/usr/local/bin/mtproto указывает на другую программу; отказ от изменения." >&2; exit 1
fi
if [[ -e "$JOURNAL" && -L "$JOURNAL" ]]; then echo "Файл транзакции обновления является ссылкой; отказ." >&2; exit 1; fi

install -d -m 0700 "$BACKUP_DIR"
python3 - "$BASE_DIR" "$BACKUP_DIR" <<'PY'
from pathlib import Path
import os, shutil, sqlite3, sys
base, backup = map(Path, sys.argv[1:3])
files = [
    "server.py", "mtproto_control.py", "config.py", "database.py", "auth.py", "telemt.py", "stats.py", "settings.py", "routes.py", "updates.py", "changelog.json", "index.html", "panel/server.py", "panel/mtproto_control.py",
    "compose", "docker-compose.yml", "Dockerfile", ".dockerignore", "version", ".env.example", ".env", "source-commit",
    "scripts/setup.sh", "scripts/connect-page-functions.sh", "scripts/render-connect-page.sh", "scripts/enable-web-panel.sh",
    "scripts/renew-web-cert.sh", "scripts/update.sh", "scripts/mtproto", "scripts/proxy-control.py",
    "scripts/fetch-project.py", "scripts/ufw-http-policy.py", "scripts/ufw-port-policy.py", "scripts/http01-firewall.sh",
    "telemt/config.toml", "mask/nginx.conf", "mask/fullchain.pem", "mask/privkey.pem", "mask/deployed-cert.sha256", "mask/Caddyfile",
]
for rel in files:
    src = base / rel
    if not src.is_file() or src.is_symlink():
        continue
    target = backup / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, target)
    mode = 0o600 if Path(rel).name in {".env", "config.toml", "privkey.pem", "nginx.conf", "source-commit", "deployed-cert.sha256", "Caddyfile"} else 0o640
    os.chmod(target, mode)
db = base / "data/mtproto.db"
if db.is_file() and not db.is_symlink():
    target = backup / "data/mtproto.db"
    target.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        dest = sqlite3.connect(target, timeout=10)
        try: source.backup(dest)
        finally: dest.close()
    finally: source.close()
    os.chmod(target, 0o600)
PY
if [[ -f "$BASE_DIR/systemd/mtproto-panel.service" && ! -L "$BASE_DIR/systemd/mtproto-panel.service" ]]; then
    install -d -m 0700 "$BACKUP_DIR/legacy-systemd"
    install -m 0600 "$BASE_DIR/systemd/mtproto-panel.service" "$BACKUP_DIR/legacy-systemd/mtproto-panel.service"
fi
install -d -m 0700 "$BACKUP_DIR/systemd"
for unit in mtproto-panel.service mtproto-web-cert-renew.service mtproto-web-cert-renew.timer; do
    if [[ -L "/etc/systemd/system/$unit" ]]; then
        echo "Файл /etc/systemd/system/$unit является ссылкой; отказ от безопасного обновления." >&2
        exit 1
    fi
    if [[ -f "/etc/systemd/system/$unit" && ! -L "/etc/systemd/system/$unit" ]]; then
        install -m 0600 "/etc/systemd/system/$unit" "$BACKUP_DIR/systemd/$unit"
    fi
done

if [[ -f /etc/systemd/system/mtproto-panel.service ]]; then OLD_PANEL_UNIT_PRESENT=1; fi
if systemctl is-active --quiet mtproto-panel.service; then OLD_PANEL_WAS_ACTIVE=1; fi
if systemctl is-enabled --quiet mtproto-panel.service; then OLD_PANEL_WAS_ENABLED=1; fi
if systemctl is-active --quiet mtproto-web-cert-renew.timer; then OLD_CERT_TIMER_WAS_ACTIVE=1; fi
if systemctl is-enabled --quiet mtproto-web-cert-renew.timer; then OLD_CERT_TIMER_WAS_ENABLED=1; fi
if systemctl is-active --quiet mtproto-web-cert-renew.service; then OLD_CERT_SERVICE_WAS_ACTIVE=1; fi
if docker inspect mtproto-panel >/dev/null 2>&1; then
    OLD_PANEL_CONTAINER_PRESENT=1
    OLD_PANEL_IMAGE_ID="$(docker inspect --format '{{.Image}}' mtproto-panel 2>/dev/null || true)"
    if [[ "$(docker inspect --format '{{.State.Running}}' mtproto-panel 2>/dev/null || true)" == true ]]; then
        OLD_PANEL_CONTAINER_RUNNING=1
    fi
    if [[ "$OLD_PANEL_IMAGE_ID" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        ROLLBACK_IMAGE_TAG="mtproto-panel:rollback-$STAMP"
        docker tag "$OLD_PANEL_IMAGE_ID" "$ROLLBACK_IMAGE_TAG"
    else
        OLD_PANEL_IMAGE_ID=""
    fi
fi

# Build from the downloaded source package while the current panel is still serving requests.
BUILD_CONTEXT="$(mktemp -d /tmp/mtproto-panel-build.XXXXXX)"
chmod 0700 "$BUILD_CONTEXT"
install -m 0644 "$PACKAGE_ROOT/Dockerfile" "$BUILD_CONTEXT/Dockerfile"
install -m 0644 "$PACKAGE_ROOT/.dockerignore" "$BUILD_CONTEXT/.dockerignore"
install -m 0644 "$PACKAGE_ROOT/web/server.py" "$BUILD_CONTEXT/server.py"
install -m 0644 "$PACKAGE_ROOT/web/control.py" "$BUILD_CONTEXT/mtproto_control.py"
for module in config database auth telemt stats settings routes updates; do
    install -m 0644 "$PACKAGE_ROOT/web/$module.py" "$BUILD_CONTEXT/$module.py"
done
install -m 0644 "$PACKAGE_ROOT/web/changelog.json" "$BUILD_CONTEXT/changelog.json"
install -m 0644 "$PACKAGE_ROOT/web/index.html" "$BUILD_CONTEXT/index.html"
if ! docker build --pull --tag mtproto-panel:latest "$BUILD_CONTEXT"; then
    if [[ -n "$OLD_PANEL_IMAGE_ID" ]]; then docker tag "$OLD_PANEL_IMAGE_ID" mtproto-panel:latest >/dev/null 2>&1 || true; fi
    if [[ -n "$ROLLBACK_IMAGE_TAG" ]]; then docker image rm "$ROLLBACK_IMAGE_TAG" >/dev/null 2>&1 || true; fi
    echo "Не удалось собрать новый образ панели; текущая панель не была остановлена." >&2
    exit 1
fi

# Preserve the Docker volume name currently used by the installed version.
python3 - "$BASE_DIR" <<'PY'
from pathlib import Path
import os, re, shlex, tempfile, sys
base = Path(sys.argv[1]); compose = base / "compose"; legacy = base / "docker-compose.yml"; env_file = base / ".env"
if compose.is_symlink() or legacy.is_symlink() or env_file.is_symlink(): raise SystemExit("Отказ: Compose-файл или .env является ссылкой.")
current = compose if compose.is_file() else legacy
if not current.is_file(): raise SystemExit("Не найден существующий Compose-файл Telemt.")
match = re.search(r"(?m)^[ ]+name:\s*(\$\{TELEMT_DATA_VOLUME:-mtproto-telemt-data\}|mtproto-telemt-data|dfc-mtproto-telemt-data)\s*$", current.read_text())
if not match: raise SystemExit("Не удалось определить текущее имя Docker volume Telemt.")
configured = match.group(1); lines = env_file.read_text().splitlines()
keys = [i for i, line in enumerate(lines) if line.startswith("TELEMT_DATA_VOLUME=")]
if configured in {"mtproto-telemt-data", "dfc-mtproto-telemt-data"}: volume = configured
else:
    volume = "mtproto-telemt-data"
    if keys:
        values = shlex.split(lines[keys[-1]].split("=", 1)[1], comments=False, posix=True)
        if values: volume = values[0]
    if volume not in {"mtproto-telemt-data", "dfc-mtproto-telemt-data"}: raise SystemExit("В .env задано неизвестное имя Docker volume Telemt.")
if keys: lines[keys[-1]] = f"TELEMT_DATA_VOLUME={volume}"
else: lines.append(f"TELEMT_DATA_VOLUME={volume}")
fd, name = tempfile.mkstemp(prefix=".env.", dir=base)
try:
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write("\n".join(lines) + "\n"); stream.flush(); os.fsync(stream.fileno())
    os.replace(name, env_file); os.chmod(env_file, 0o600)
finally:
    try: os.unlink(name)
    except FileNotFoundError: pass
PY

rollback() {
    local code="${1:-1}" panel_port="9088" ready=0
    (( ROLLING_BACK )) && return 0
    ROLLING_BACK=1
    trap - ERR INT TERM HUP
    set +e
    echo "Обновление не прошло. Восстанавливаю резервную копию $BACKUP_DIR." >&2
    if (( PANEL_SWITCH_STARTED )); then
        docker rm -f mtproto-panel >/dev/null 2>&1 || true
    fi
    if [[ -d "$BACKUP_DIR/legacy-panel" && ! -L "$BASE_DIR/panel" && ! -e "$BASE_DIR/panel" ]]; then
        mv -- "$BACKUP_DIR/legacy-panel" "$BASE_DIR/panel"
    fi
    for rel in server.py mtproto_control.py config.py database.py auth.py telemt.py stats.py settings.py routes.py updates.py changelog.json index.html panel/server.py panel/mtproto_control.py compose docker-compose.yml Dockerfile .dockerignore version .env.example .env \
        scripts/setup.sh scripts/connect-page-functions.sh scripts/render-connect-page.sh scripts/enable-web-panel.sh \
        scripts/renew-web-cert.sh scripts/migrate-caddy.sh scripts/update.sh scripts/mtproto scripts/proxy-control.py \
        scripts/fetch-project.py scripts/ufw-http-policy.py scripts/ufw-port-policy.py scripts/http01-firewall.sh source-commit \
        telemt/config.toml mask/nginx.conf mask/fullchain.pem mask/privkey.pem mask/deployed-cert.sha256 mask/Caddyfile; do
        if [[ -f "$BACKUP_DIR/$rel" ]]; then
            mode=0644
            case "$rel" in
                .env|telemt/config.toml|mask/nginx.conf|mask/privkey.pem|source-commit|mask/deployed-cert.sha256|mask/Caddyfile) mode=0600 ;;
                Dockerfile|.dockerignore) mode=0644 ;;
                scripts/setup.sh|scripts/render-connect-page.sh|scripts/enable-web-panel.sh|scripts/renew-web-cert.sh|scripts/migrate-caddy.sh|scripts/update.sh|scripts/mtproto|scripts/proxy-control.py|scripts/fetch-project.py|scripts/ufw-http-policy.py|scripts/ufw-port-policy.py|scripts/http01-firewall.sh) mode=0755 ;;
            esac
            atomic_install "$BACKUP_DIR/$rel" "$BASE_DIR/$rel" "$mode"
        else
            case "$rel" in
                server.py|mtproto_control.py|config.py|database.py|auth.py|telemt.py|stats.py|settings.py|routes.py|updates.py|changelog.json|index.html|panel/server.py|panel/mtproto_control.py|compose|docker-compose.yml|Dockerfile|.dockerignore|scripts/setup.sh|scripts/mtproto|scripts/proxy-control.py|scripts/fetch-project.py|scripts/ufw-http-policy.py|scripts/ufw-port-policy.py|scripts/http01-firewall.sh|scripts/migrate-caddy.sh|source-commit|mask/deployed-cert.sha256|mask/Caddyfile) rm -f -- "$BASE_DIR/$rel" ;;
            esac
        fi
    done
    if [[ -f "$BACKUP_DIR/data/mtproto.db" && ! -L "$BACKUP_DIR/data/mtproto.db" ]]; then
        rm -f -- "$BASE_DIR/data/mtproto.db-wal" "$BASE_DIR/data/mtproto.db-shm"
        atomic_install "$BACKUP_DIR/data/mtproto.db" "$BASE_DIR/data/mtproto.db" 0600
    fi
    if [[ -f "$BACKUP_DIR/legacy-systemd/mtproto-panel.service" ]]; then
        atomic_install "$BACKUP_DIR/legacy-systemd/mtproto-panel.service" "$BASE_DIR/systemd/mtproto-panel.service" 0644
    else
        rm -f -- "$BASE_DIR/systemd/mtproto-panel.service"
    fi
    for unit in mtproto-panel.service mtproto-web-cert-renew.service mtproto-web-cert-renew.timer; do
        if [[ -f "$BACKUP_DIR/systemd/$unit" ]]; then
            atomic_install "$BACKUP_DIR/systemd/$unit" "/etc/systemd/system/$unit" 0644
        else
            rm -f -- "/etc/systemd/system/$unit"
        fi
    done
    systemctl daemon-reload || true
    if (( OLD_CERT_TIMER_WAS_ENABLED )); then systemctl enable mtproto-web-cert-renew.timer >/dev/null 2>&1 || true
    else systemctl disable mtproto-web-cert-renew.timer >/dev/null 2>&1 || true; fi
    if (( OLD_CERT_TIMER_WAS_ACTIVE )); then systemctl start mtproto-web-cert-renew.timer >/dev/null 2>&1 || true
    else systemctl stop mtproto-web-cert-renew.timer >/dev/null 2>&1 || true; fi
    if (( OLD_CERT_SERVICE_WAS_ACTIVE )); then systemctl start mtproto-web-cert-renew.service >/dev/null 2>&1 || true
    else systemctl stop mtproto-web-cert-renew.service >/dev/null 2>&1 || true; fi
    if [[ -f "$BACKUP_DIR/systemd/mtproto-panel.service" ]]; then
        if (( OLD_PANEL_WAS_ENABLED )); then systemctl enable mtproto-panel.service || true
        else systemctl disable mtproto-panel.service >/dev/null 2>&1 || true; fi
        if (( OLD_PANEL_WAS_ACTIVE )); then systemctl start mtproto-panel.service || true; fi
    elif (( OLD_PANEL_CONTAINER_PRESENT )); then
        if [[ -n "$OLD_PANEL_IMAGE_ID" ]]; then
            docker tag "$OLD_PANEL_IMAGE_ID" mtproto-panel:latest >/dev/null 2>&1 || true
        fi
        docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose" up -d --no-deps panel || true
    fi
    panel_port="$(python3 - "$BASE_DIR/.env" <<'PY'
from pathlib import Path
import shlex, sys
for line in Path(sys.argv[1]).read_text().splitlines():
    if line.startswith("PANEL_PORT="):
        values=shlex.split(line.split("=",1)[1], comments=False, posix=True)
        print(values[0] if values else "9088"); break
else: print("9088")
PY
)"
    for _ in $(seq 1 30); do
        if curl --silent --fail --max-time 2 "http://127.0.0.1:${panel_port}/healthz" >/dev/null 2>&1; then ready=1; break; fi
        sleep 1
    done
    if (( ! OLD_PANEL_WAS_ACTIVE && ! OLD_PANEL_CONTAINER_PRESENT )); then ready=0; fi
    if (( ready )); then remove_journal; else echo "Панель не подтвердила восстановление; журнал обновления оставлен для следующего запуска." >&2; fi
    return "$code"
}
trap 'rollback 1; exit 1' ERR
trap 'rollback 130; exit 130' INT
trap 'rollback 143; exit 143' TERM
trap 'rollback 129; exit 129' HUP

# Journal is durable before the first live application file is replaced.
atomic_text "$JOURNAL" "$(printf '%s\n' "$NEW_COMMIT")" 600
PANEL_SWITCH_STARTED=1
if (( OLD_PANEL_WAS_ACTIVE )); then
    systemctl stop mtproto-panel.service
fi
if (( OLD_PANEL_CONTAINER_RUNNING )); then
    docker stop --time 20 mtproto-panel >/dev/null
fi
python3 - "$BASE_DIR" "$BACKUP_DIR" <<'PY'
from pathlib import Path
import os, shutil, sqlite3, sys
base, backup = map(Path, sys.argv[1:3])
for rel in (".env", "compose", "server.py", "mtproto_control.py", "config.py", "database.py", "auth.py", "telemt.py", "stats.py", "settings.py", "routes.py", "updates.py", "changelog.json", "index.html", "version", "telemt/config.toml", "mask/nginx.conf", "mask/fullchain.pem", "mask/privkey.pem", "mask/deployed-cert.sha256", "mask/Caddyfile"):
    source = base / rel
    if not source.is_file() or source.is_symlink():
        continue
    target = backup / rel
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    shutil.copy2(source, target)
    mode = 0o600 if Path(rel).name in {".env", "config.toml", "nginx.conf", "privkey.pem", "deployed-cert.sha256", "Caddyfile"} else 0o640
    os.chmod(target, mode)
db = base / "data/mtproto.db"
if db.is_file() and not db.is_symlink():
    target = backup / "data/mtproto.db"
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    source = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        dest = sqlite3.connect(target, timeout=10)
        try: source.backup(dest)
        finally: dest.close()
    finally: source.close()
    os.chmod(target, 0o600)
PY

atomic_install "$PACKAGE_ROOT/compose" "$BASE_DIR/compose" 0644
atomic_install "$PACKAGE_ROOT/Dockerfile" "$BASE_DIR/Dockerfile" 0644
atomic_install "$PACKAGE_ROOT/.dockerignore" "$BASE_DIR/.dockerignore" 0644
atomic_install "$PACKAGE_ROOT/web/server.py" "$BASE_DIR/server.py" 0644
atomic_install "$PACKAGE_ROOT/web/control.py" "$BASE_DIR/mtproto_control.py" 0644
for module in config database auth telemt stats settings routes updates; do
    atomic_install "$PACKAGE_ROOT/web/$module.py" "$BASE_DIR/$module.py" 0644
done
atomic_install "$PACKAGE_ROOT/web/changelog.json" "$BASE_DIR/changelog.json" 0644
atomic_install "$PACKAGE_ROOT/web/index.html" "$BASE_DIR/index.html" 0644
atomic_install "$PACKAGE_ROOT/version" "$BASE_DIR/version" 0644
atomic_install "$PACKAGE_ROOT/app/setup.sh" "$BASE_DIR/scripts/setup.sh" 0755
atomic_install "$PACKAGE_ROOT/web/connect.sh" "$BASE_DIR/scripts/connect-page-functions.sh" 0644
atomic_install "$PACKAGE_ROOT/web/page.sh" "$BASE_DIR/scripts/render-connect-page.sh" 0755
atomic_install "$PACKAGE_ROOT/app/caddy.sh" "$BASE_DIR/scripts/migrate-caddy.sh" 0755
atomic_install "$PACKAGE_ROOT/app/update.sh" "$BASE_DIR/scripts/update.sh" 0755
atomic_install "$PACKAGE_ROOT/app/proxy.py" "$BASE_DIR/scripts/proxy-control.py" 0755
atomic_install "$PACKAGE_ROOT/app/project.py" "$BASE_DIR/scripts/fetch-project.py" 0755
atomic_install "$PACKAGE_ROOT/app/policy.py" "$BASE_DIR/scripts/ufw-port-policy.py" 0755
python3 - "$BASE_DIR" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import server
if not server.apply_runtime_config(env=server.load_env(), manage_proxy=False):
    raise SystemExit("Не удалось заново собрать Telemt и Caddy-конфигурацию.")
PY
systemctl daemon-reload

PANEL_PORT="$(python3 - "$BASE_DIR/.env" <<'PY'
from pathlib import Path
import shlex, sys
values={}
for line in Path(sys.argv[1]).read_text().splitlines():
    if not line.strip() or line.lstrip().startswith("#") or "=" not in line: continue
    key,value=line.split("=",1); parts=shlex.split(value,comments=False,posix=True); values[key.strip()]=parts[0] if parts else ""
print(values.get("PANEL_PORT","9088"))
PY
)"
if [[ ! "$PANEL_PORT" =~ ^[0-9]{1,5}$ ]] || (( PANEL_PORT < 1 || PANEL_PORT > 65535 )); then
    echo "Некорректный PANEL_PORT в .env." >&2
    rollback 1
    exit 1
fi

docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose" config --quiet
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose" up -d --no-deps panel
PANEL_READY=0
for _ in $(seq 1 30); do
    if curl --silent --show-error --fail --max-time 2 "http://127.0.0.1:${PANEL_PORT}/healthz" >/dev/null; then PANEL_READY=1; break; fi
    sleep 1
done
if (( PANEL_READY != 1 )); then
    docker logs --tail 100 mtproto-panel >&2 || true
    echo "Панель не ответила на /healthz после обновления." >&2
    rollback 1
    exit 1
fi

read_env_value() {
    python3 - "$BASE_DIR/.env" "$1" <<'PY'
from pathlib import Path
import shlex, sys
path, key = Path(sys.argv[1]), sys.argv[2]
for line in path.read_text().splitlines():
    if line.startswith(key + "="):
        parts=shlex.split(line.split("=",1)[1], comments=False, posix=True)
        print(parts[0] if parts else ""); break
else: print("")
PY
}

WEB_PROXY_MODE="$(read_env_value WEB_PROXY_MODE)"
CADDY_READY=0
if [[ "$WEB_PROXY_MODE" == nginx ]]; then
    if ! MT_PROTO_UPDATE_COMMIT="$NEW_COMMIT" "$BASE_DIR/scripts/migrate-caddy.sh"; then
        echo "Переход с Nginx на Caddy не прошёл. Восстанавливаю предыдущую версию проекта." >&2
        rollback 1
        exit 1
    fi
    WEB_PROXY_MODE="$(read_env_value WEB_PROXY_MODE)"
    if [[ "$WEB_PROXY_MODE" == caddy ]]; then
        CADDY_READY=1
    fi
elif [[ "$WEB_PROXY_MODE" == caddy ]]; then
    CADDY_DOMAIN="$(read_env_value FAKE_DOMAIN)"
    if [[ -z "$CADDY_DOMAIN" ]]; then CADDY_DOMAIN="$(read_env_value SERVER_IP)"; fi
    CADDY_PORT="$(read_env_value MTPROTO_MASK_PORT)"
    PROXY_PORT="$(read_env_value PROXY_PORT)"
    if [[ -z "$PROXY_PORT" ]]; then PROXY_PORT=443; fi
    if [[ ! "$CADDY_DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ \
        || ! "$CADDY_PORT" =~ ^[0-9]{1,5}$ \
        || ! "$PROXY_PORT" =~ ^[0-9]{1,5}$ ]] \
        || (( CADDY_PORT < 1 || CADDY_PORT > 65535 || PROXY_PORT < 1 || PROXY_PORT > 65535 )); then
        echo "В .env некорректны домен или порт Caddy." >&2
        rollback 1
        exit 1
    fi

    for _ in $(seq 1 120); do
        mask_running="$(docker inspect --format '{{.State.Running}}' mtproto-mask 2>/dev/null || true)"
        if [[ "$mask_running" == true ]] && curl --silent --show-error --fail --max-time 5 \
            --resolve "$CADDY_DOMAIN:$CADDY_PORT:127.0.0.1" \
            "https://$CADDY_DOMAIN:$CADDY_PORT/healthz" >/dev/null 2>&1; then
            telemt_state="$(docker inspect --format '{{.State.Status}}' telemt 2>/dev/null || true)"
            if [[ "$telemt_state" == exited ]]; then
                CADDY_READY=1
                break
            fi
            telemt_health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' telemt 2>/dev/null || true)"
            if [[ "$telemt_health" == healthy ]] && curl --silent --show-error --fail --max-time 5 \
                --resolve "$CADDY_DOMAIN:$PROXY_PORT:127.0.0.1" \
                "https://$CADDY_DOMAIN:$PROXY_PORT/healthz" >/dev/null 2>&1; then
                CADDY_READY=1
                break
            fi
        fi
        sleep 1
    done
else
    echo "Обновление ожидает WEB_PROXY_MODE=caddy или старую конфигурацию nginx." >&2
fi
if (( CADDY_READY != 1 )); then
    docker logs --tail 100 mtproto-mask >&2 || true
    echo "Caddy не подтвердил HTTPS и /healthz; обновление будет отменено." >&2
    rollback 1
    exit 1
fi

# Keep the previous Certbot units in BACKUP_DIR for rollback, then retire them only
# after Caddy serves a trusted HTTPS health response.
if systemctl is-active --quiet mtproto-web-cert-renew.timer \
    || systemctl is-enabled --quiet mtproto-web-cert-renew.timer; then
    systemctl disable --now mtproto-web-cert-renew.timer
fi
if systemctl is-active --quiet mtproto-web-cert-renew.service; then
    systemctl stop mtproto-web-cert-renew.service
fi
rm -f -- /etc/systemd/system/mtproto-web-cert-renew.service /etc/systemd/system/mtproto-web-cert-renew.timer
systemctl daemon-reload
rm -f -- "$BASE_DIR/scripts/enable-web-panel.sh" "$BASE_DIR/scripts/renew-web-cert.sh" \
    "$BASE_DIR/scripts/http01-firewall.sh" "$BASE_DIR/scripts/ufw-http-policy.py"

# Retire the systemd runtime only after the Docker panel has passed its health check.
if (( OLD_PANEL_UNIT_PRESENT )); then
    systemctl disable --now mtproto-panel.service
    rm -f -- /etc/systemd/system/mtproto-panel.service
    systemctl daemon-reload
fi
rm -f -- "$BASE_DIR/systemd/mtproto-panel.service"
rmdir -- "$BASE_DIR/systemd" 2>/dev/null || true

# Retire the old runtime template after preserving it in this update's rollback backup.
rm -f -- "$BASE_DIR/.env.example"
rm -f -- "$BASE_DIR/docker-compose.yml"

# Remove only the two known legacy application files; preserve any unrelated contents.
rm -f -- "$BASE_DIR/panel/server.py" "$BASE_DIR/panel/mtproto_control.py"
if [[ -d "$BASE_DIR/panel" && ! -L "$BASE_DIR/panel" ]]; then
    if find "$BASE_DIR/panel" -mindepth 1 -maxdepth 1 -print -quit | grep -q .; then
        mv -- "$BASE_DIR/panel" "$BACKUP_DIR/legacy-panel"
    else
        rmdir -- "$BASE_DIR/panel"
    fi
fi

if [[ ! -e /usr/local/bin/mtproto && ! -L /usr/local/bin/mtproto ]]; then ln -s "$BASE_DIR/scripts/mtproto" /usr/local/bin/mtproto; fi
atomic_text "$BASE_DIR/source-commit" "$(printf '%s\n' "$NEW_COMMIT")" 600
remove_journal
trap - ERR INT TERM HUP
PANEL_SWITCH_STARTED=0
if [[ -n "$ROLLBACK_IMAGE_TAG" ]]; then
    docker image rm "$ROLLBACK_IMAGE_TAG" >/dev/null 2>&1 || true
fi
echo "Панель обновлена до commit ${NEW_COMMIT:0:12}. Резервная копия: $BACKUP_DIR"
