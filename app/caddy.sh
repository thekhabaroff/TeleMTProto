#!/usr/bin/env bash
set -Eeuo pipefail

if [[ ${EUID} -ne 0 ]]; then
    echo "Запустите проверку Caddy от root." >&2
    exit 1
fi

BASE_DIR=/opt/mtproto
[[ -f "$BASE_DIR/.env" && ! -L "$BASE_DIR/.env" ]] || {
    echo "Не найден безопасный файл $BASE_DIR/.env." >&2
    exit 1
}
[[ -f "$BASE_DIR/compose.yaml" && ! -L "$BASE_DIR/compose.yaml" ]] || {
    echo "Не найден безопасный файл $BASE_DIR/compose.yaml." >&2
    exit 1
}
exec 8>/run/lock/mtproto-caddy-check.lock
if ! flock -n 8; then
    echo "Проверка Caddy уже выполняется." >&2
    exit 1
fi

python3 - "$BASE_DIR" <<'PY'
from pathlib import Path
import sys
base = Path(sys.argv[1])
sys.path.insert(0, str(base / "web"))
import control
sys.modules["mtproto_control"] = control
import server
env = server.load_env()
env["WEB_PROXY_MODE"] = "caddy"
if not server.apply_runtime_config(env=env, manage_proxy=False):
    raise SystemExit("Не удалось создать конфигурацию Telemt.")
PY

docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" config --quiet
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" run --rm --no-deps mtproto-mask \
    caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
docker compose --env-file "$BASE_DIR/.env" -f "$BASE_DIR/compose.yaml" up -d --force-recreate telemt

telemt_ready=0
for _ in $(seq 1 90); do
    if [[ "$(docker container inspect --format '{{.State.Health.Status}}' telemt 2>/dev/null || true)" == healthy ]]; then
        telemt_ready=1
        break
    fi
    sleep 1
done
if (( ! telemt_ready )); then
    docker logs --tail 100 telemt >&2 || true
    echo "Telemt не готов; Caddy не будет перезапущен." >&2
    exit 1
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
    exit 1
fi

python3 - "$BASE_DIR" <<'PY'
from pathlib import Path
import shlex, sys
base = Path(sys.argv[1])
env = {}
for line in (base / ".env").read_text(encoding="utf-8").splitlines():
    if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
        continue
    key, raw = line.split("=", 1)
    values = shlex.split(raw, comments=False, posix=True)
    env[key.strip()] = values[0] if values else ""
domain = env.get("SERVER_IP", "")
port = env.get("PROXY_PORT", "443")
if not domain or not port.isdecimal() or not 1 <= int(port) <= 65535:
    raise SystemExit("Проверьте SERVER_IP и PROXY_PORT в .env.")
raise SystemExit(0 if __import__("subprocess").run([
    "curl", "--silent", "--show-error", "--fail", "--max-time", "8",
    "--resolve", f"{domain}:{port}:127.0.0.1",
    f"https://{domain}:{port}/healthz",
], stdout=__import__("subprocess").DEVNULL, stderr=__import__("subprocess").DEVNULL).returncode == 0 else "HTTPS через Caddy пока не отвечает.")
PY

echo "Telemt и Caddy прошли проверку; 80/tcp не открывался."
