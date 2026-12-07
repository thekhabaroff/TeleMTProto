"""Project-owned control helpers for the MTProto Docker service.

This module deliberately invokes only Docker Compose and never sources a manager shell.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time

BASE_DIR = Path("/opt/mtproto")
ENV_FILE = BASE_DIR / ".env"
COMPOSE_FILE = BASE_DIR / "compose.yaml"
DB_FILE = BASE_DIR / "telemt" / "mtproto.db"
BACKUP_DIR = BASE_DIR / "backups"
SERVICE = "telemt"


def panel_service_compose(panel_port=9088):
    """Return the panel service stanza shared by the static and rendered Compose files."""
    try:
        panel_port = int(panel_port)
    except (TypeError, ValueError) as exc:
        raise ValueError("Некорректный порт панели") from exc
    if not 1 <= panel_port <= 65535:
        raise ValueError("Некорректный порт панели")
    return f'''
  panel:
    image: telemtproto:latest
    build:
      context: /opt/mtproto
      dockerfile: Dockerfile
    container_name: telemtproto
    restart: unless-stopped
    network_mode: host
    env_file:
      - /opt/mtproto/.env
    environment:
      PANEL_PORT: '{panel_port}'
      MTPROTO_PANEL_CONTAINER: "1"
      DOCKER_CONFIG: /tmp/docker
      PYTHONDONTWRITEBYTECODE: "1"
    volumes:
      - /opt/mtproto:/opt/mtproto
      - /var/www/html:/var/www/html
      - /var/run/docker.sock:/var/run/docker.sock
    cap_add:
      - NET_ADMIN
    security_opt:
      - no-new-privileges:true
    read_only: true
    tmpfs:
      - /tmp
      - /run
      - /var/tmp
    healthcheck:
      test: ["CMD", "python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:{panel_port}/healthz', timeout=3)"]
      interval: 30s
      timeout: 5s
      start_period: 10s
      retries: 3
    logging:
      driver: "json-file"
      options:
        max-size: "5m"
        max-file: "3"
'''


@dataclass
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


def run(cmd, timeout=30):
    try:
        result = subprocess.run(
            cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, check=False,
        )
        return CommandResult(result.returncode, result.stdout, result.stderr)
    except Exception as exc:
        return CommandResult(1, "", str(exc))


def compose(*args, timeout=90):
    if not COMPOSE_FILE.is_file() or COMPOSE_FILE.is_symlink():
        return CommandResult(1, "", "Не найден безопасный файл compose")
    command = [
        "docker", "compose", "--project-name", "mtproto",
        "--env-file", str(ENV_FILE), "-f", str(COMPOSE_FILE), *map(str, args),
    ]
    return run(command, timeout=timeout)


def container_state(service=SERVICE):
    result = run(["docker", "container", "inspect", "--format", "{{json .State}}", service], timeout=8)
    if result.returncode or not result.stdout.strip():
        return False, "missing"
    try:
        state = json.loads(result.stdout.strip())
    except (TypeError, ValueError):
        return False, "unknown"
    health = (state.get("Health") or {}).get("Status") or "none"
    return bool(state.get("Running")), health


def wait_for_state(expected_running=True, timeout=55, service=SERVICE):
    deadline = time.monotonic() + timeout
    running_since = None
    last_health = "unknown"
    while time.monotonic() < deadline:
        running, health = container_state(service)
        last_health = health
        if expected_running:
            if running and health == "healthy":
                return True, health
            if running and health in ("none", "unknown"):
                running_since = running_since or time.monotonic()
                if time.monotonic() - running_since >= 2:
                    return True, health
            else:
                running_since = None
        elif not running:
            return True, health
        time.sleep(0.7)
    return False, last_health


def port_available(port, *, allow_shared_443=False, current_port=None, current_running=False):
    try:
        port = int(port)
    except (TypeError, ValueError):
        return False
    if not 1 <= port <= 65535:
        return False
    if current_running and str(port) == str(current_port):
        return True
    if port == 443 and allow_shared_443:
        return True
    import socket
    sockets = []
    try:
        for family, address in (
            (socket.AF_INET, ("0.0.0.0", port)),
            (socket.AF_INET6, ("::", port)),
        ):
            sock = socket.socket(family, socket.SOCK_STREAM)
            sockets.append(sock)
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            sock.bind(address)
        return True
    except OSError:
        return False
    finally:
        for sock in sockets:
            sock.close()


def backup_state(label="telemt-update", keep=20):
    """Create a private, timestamped backup of the config and SQLite database."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = BACKUP_DIR / f"{label}-{stamp}"
    destination.mkdir(parents=True, mode=0o700, exist_ok=False)
    os.chmod(destination, 0o700)
    for source in (ENV_FILE, BASE_DIR / "telemt" / "config.toml"):
        if source.exists() and source.is_file() and not source.is_symlink():
            target = destination / source.name
            shutil.copy2(source, target)
            os.chmod(target, 0o600)
    if DB_FILE.exists() and DB_FILE.is_file() and not DB_FILE.is_symlink():
        source = sqlite3.connect(f"file:{DB_FILE}?mode=ro", uri=True, timeout=10)
        try:
            target = sqlite3.connect(destination / DB_FILE.name, timeout=10)
            try:
                source.backup(target)
            finally:
                target.close()
        finally:
            source.close()
        os.chmod(destination / DB_FILE.name, 0o600)
    entries = sorted(
        (item for item in BACKUP_DIR.iterdir() if item.is_dir() and item.name.startswith(f"{label}-")),
        key=lambda item: item.name,
        reverse=True,
    )
    for old in entries[max(1, keep):]:
        shutil.rmtree(old)
    return destination


def render_connect_page():
    script = BASE_DIR / "web" / "page.sh"
    if not script.is_file() or script.is_symlink():
        return CommandResult(1, "", "Не найден генератор страницы подключения")
    return run(["bash", str(script)], timeout=45)


def update_telemt():
    """Pull and apply the Telemt image; restore the previous local image on failure."""
    old = run([
        "docker", "container", "inspect", "--format", "{{.Image}}|{{.Config.Image}}", SERVICE
    ], timeout=8)
    if old.returncode or "|" not in old.stdout:
        return CommandResult(1, "", "Контейнер Telemt ещё не установлен")
    old_image_id, old_reference = old.stdout.strip().split("|", 1)
    if not old_image_id.startswith("sha256:") or not old_reference:
        return CommandResult(1, "", "Не удалось безопасно определить текущий образ Telemt")

    pull = compose("pull", SERVICE, timeout=600)
    if pull.returncode:
        return pull
    applied = compose("up", "-d", "--no-deps", "--force-recreate", SERVICE, timeout=180)
    if applied.returncode:
        _restore_image(old_image_id, old_reference)
        return applied
    ready, health = wait_for_state(True, timeout=75)
    if ready:
        return CommandResult(0, applied.stdout, applied.stderr)

    restored = _restore_image(old_image_id, old_reference)
    detail = f"Новый образ не прошёл проверку запуска (состояние: {health})"
    if restored.returncode:
        detail += "; автоматический откат тоже завершился ошибкой: " + (restored.stderr or restored.stdout)[-800:]
    return CommandResult(1, "", detail)


def _restore_image(image_id, reference):
    tagged = run(["docker", "tag", image_id, reference], timeout=20)
    if tagged.returncode:
        return tagged
    return compose("up", "-d", "--no-deps", "--force-recreate", SERVICE, timeout=180)
