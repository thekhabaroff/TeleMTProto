"""Persistent local service alerts, with optional Telegram delivery."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from contextlib import closing
import threading
import time
import urllib.request

STATE_FILE = Path("/opt/mtproto/data/alerts.db")
LOCK = threading.Lock()


def _channel():
    token = os.environ.get("TELEGRAM_ALERT_TOKEN", "")
    chat = os.environ.get("TELEGRAM_ALERT_CHAT_ID", "")
    if re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) and re.fullmatch(r"-?[0-9]+", chat):
        return token, chat


def _send(message):
    token, chat = _channel()
    body = json.dumps({"chat_id":chat, "text":message["text"]}).encode()
    req = urllib.request.Request("https://api.telegram.org/bot" + token + "/sendMessage",
                                 data=body,headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=8) as response:
        if not json.load(response).get("ok"):
            raise OSError("delivery")


def _state_db():
    # Keep pending deliveries private to the controller, outside the panel's writable mount.
    if STATE_FILE.is_symlink():
        raise ValueError("Недопустимый файл оповещений")
    conn = sqlite3.connect(STATE_FILE, timeout=5)
    os.chmod(STATE_FILE, 0o600)
    conn.execute("PRAGMA trusted_schema = OFF")
    conn.execute("CREATE TABLE IF NOT EXISTS notification_state (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
    return conn


def _read():
    with closing(_state_db()) as conn:
        row = conn.execute("SELECT payload FROM notification_state WHERE id=1").fetchone()
    if row:
        return json.loads(row[0])
    return dict(alerts={}, pending={}, queue=[], error="", retry=0, failures=0)


def _save(state):
    with closing(_state_db()) as conn, conn:
        conn.execute("INSERT OR REPLACE INTO notification_state VALUES(1,?)", (json.dumps(state),))


def evaluate_alerts(snapshot: dict, now: int) -> list[dict]:
    paused = snapshot.get("paused")
    ready = snapshot.get("ready")
    expiry, last = snapshot.get("certificateExpiresAt"), snapshot.get("lastBackup")
    items=[]
    def add(key,active,text,delay=0):
        items.append(dict(key=key,active=active,text=text,delay=delay))
    if paused or ready in ("ready","not_ready"):
        add("proxy", not paused and ready=="not_ready","Telemt не готов",120)
    if ready:
        add("data", ready in ("unknown","unsupported"), "Нет данных о готовности Telemt",300)
    if expiry:
        add("cert",expiry-now<=14*86400,"Срок сертификата истекает менее чем через 14 дней")
    if snapshot.get("scheduled") and last is not None:
        add("backup",now-last>36*3600,"Нет свежей проверенной копии")
    for item in snapshot.get("quotas",[]):
        digest=hashlib.sha256(str(item["id"]).encode()).hexdigest()[:12]
        threshold=100 if item["percent"]>=100 else 80 if item["percent"]>=80 else 0
        period = hashlib.sha256(str(item.get("period","")).encode()).hexdigest()[:12]
        add("quota-"+digest+"-"+period,threshold>0,f"Квота ключа {digest[:6]} достигла {threshold}%")
    return items


def _deliver(state,now):
    if not _channel():
        state.update(queue=[],error="",failures=0,retry=0)
        _save(state)
        return
    _save(state)
    while state["queue"] and now>=state["retry"]:
        try:
            _send(state["queue"][0])
        except Exception:
            state["failures"]+=1
            state.update(retry=now+min(3600,30*2**min(7,state["failures"])),error="Ошибка доставки в Telegram")
            _save(state)
            return
        state["queue"].pop(0)
        state.update(failures=0,error="",retry=0)
        _save(state)


def _sample(now):
    import backup
    import diagnostics
    import telemt
    from database import read_users
    status=diagnostics.readiness(*diagnostics.probe("health/ready"))[0]
    sample=dict(ready=status,paused=telemt.pause_state()["paused"],
                certificateExpiresAt=diagnostics.certificate_expiry(),scheduled=True)
    daily=[x for x in backup.list_backups()["items"] if x.get("kind")=="daily"
           and x.get("valid") and not x.get("missing")]
    if daily:
        sample["lastBackup"]=int(datetime.fromisoformat(daily[0]["created"]).timestamp())
    data=diagnostics.data_for("stats/users/quota")
    if isinstance(data.get("users"),list):
        keys={u["username"]:u["key_id"] for u in read_users(include_disabled=True)}
        sample["quotas"]=[dict(id=keys[u["username"]],period=u.get("last_reset_epoch_secs"),percent=100*u["used_bytes"]/u["data_quota_bytes"])
                          for u in data["users"] if u.get("username") in keys
                          and u.get("data_quota_bytes") and isinstance(u.get("used_bytes"),int)]
    return sample


def tick(snapshot=None,now=None):
    now=int(time.time()) if now is None else now
    if snapshot is None:
        snapshot=_sample(now)
    with LOCK:
        state=_read()
        state.setdefault("since",now)
        if snapshot.get("scheduled"):
            snapshot.setdefault("lastBackup",state["since"])
        alerts,pending=state["alerts"],state["pending"]
        items=evaluate_alerts(snapshot,now)
        if "quotas" in snapshot:
            known={item["key"] for item in items}
            # A new billing period supersedes the old one without a false recovery.
            current_keys={key.rsplit("-",1)[0] for key in known if key.startswith("quota-")}
            for key in set(alerts)-known:
                if key.startswith("quota-"):
                    if key.rsplit("-",1)[0] in current_keys:
                        alerts.pop(key,None)
                        pending.pop(key,None)
                    else:
                        items.append(dict(key=key,active=False))
        for item in items:
            key=item["key"]
            if item["active"]:
                if now-pending.setdefault(key,now)<item["delay"] or alerts.get(key)==item["text"]:
                    continue
                alerts[key]=item["text"]
                msg=dict(event="opened",text="TeleMTProto · "+item["text"])
            else:
                pending.pop(key,None)
                if key not in alerts:
                    continue
                msg=dict(event="resolved",text="TeleMTProto · Устранено — "+alerts.pop(key))
            if _channel():
                state["queue"].append(msg)
        _deliver(state,now)


def status():
    state=_read()
    return dict(enabled=bool(_channel()),alerts=list(state["alerts"].values()),error=state["error"])


def test_delivery():
    with LOCK:
        state=_read()
        now=int(time.time())
        if _channel() and now-state.get("tested",-60)>=60:
            state["tested"]=now
            state["queue"].append(dict(text="TeleMTProto · Проверка уведомлений",event="test"))
            _deliver(state,now)
        return status()
