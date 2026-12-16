"""Local panel side of the limited control socket."""
import json
import os
import socket
from types import SimpleNamespace

SOCKET = "/run/mtproto/control.sock"
FLUSH_KEY = "/run/mtproto/flush.key"
RESTRICTED = os.getenv("MTPROTO_PANEL_CONTAINER") == "1"


class Unavailable(RuntimeError):
    pass


def request(action, params):
    try:
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(1000 if action == "update" else 155)
            conn.connect(SOCKET)
            conn.sendall(json.dumps([action, params], ensure_ascii=False).encode() + b"\n")
            with conn.makefile("rb") as stream:
                reply = json.loads(stream.readline(8 << 20))
        if not reply["ok"]:
            raise Unavailable("Контроллер не смог выполнить операцию")
        return reply["result"]
    except (OSError, ValueError, KeyError) as error:
        raise Unavailable("Контроллер недоступен") from error


def command(cmd):
    actions = {
        ("docker", "ps", "--format", "{{.Names}}"): "running",
        ("docker", "container", "inspect", "--format", "{{.State.StartedAt}}", "telemt"): "started",
        ("docker", "container", "inspect", "--format", "{{.State.Health.Status}}", "filter"): "filter-health",
        ("docker", "kill", "--signal", "HUP", "telemt"): "reload",
    }
    if cmd[:3] == ["ss", "-K", "dst"] and len(cmd) == 7:
        result = request("disconnect", {"ip": cmd[3]})
    elif tuple(cmd) in actions:
        result = request(actions[tuple(cmd)], {})
    else:
        return SimpleNamespace(returncode=1, stdout="", stderr="Недоступно через панель")
    return SimpleNamespace(**result)
