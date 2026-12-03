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
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="$BASE_DIR/backups/structure-migration-$STAMP"
OLD_COMPOSE=""
OLD_CLI_TARGET=""
OLD_CLI_PRESENT=0
OLD_PANEL_IMAGE=""
OLD_CADDY_DATA_VOLUME=""
OLD_CADDY_CONFIG_VOLUME=""
DB_SOURCE_REL=""
MUTATION_STARTED=0
COMMITTED=0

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
    .dockerignore .gitignore compose.yaml Dockerfile install.sh LICENSE README.md version \
    app/Caddyfile app/mtproto.sh app/project.py app/setup.sh app/update.sh app/caddy.sh app/proxy.py app/policy.py \
    web/server.py web/control.py web/config.py web/database.py web/auth.py web/telemt.py web/stats.py \
    web/settings.py web/routes.py web/updates.py web/changelog.json web/index.html web/connect.sh web/page.sh \
    telemt/config.toml data/.gitkeep backups/.gitkeep; do
    source="$PACKAGE_ROOT/$rel"
    [[ -f "$source" && ! -L "$source" ]] || {
        echo "В пакете не найден безопасный обязательный файл: $rel" >&2
        exit 1
    }
done
for rel in .env compose.yaml compose docker-compose.yml app web data telemt; do
    target="$BASE_DIR/$rel"
    [[ ! -L "$target" ]] || {
        echo "Отказ: установленный путь $target является символической ссылкой." >&2
        exit 1
    }
done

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

install -d -m 0700 "$BACKUP_DIR" "$BACKUP_DIR/legacy-root" "$BACKUP_DIR/caddy-data" "$BACKUP_DIR/caddy-config" "$BACKUP_DIR/telemt"
cp -p -- "$BASE_DIR/.env" "$BACKUP_DIR/.env"
chmod 0600 "$BACKUP_DIR/.env"
tar -C "$BASE_DIR" --exclude='./backups' -czf "$BACKUP_DIR/project-before.tar.gz" .
chmod 0600 "$BACKUP_DIR/project-before.tar.gz"

OLD_PANEL_IMAGE="$(docker inspect --format '{{.Image}}' mtproto-panel 2>/dev/null || true)"
OLD_PANEL_RUNNING=0
OLD_TELEMT_RUNNING=0
OLD_MASK_RUNNING=0
[[ "$(docker inspect --format '{{.State.Running}}' mtproto-panel 2>/dev/null || true)" == true ]] && OLD_PANEL_RUNNING=1
[[ "$(docker inspect --format '{{.State.Running}}' telemt 2>/dev/null || true)" == true ]] && OLD_TELEMT_RUNNING=1
[[ "$(docker inspect --format '{{.State.Running}}' mtproto-mask 2>/dev/null || true)" == true ]] && OLD_MASK_RUNNING=1
OLD_CADDY_DATA_VOLUME="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' mtproto-mask 2>/dev/null || true)"
OLD_CADDY_CONFIG_VOLUME="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/config"}}{{.Name}}{{end}}{{end}}' mtproto-mask 2>/dev/null || true)"
if [[ -n "$OLD_PANEL_IMAGE" ]]; then
    docker tag "$OLD_PANEL_IMAGE" "mtproto-panel:rollback-$STAMP"
fi
if docker inspect mtproto-mask >/dev/null 2>&1; then
    docker cp mtproto-mask:/data/. "$BACKUP_DIR/caddy-data/" >/dev/null
    docker cp mtproto-mask:/config/. "$BACKUP_DIR/caddy-config/" >/dev/null 2>&1 || true
fi

rollback() {
    local code=$?
    if (( MUTATION_STARTED && ! COMMITTED )); then
        trap - ERR INT TERM HUP
        set +e
        echo "Проверка новой структуры не прошла; возвращаю прежний запуск. Резервная копия: $BACKUP_DIR" >&2
        if [[ -f "$BACKUP_DIR/project-before.tar.gz" ]]; then
            tar -C "$BASE_DIR" -xzf "$BACKUP_DIR/project-before.tar.gz"
        fi
        if [[ -n "$DB_SOURCE_REL" && -f "$BACKUP_DIR/database-before.sqlite" ]]; then
            python3 - "$BASE_DIR" "$DB_SOURCE_REL" "$BACKUP_DIR/database-before.sqlite" <<'PY'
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
        cp -p -- "$BACKUP_DIR/.env" "$BASE_DIR/.env" 2>/dev/null || true
        chmod 0600 "$BASE_DIR/.env" 2>/dev/null || true
        if [[ -n "$OLD_PANEL_IMAGE" ]]; then
            docker tag "$OLD_PANEL_IMAGE" mtproto-panel:latest >/dev/null 2>&1 || true
        fi
        if (( OLD_CLI_PRESENT )); then
            ln -sfn "$OLD_CLI_TARGET" /usr/local/bin/mtproto 2>/dev/null || true
        elif [[ -L /usr/local/bin/mtproto ]] && [[ "$(readlink -- /usr/local/bin/mtproto)" == "$BASE_DIR/app/mtproto.sh" ]]; then
            rm -f -- /usr/local/bin/mtproto
        fi
        if [[ -n "$OLD_COMPOSE" && -f "$OLD_COMPOSE" ]]; then
            docker compose --env-file "$BASE_DIR/.env" -f "$OLD_COMPOSE" up -d --no-build --force-recreate panel telemt mtproto-mask >/dev/null 2>&1 || true
        fi
        echo "Старые службы запрошены к запуску; проверьте их состояние командой sudo mtproto status." >&2
    fi
    exit "$code"
}
trap 'rollback' ERR
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
MUTATION_STARTED=1

