"""Fixed local operations. Only the controller has access to Docker."""
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import secrets
import socketserver
import threading
import time

from client import SOCKET, FLUSH_KEY
import config

ROOT = Path("/opt/mtproto")
SOCK_DIR = Path(SOCKET).parent
SERVICES = {"telemt", "filter", "mtproto-mask"}
COMMANDS = {
    "running": ["docker", "ps", "--format", "{{.Names}}"],
    "started": ["docker", "container", "inspect", "--format", "{{.State.StartedAt}}", "telemt"],
    "filter-health": ["docker", "container", "inspect", "--format", "{{.State.Health.Status}}", "filter"],
    "reload": ["docker", "kill", "--signal", "HUP", "telemt"],
}
CONFIG_LOCK = threading.RLock()
ALERT_KEYS = {"TELEGRAM_ALERT_TOKEN", "TELEGRAM_ALERT_CHAT_ID"}


def result(r):
    return dict(returncode=r.returncode, stdout=r.stdout if not r.returncode else "",
                stderr="Операция завершилась ошибкой" if r.returncode else "")


def snapshot_env():
    env = {k:v for k,v in config.load_env().items() if k not in ALERT_KEYS}
    target = SOCK_DIR / "settings.json"
    config.atomic_write_file(target, json.dumps(env,ensure_ascii=False), 0o640, owner=(0, 10001))


def update_env(values):
    env = config.load_env()
    mutable = {"TELEMT_SECRET","PANEL_COOKIE_NAME","PANEL_COOKIE_VALUE","FAKE_DOMAIN",
               "PANEL_DOMAIN","CONNECT_DOMAIN","CONNECT_PUBLIC_URL","SERVER_IP"}
    for key, value in values.items():
        if env.get(key) == value:
            continue
        if key not in mutable and not key.startswith("PROXY_"):
            raise ValueError
        if not isinstance(value, str) or any(c in value for c in ("\r","\n","\0")):
            raise ValueError
        env[key] = value
    for key in ("SERVER_IP","PANEL_DOMAIN","FAKE_DOMAIN","CONNECT_DOMAIN"):
        if env.get(key) and not re.fullmatch(r"[a-zA-Z0-9.-]{1,253}",env[key]):
            raise ValueError
    if not 1 <= int(env["PROXY_PORT"]) <= 65535 or not config.valid_raw_secret(env["TELEMT_SECRET"]):
        raise ValueError
    config.validate_caddy_settings(env)
    config.write_env(env)
    snapshot_env()
    return {}


