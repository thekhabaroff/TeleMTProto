"""Project-owned control helpers for the MTProto Docker service.

This module deliberately invokes only Docker Compose and never sources a manager shell.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
import client as ipc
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
    for root in (BASE_DIR, Path(__file__).resolve().parents[1]):
        path = root / "compose.yaml"
        if path.is_file():
            stanza = path.read_text().split("\n  panel:\n", 1)[1].split("\n  mtproto-mask:", 1)[0]
            return "  panel:\n" + stanza.replace("${PANEL_PORT:-9088}", str(int(panel_port)))
    raise FileNotFoundError("compose.yaml")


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
    if ipc.RESTRICTED:
        return CommandResult(**ipc.request("compose", {"args": list(args)}))
    if not COMPOSE_FILE.is_file() or COMPOSE_FILE.is_symlink():
        return CommandResult(1, "", "Не найден безопасный файл compose")
    command = [
        "docker", "compose", "--project-name", "mtproto",
        "--env-file", str(ENV_FILE), "-f", str(COMPOSE_FILE), *map(str, args),
    ]
    return run(command, timeout=timeout)


def container_state(service=SERVICE):
    if ipc.RESTRICTED:
        try:
            return tuple(ipc.request("state", {"service": service}))
        except ipc.Unavailable:
            return False, "unknown"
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
    if ipc.RESTRICTED:
        return ipc.request("backup-change" if label=="config-change" else "backup-update", {})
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
    if ipc.RESTRICTED:
        return CommandResult(**ipc.request("render", {}))
    script = BASE_DIR / "web" / "page.sh"
    if not script.is_file() or script.is_symlink():
        return CommandResult(1, "", "Не найден генератор страницы подключения")
    return run(["bash", str(script)], timeout=45)


def verify_runtime():
    """Check readiness, persisted policies and local HTTPS through the public host."""
    import http.client
    import socket
    import ssl
    import tomllib
    import diagnostics
    import telemt
    from config import load_env

    try:
        if diagnostics.readiness(*diagnostics.probe("health/ready"))[0] != "ready":
            return False
        path = BASE_DIR / "telemt/config.toml"
        access = tomllib.loads(path.read_text())["access"]
        paused = telemt.pause_state()["paused"]
        expected = {u["username"]:bool(u["enabled"]) and not paused
                    for u in telemt.read_users(include_disabled=True)}
        if set(expected) != set(access["users"]) or any(
                enabled != access.get("user_enabled", {}).get(name, True)
                for name, enabled in expected.items()) or not telemt.confirm_access(path):
            return False
        env = load_env()
        domain = env.get("PANEL_DOMAIN") or env["SERVER_IP"]
        port = int(env["PROXY_PORT"])
        cookie = env["PANEL_COOKIE_NAME"] + "=" + env["PANEL_COOKIE_VALUE"]
        connection = http.client.HTTPSConnection(domain,port,timeout=6)
        try:
            with socket.create_connection(("127.0.0.1",port),timeout=6) as raw:
                connection.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=domain)
                connection.request("GET","/api/bootstrap",headers={"Cookie":cookie})
                response = connection.getresponse()
                return response.status == 200 and bool(json.loads(response.read(65536)).get("csrf"))
        finally:
            connection.close()
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error):
        return False


def update_telemt():
    if ipc.RESTRICTED:
        return CommandResult(**ipc.request("update", {}))
    """Pull and apply the Telemt image; restore the previous local image on failure."""
    old = run([
        "docker", "container", "inspect", "--format", "{{.Image}}|{{.Config.Image}}", SERVICE
    ], timeout=8)
    if old.returncode or "|" not in old.stdout:
        return CommandResult(1, "", "Контейнер Telemt ещё не установлен")
    old_image_id, old_reference = old.stdout.strip().split("|", 1)
    if not old_image_id.startswith("sha256:") or not old_reference:
        return CommandResult(1, "", "Не удалось безопасно определить текущий образ Telemt")

    rollback_tag = f"telemt:rollback-{time.time_ns()}"
    protect = run(["docker", "tag", old_image_id, rollback_tag], timeout=20)
    if protect.returncode:
        return CommandResult(1, "", "Не удалось сохранить прежний образ")
    pull = compose("pull", SERVICE, timeout=600)
    if pull.returncode:
        run(["docker", "image", "rm", rollback_tag], timeout=20)
        return pull
    applied = compose("up", "-d", "--no-deps", "--force-recreate", SERVICE, timeout=180)
    if not applied.returncode and wait_for_state(True, timeout=75)[0] and verify_runtime():
        run(["docker", "image", "rm", rollback_tag], timeout=20)
        return applied

    restored = _restore_image(old_image_id, old_reference)
    if restored.returncode or not wait_for_state(True, timeout=75)[0] or not verify_runtime():
        return CommandResult(1, "", "Новый образ не запущен. Ошибка отката Telemt.")
    run(["docker", "image", "rm", rollback_tag], timeout=20)
    return CommandResult(1, "", "Новый образ не запущен. Откат Telemt проверен.")


def _restore_image(image_id, reference):
    tagged = run(["docker", "tag", image_id, reference], timeout=20)
    if tagged.returncode:
        return tagged
    return compose("up", "-d", "--no-deps", "--force-recreate", SERVICE, timeout=180)