echo "Собираю новый образ панели до переключения служб..."
docker build --pull --tag mtproto-panel:structure-candidate "$PACKAGE_ROOT"

if (( OLD_PANEL_RUNNING )); then
    docker stop --time 20 mtproto-panel >/dev/null
fi

echo "Сохраняю SQLite и переношу рабочую копию в telemt/..."
python3 - "$BASE_DIR" "$BACKUP_DIR" <<'PY'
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
(base / "backups" / "current-db-source").write_text(str(source_path.relative_to(base)), encoding="utf-8")
os.chmod(base / "backups" / "current-db-source", 0o600)
print(str(source_path.relative_to(base)))
PY

DB_SOURCE_REL="$(cat "$BASE_DIR/backups/current-db-source" 2>/dev/null || true)"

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
install -d -m 0700 "$BASE_DIR/data/caddy" "$BASE_DIR/data/caddy-config"
cp -a -- "$BACKUP_DIR/caddy-data/." "$BASE_DIR/data/caddy/"
cp -a -- "$BACKUP_DIR/caddy-config/." "$BASE_DIR/data/caddy-config/" 2>/dev/null || true
chmod 0700 "$BASE_DIR/data" "$BASE_DIR/backups" "$BASE_DIR/data/caddy" "$BASE_DIR/data/caddy-config" "$BASE_DIR/telemt"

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
docker image tag mtproto-panel:structure-candidate mtproto-panel:latest

echo "Запускаю панель и Telemt; Caddy включу после проверки Telemt."
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --no-build --no-deps panel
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
        && [[ "$(docker inspect --format '{{.State.Health.Status}}' mtproto-panel 2>/dev/null || true)" == healthy ]]; then
        panel_ready=1
        break
    fi
    sleep 1
done
if (( ! panel_ready )); then
    docker logs --tail 100 mtproto-panel >&2 || true
    echo "Панель не прошла проверку здоровья." >&2
    false
fi

docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --force-recreate telemt
telemt_ready=0
for _ in $(seq 1 100); do
    if [[ "$(docker inspect --format '{{.State.Health.Status}}' telemt 2>/dev/null || true)" == healthy ]]; then
        telemt_ready=1
        break
    fi
    sleep 1
done
if (( ! telemt_ready )); then
    docker logs --tail 100 telemt >&2 || true
    echo "Telemt не прошёл проверку здоровья; Caddy не будет переключён." >&2
    false
fi

docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --force-recreate mtproto-mask
mask_ready=0
for _ in $(seq 1 45); do
    if [[ "$(docker inspect --format '{{.State.Health.Status}}' mtproto-mask 2>/dev/null || true)" == healthy ]]; then
        mask_ready=1
        break
    fi
    sleep 1
done
if (( ! mask_ready )); then
    docker logs --tail 100 mtproto-mask >&2 || true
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
    docker logs --tail 100 mtproto-mask >&2 || true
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

echo "Все службы прошли проверку; закрепляю новую структуру."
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
chmod 0700 "$BASE_DIR/backups" "$BASE_DIR/data" "$BASE_DIR/data/caddy" "$BASE_DIR/data/caddy-config" "$BASE_DIR/telemt"

COMMITTED=1
trap - ERR INT TERM HUP
if [[ -n "$OLD_CADDY_DATA_VOLUME" ]]; then
    docker volume rm "$OLD_CADDY_DATA_VOLUME" >/dev/null 2>&1 || true
fi
if [[ -n "$OLD_CADDY_CONFIG_VOLUME" && "$OLD_CADDY_CONFIG_VOLUME" != "$OLD_CADDY_DATA_VOLUME" ]]; then
    docker volume rm "$OLD_CADDY_CONFIG_VOLUME" >/dev/null 2>&1 || true
fi
rm -f -- "$BACKUP_DIR/current-db-source"
echo "Структура TeleMTProto перенесена. Резервная копия: $BACKUP_DIR"