def dispatch(action, params):
    if type(params) is not dict:
        raise ValueError
    import control
    if not params and action in COMMANDS:
        return result(config.run_cmd(COMMANDS[action],timeout=15))
    if action == "disconnect" and params.keys()=={"ip"}:
        addr = str(ipaddress.ip_address(params["ip"]))
        port = int(config.load_env()["PROXY_PORT"])
        return result(config.run_cmd(["ss","-K","dst",addr,"sport","=",f":{port}"],timeout=12))
    if action == "state" and params.keys()=={"service"} and params["service"] in {"telemt","filter","caddy","mtproto-proxy"}:
        return control.container_state(params["service"])
    if action == "compose" and params.keys()=={"args"}:
        args=params["args"]
        if args in (["stop","--timeout","15","filter"],["stop","--timeout","20","telemt"]):
            return result(control.compose(*args))
        for service in SERVICES:
            flag="--remove-orphans" if service=="telemt" else "--no-deps"
            for extra in ([],["--force-recreate"]):
                if args == ["up","-d",flag,*extra,service]:
                    return result(control.compose("up","-d","--no-deps",*extra,service,timeout=120))
    if action == "write-env" and params.keys()=={"values"}:
        with CONFIG_LOCK:
            return update_env(params["values"])
    if action == "render" and not params:
        return result(control.render_connect_page())
    if action == "config" and params.keys()=={"paused","change"} and type(params["paused"]) is bool:
        import telemt
        change=params["change"]
        with CONFIG_LOCK:
            if change is not None:
                import limits
                expected=limits.prepare_change(change["key_id"], json.loads(change["next_json"]).get("values",{}))
                if expected != change:
                    raise ValueError
            path=config.DATA_DIR/"config.toml"
            previous=path.read_text() if path.is_file() else None
            if previous is not None:
                config.atomic_write_file(SOCK_DIR/"previous.toml",previous)
            telemt._write_config(config.load_env(),params["paused"],change)
        return {}
    if action == "rollback-config" and not params:
        with CONFIG_LOCK:
            path=config.DATA_DIR/"config.toml"
            config.atomic_write_file(path,(SOCK_DIR/"previous.toml").read_text(),0o640,owner=(65532,10001))
        return {}
    if action=="versions" and params.keys()=={"refresh"} and type(params["refresh"]) is bool:
        import updates
        return updates.component_versions(params["refresh"])
    if action=="update" and not params:
        import limits
        if limits.has_active_limits():
            raise ValueError
        import backup
        from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
        class LocalOnly(HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        port = int(config.load_env().get("PANEL_PORT") or 9088)
        request = Request(f"http://127.0.0.1:{port}/api/internal/traffic/flush",
                          headers={"X-MTProto-Panel-Token":Path(FLUSH_KEY).read_text()}, data=b"")
        with CONFIG_LOCK, backup.lock():
            with build_opener(ProxyHandler({}), LocalOnly()).open(request, timeout=30) as reply:
                if json.load(reply).get("ok") is not True:
                    raise ValueError
            response = control.update_telemt()
            import updates
            with updates._version_lock:
                updates._cache.clear()
            safe = result(response)
            if response.stderr in ("Новый образ не запущен. Ошибка отката Telemt.",
                                   "Новый образ не запущен. Откат Telemt проверен."):
                safe["stderr"] = response.stderr
            return safe
    if action=="notify-status" and not params:
        import notifications
        return notifications.status()
    if action=="notify-test" and not params:
        import notifications
        return notifications.test_delivery()
    if action=="backups" and not params:
        import backup
        return backup.list_backups()
    if action in ("backup","backup-change","backup-update") and not params:
        import backup
        return backup.create_backup({"backup":"manual","backup-change":"change","backup-update":"update"}[action])
    if action in ("verify","plan") and params.keys()=={"id"}:
        import backup
        return (backup.verify_backup if action=="verify" else backup.plan_restore)(params["id"])
    raise ValueError("Недопустимая операция")


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(15)
        try:
            raw = self.rfile.readline(4<<20)
            if not raw:
                return
            action,values=json.loads(raw)
            response=dict(ok=True,result=dispatch(action,values))
        except Exception as exc:
            logging.warning("Control request failed (%s)",type(exc).__name__)
            response=dict(ok=False)
        self.wfile.write(json.dumps(response,ensure_ascii=False).encode()+b"\n")


def prepare():
    folder=config.DATA_DIR
    os.chown(folder,0,65532)
    os.chmod(folder,0o1770)
    for name in ("mtproto.db","mtproto.db-wal","mtproto.db-shm",".config.lock","config.toml"):
        path=folder/name
        config.assert_managed_file(path)
        if path.exists():
            toml=name=="config.toml"
            os.chown(path,65532 if toml else 10001,10001,follow_symlinks=False)
            os.chmod(path,0o640 if toml else 0o600)
    SOCK_DIR.mkdir(exist_ok=True,mode=0o755)
    snapshot_env()
    config.atomic_write_file(FLUSH_KEY, secrets.token_urlsafe(32), 0o640, owner=(0, 10001))
    Path(SOCKET).unlink(missing_ok=True)


def periodic(callback):
    while True:
        time.sleep(60)
        try:
            callback()
        except Exception as exc:
            logging.warning("%s failed (%s)",callback.__name__,type(exc).__name__)


if __name__=="__main__":
    import backup
    import notifications
    prepare()
    with socketserver.ThreadingUnixStreamServer(SOCKET,Handler) as server:
        os.chown(SOCKET,0,10001)
        os.chmod(SOCKET,0o660)
        for job in (backup.daily_backup, notifications.tick):
            threading.Thread(target=periodic,args=(job,),daemon=True).start()
        server.serve_forever()
