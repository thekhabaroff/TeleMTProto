"""Telemt configuration, access rules, process, and runtime metrics."""
import datetime as dt
import hashlib
import fcntl
import limits
import client as ipc
from contextlib import contextmanager
import ipaddress
import os
import json
import logging
import re
import secrets
import threading
import time
import tomllib
import mtproto_control
from series import record_sample
import urllib.error
import urllib.parse
import urllib.request
from config import (
    BASE_DIR,
    assert_existing_compose,
    atomic_write_file,
    load_env,
    validate_caddy_settings,
    run_cmd,
    safe_int,
    valid_raw_secret,
    validate_username,
)
from database import (
    bot_cleanup_settings,
    checkpoint_db,
    db,
    read_users,
    stat_get,
    stat_set,
)

TELEMT_STATUS_LOCK = threading.Lock()
TELEMT_STATUS_PERSIST_INTERVAL = 60
TELEMT_SOURCE_STATUS = {
    "users": {"available": None, "checked_at": 0, "last_success_at": 0, "persisted_at": 0, "error": ""},
    "metrics": {"available": None, "checked_at": 0, "last_success_at": 0, "persisted_at": 0, "error": ""},
}


def _record_telemt_source_status(source, available, error=""):
    if source not in TELEMT_SOURCE_STATUS:
        return
    now = int(time.time())
    persist_success = False
    with TELEMT_STATUS_LOCK:
        status = TELEMT_SOURCE_STATUS[source]
        status["available"] = bool(available)
        status["checked_at"] = now
        status["error"] = "" if available else error
        if available:
            status["last_success_at"] = now
            if now - status["persisted_at"] >= TELEMT_STATUS_PERSIST_INTERVAL:
                status["persisted_at"] = now
                persist_success = True
    if persist_success:
        try:
            stat_set(f"telemt_status_{source}_last_success", now)
        except Exception:
            logging.getLogger(__name__).exception("Could not persist Telemt source status")


def telemt_data_status_snapshot():
    now = int(time.time())
    with TELEMT_STATUS_LOCK:
        sources = {name: dict(value) for name, value in TELEMT_SOURCE_STATUS.items()}
    for name, source in sources.items():
        last_success = safe_int(source["last_success_at"], 0)
        if not last_success:
            try:
                last_success = safe_int(stat_get(f"telemt_status_{name}_last_success", "0"), 0)
            except Exception:
                last_success = 0
        checked_at = safe_int(source["checked_at"], 0)
        available = source["available"]
        if available is True:
            state = "fresh"
        elif last_success:
            state = "stale"
        elif available is False:
            state = "unavailable"
        else:
            state = "checking"
        source.update({
            "state": state,
            "available": available,
            "checkedAt": checked_at or None,
            "lastSuccessAt": last_success or None,
            "ageSeconds": max(0, now - last_success) if last_success else None,
            "error": source["error"],
        })
        source.pop("checked_at", None)
        source.pop("last_success_at", None)
        source.pop("persisted_at", None)
    states = [source["state"] for source in sources.values()]
    if all(state == "fresh" for state in states):
        overall = "fresh"
    elif any(state == "fresh" for state in states):
        overall = "partial"
    elif any(state == "stale" for state in states):
        overall = "stale"
    elif all(state == "checking" for state in states):
        overall = "checking"
    else:
        overall = "unavailable"
    return {"overall": overall, "generatedAt": now, "sources": sources}


def build_fake_secret(raw, domain):
    raw = (raw or "").strip().lower()
    domain = (domain or "").strip().lower()
    if not valid_raw_secret(raw):
        raw = secrets.token_hex(16)
    if not domain:
        return raw
    return "ee" + raw + domain.encode("utf-8").hex()

def public_connect_url(env):
    public_url = (env.get("CONNECT_PUBLIC_URL") or "").strip()
    if public_url:
        return public_url
    domain = env.get("CONNECT_DOMAIN") or env.get("PANEL_DOMAIN") or env.get("SERVER_IP", "")
    if not domain or domain.replace(".", "").isdigit():
        return ""
    return f"https://{domain}/connect"

def direct_tg_url(domain, port, fake):
    return f"tg://proxy?server={domain}&port={port}&secret={fake}"

def direct_tme_url(domain, port, fake):
    return f"https://t.me/proxy?server={domain}&port={port}&secret={fake}"

def display_connect_url(domain, port, fake):
    return direct_tg_url(domain, port, fake)

def pause_state():
    with db() as conn:
        row = conn.execute("SELECT value FROM stats WHERE key='proxy_pause'").fetchone()
    return json.loads(row["value"]) if row else {"paused": False, "revision": "0"}


@contextmanager
def configuration_lock():
    # Synchronize panel requests and CLI running in different processes.
    folder = BASE_DIR / "telemt"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".config.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def write_telemt_config(env):
    with configuration_lock():
        _write_config(env, pause_state()["paused"])


def _write_config(env, paused, change=None):
    if ipc.RESTRICTED:
        return ipc.request("config", {"paused": paused, "change": change})
    users = read_users(include_disabled=True)
    if paused:
        users = [dict(user, enabled=False) for user in users]
    enabled_users = [user for user in users if user.get("enabled")]
    disabled_users = [user for user in users if not user.get("enabled")]
    domain = env.get("SERVER_IP") or ""
    port = int(env.get("PROXY_PORT") or "8443")
    shared = port == 443 and bool(env.get("MTPROTO_LISTEN_PORT"))
    bind_port = int(env["MTPROTO_LISTEN_PORT"]) if shared else port
    if shared and not 1024 < bind_port <= 65535:
        raise ValueError("Некорректный внутренний порт MTProto")
    bind4, bind6 = ("127.0.0.1", "::1") if shared else ("0.0.0.0", "::")
    fake_domain = env.get("FAKE_DOMAIN") or domain
    mask_host = env.get("MTPROTO_MASK_HOST") or "127.0.0.1"
    mask_port = int(env.get("MTPROTO_MASK_PORT") or "18443")
    if env.get("WEB_PROXY_MODE") == "caddy":
        if mask_host != "127.0.0.1":
            raise ValueError("Маскировочный Caddy должен слушать только 127.0.0.1")
        validate_caddy_settings(env)
    show_link = ", ".join(json.dumps(user["username"], ensure_ascii=False) for user in enabled_users)
    access_users = "\n".join(
        f'{json.dumps(user["username"], ensure_ascii=False)} = "{user["secret"]}"'
        for user in users
    )
    deny_map = proxy_access_deny_map(users)
    access_denied = "\n".join(
        f'{json.dumps(username, ensure_ascii=False)} = {json.dumps(entries, ensure_ascii=False)}'
        for username, entries in deny_map.items()
        if entries
    )
    telemt_dir = BASE_DIR / "telemt"
    telemt_dir.mkdir(parents=True, exist_ok=True)
    config_text = f"""show_link = [{show_link}]

[general]
use_middle_proxy = false
fast_mode = true
log_level = "normal"

[general.modes]
classic = false
secure = false
tls = true

[general.links]
show = "*"
public_host = "{domain}"
public_port = {port}

[server]
proxy_protocol = {str(shared).lower()}
metrics_listen = "127.0.0.1:9090"
metrics_whitelist = ["127.0.0.1/32", "::1/128"]

[[server.listeners]]
ip = "{bind4}"
port = {bind_port}

[[server.listeners]]
ip = "{bind6}"
port = {bind_port}

[server.api]
read_only = true
listen = "127.0.0.1:9091"
whitelist = ["127.0.0.1/32", "::1/128"]

[censorship]
tls_domain = "{fake_domain}"
mask = true
unknown_sni_action = "mask"
mask_host = "{mask_host}"
mask_port = {mask_port}
mask_proxy_protocol = 0

[access.users]
{access_users}
"""
    if disabled_users:
        user_enabled = "\n".join(
            f'{json.dumps(user["username"], ensure_ascii=False)} = false'
            for user in disabled_users
        )
        config_text += f"""
[access.user_enabled]
{user_enabled}
"""
    if access_denied:
        config_text += f"""
[access.user_source_deny]
{access_denied}
"""
    config_text += limits.config_sections(users, change)
    tomllib.loads(config_text)
    compose_path = BASE_DIR / "compose.yaml"
    assert_existing_compose(compose_path)
    config_path = telemt_dir / "config.toml"
    atomic_write_file(config_path, config_text, 0o640, owner=(65532, 10001) if os.geteuid() == 0 else None)


def docker_running():
    result = run_cmd(["docker", "ps", "--format", "{{.Names}}"], timeout=4)
    names = set(result.stdout.splitlines())
    return "telemt" in names or "mtproto-proxy" in names

def proxy_process_generation():
    result = run_cmd(["docker", "container", "inspect", "--format", "{{.State.StartedAt}}", "telemt"], timeout=4)
    return result.stdout.strip()

def proxy_stat_key(username):
    return hashlib.sha1(str(username or "").encode("utf-8", "ignore")).hexdigest()[:20]

def traffic_stamps():
    today = dt.date.today()
    iso_year, iso_week, _ = today.isocalendar()
    return today.isoformat(), f"{iso_year}-W{iso_week:02d}", today.strftime("%Y-%m")

def telemt_metric_user_octets(metrics):
    """Parse per-user process counters without treating missing series as zero."""
    counters = {}
    for line in metrics.splitlines():
        metric_match = re.match(
            r"telemt_user_octets_(from_client|to_client)(?:_total)?\{",
            line,
        )
        if not metric_match:
            continue
        direction = "rx" if metric_match.group(1) == "from_client" else "tx"
        match = re.search(r'user="((?:\\.|[^"\\])*)"', line)
        if not match:
            continue
        try:
            username = json.loads(f'"{match.group(1)}"')
            value = max(0, int(float(line.rsplit(None, 1)[-1])))
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        bucket = counters.setdefault(username, {})
        bucket[direction] = bucket.get(direction, 0) + value
    return counters

def accumulate_telemt_metric_totals(counters, process_generation=""):
    """Convert Telemt's process-local counters into restart-safe totals."""
    day_stamp, week_stamp, month_stamp = traffic_stamps()
    with db() as conn:
        for username, values in counters.items():
            traffic_key = proxy_stat_key(username)
            for direction in ("rx", "tx"):
                if direction not in values:
                    # Telemt can remove one idle Prometheus series before the
                    # other.  Missing means "no new sample", not a zero/reset.
                    continue
                current = max(0, safe_int(values.get(direction), 0))
                seen_key = f"proxy_traffic_{direction}_seen_{traffic_key}"
                total_key = f"proxy_traffic_{direction}_total_{traffic_key}"
                generation_key = f"proxy_traffic_{direction}_generation_{traffic_key}"
                rows = {
                    row["key"]: row["value"]
                    for row in conn.execute(
                        "SELECT key,value FROM stats WHERE key IN (?,?,?)",
                        (seen_key, total_key, generation_key),
                    ).fetchall()
                }
                previous_text = rows.get(seen_key)
                previous_generation = rows.get(generation_key, "")
                durable_total = max(0, safe_int(rows.get(total_key), 0))
                if previous_generation and not process_generation:
                    # docker container inspect can be briefly unavailable while the
                    # container is switching generations.  Do not commit an
                    # unlabelled sample and then import it again on recovery.
                    continue
                if previous_text is None:
                    # Both keys are created together.  If only the total
                    # survived, establish a new baseline without importing it
                    # for a second time.
                    delta = current if total_key not in rows else 0
                elif process_generation and previous_generation and process_generation != previous_generation:
                    # The container generation is authoritative even when the
                    # first new-process sample has already grown beyond the
                    # final value observed in the previous process.
                    delta = current
                else:
                    previous = max(0, safe_int(previous_text, current))
                    # A lower value means that Telemt was restarted or removed
                    # an idle in-memory series.  The current sample belongs to
                    # the new counter epoch.
                    delta = current if current < previous else current - previous
                durable_total += max(0, delta)
                conn.execute(
                    "INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)",
                    (seen_key, str(current)),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)",
                    (total_key, str(durable_total)),
                )
                if process_generation:
                    conn.execute(
                        "INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)",
                        (generation_key, process_generation),
                    )

        totals = {"rx": 0, "tx": 0}
        for direction in ("rx", "tx"):
            row = conn.execute(
                "SELECT COALESCE(SUM(CAST(value AS INTEGER)),0) value "
                "FROM stats WHERE key GLOB ?",
                (f"proxy_traffic_{direction}_total_*",),
            ).fetchone()
            totals[direction] = max(0, safe_int(row["value"] if row else 0, 0))

        total = totals["rx"] + totals["tx"]

        def period_value(name, stamp):
            stamp_key = f"traffic_metrics_{name}"
            base_key = f"traffic_metrics_{name}_base"
            stamp_row = conn.execute("SELECT value FROM stats WHERE key=?", (stamp_key,)).fetchone()
            if not stamp_row or stamp_row["value"] != stamp:
                base = total
                conn.execute(
                    "INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)",
                    (stamp_key, stamp),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)",
                    (base_key, str(base)),
                )
            else:
                base_row = conn.execute("SELECT value FROM stats WHERE key=?", (base_key,)).fetchone()
                base = max(0, safe_int(base_row["value"] if base_row else total, total))
            value = max(0, total - base)
            conn.execute(
                "INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)",
                (f"traffic_metrics_{name}_last", str(value)),
            )
            return value

        day = period_value("day", day_stamp)
        week = period_value("week", week_stamp)
        month = period_value("month", month_stamp)

        direction_day_stamp = conn.execute(
            "SELECT value FROM stats WHERE key='traffic_metrics_direction_day'"
        ).fetchone()
        if not direction_day_stamp or direction_day_stamp["value"] != day_stamp:
            conn.execute(
                "INSERT OR REPLACE INTO stats(key,value) VALUES('traffic_metrics_direction_day',?)",
                (day_stamp,),
            )
            for direction in ("rx", "tx"):
                conn.execute(
                    "INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)",
                    (f"traffic_metrics_day_{direction}_base", str(totals[direction])),
                )
        for direction in ("rx", "tx"):
            base_row = conn.execute(
                "SELECT value FROM stats WHERE key=?",
                (f"traffic_metrics_day_{direction}_base",),
            ).fetchone()
            base = max(0, safe_int(base_row["value"] if base_row else totals[direction], totals[direction]))
            day_value = max(0, totals[direction] - base)
            conn.execute(
                "INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)",
                (f"traffic_metrics_day_{direction}_last", str(day_value)),
            )
            totals[f"day_{direction}"] = day_value

        for key, value in (
            ("traffic_metrics_initialized", "1"),
            ("traffic_metrics_rx_total", totals["rx"]),
            ("traffic_metrics_tx_total", totals["tx"]),
            ("traffic_metrics_total_last", total),
        ):
            conn.execute("INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)", (key, str(value)))

    return {
        "rx": totals["rx"],
        "tx": totals["tx"],
        "total": total,
        "day": day,
        "week": week,
        "month": month,
    }

def stored_telemt_metric_totals():
    keys = (
        "traffic_metrics_rx_total",
        "traffic_metrics_tx_total",
        "traffic_metrics_total_last",
        "traffic_metrics_day_last",
        "traffic_metrics_week_last",
        "traffic_metrics_month_last",
    )
    with db() as conn:
        rows = conn.execute(
            f"SELECT key,value FROM stats WHERE key IN ({','.join('?' for _ in keys)})",
            keys,
        ).fetchall()
    values = {row["key"]: safe_int(row["value"], 0) for row in rows}
    return {
        "rx": values.get("traffic_metrics_rx_total", 0),
        "tx": values.get("traffic_metrics_tx_total", 0),
        "total": values.get("traffic_metrics_total_last", 0),
        "day": values.get("traffic_metrics_day_last", 0),
        "week": values.get("traffic_metrics_week_last", 0),
        "month": values.get("traffic_metrics_month_last", 0),
    }

def telemt_metrics_snapshot():
    try:
        with urllib.request.urlopen("http://127.0.0.1:9090/metrics", timeout=2) as response:
            metrics = response.read().decode("utf-8", "ignore")
    except Exception:
        _record_telemt_source_status("metrics", False, "request_failed")
        return None
    _record_telemt_source_status("metrics", True)
    return metrics

def collect_traffic(metrics=None, process_generation=""):
    if metrics is not None:
        return accumulate_telemt_metric_totals(
            telemt_metric_user_octets(metrics),
            process_generation,
        )
    # A recreate can happen between reading StartedAt and the metrics body.
    # Only commit a sample that belongs to one stable container generation.
    for _attempt in range(3):
        generation_before = proxy_process_generation()
        metrics = telemt_metrics_snapshot()
        if metrics is None:
            return stored_telemt_metric_totals()
        generation_after = proxy_process_generation()
        if generation_before == generation_after:
            return accumulate_telemt_metric_totals(
                telemt_metric_user_octets(metrics),
                generation_after,
            )
        time.sleep(0.05)
    return stored_telemt_metric_totals()

def clean_ip_list(values):
    result = []
    seen = set()
    for value in values or []:
        ip = str(value or "").strip()
        if not ip or ip in seen:
            continue
        try:
            parsed = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if parsed.is_loopback or parsed.is_link_local or parsed.is_multicast or parsed.is_reserved:
            continue
        seen.add(ip)
        result.append(ip)
    return result

def telemt_users_api():
    try:
        with urllib.request.urlopen("http://127.0.0.1:9091/v1/users", timeout=2) as response:
            payload = json.loads(response.read().decode("utf-8", "ignore"))
    except Exception:
        _record_telemt_source_status("users", False, "request_failed")
        return None
    if not isinstance(payload, dict) or not payload.get("ok"):
        _record_telemt_source_status("users", False, "invalid_response")
        return None
    users = payload.get("data")
    if not isinstance(users, list) or not all(
        isinstance(row, dict) and row.get("username") and isinstance(row.get("active_unique_ips_list"), list)
        for row in users
    ):
        _record_telemt_source_status("users", False, "invalid_response")
        return None
    _record_telemt_source_status("users", True)
    return users

def telemt_runtime_snapshot():
    active_by_user = {}
    recent_by_user = {}
    connection_counts = {}
    total_octets = {}
    users = telemt_users_api()
    if users is None:
        return None, None, None, None
    for item in users:
        if not isinstance(item, dict):
            continue
        username = str(item.get("username") or "").strip()
        if not username:
            continue
        active = clean_ip_list(item.get("active_unique_ips_list") or [])
        recent = clean_ip_list(item.get("recent_unique_ips_list") or [])
        active_by_user[username] = set(active)
        recent_by_user[username] = set(active) | set(recent)
        connection_counts[username] = safe_int(item.get("current_connections"), len(active))
        if isinstance(item.get("total_octets"), int) and item["total_octets"] >= 0:
            total_octets[username] = item["total_octets"]
    return active_by_user, recent_by_user, connection_counts, total_octets

def stable_telemt_runtime_snapshot():
    """Read users and metrics together inside one stable container epoch."""
    for _attempt in range(3):
        generation_before = proxy_process_generation()
        snapshot = telemt_runtime_snapshot()
        metrics = telemt_metrics_snapshot()
        generation_after = proxy_process_generation()
        if generation_before == generation_after:
            return (*snapshot, metrics, generation_after)
        time.sleep(0.05)
    for source in ("users", "metrics"):
        _record_telemt_source_status(source, False, "generation_changed")
    return None, None, None, None, None, proxy_process_generation()

def update_proxy_client_sessions(
    active_by_user,
    recent_by_user,
    user_octets=None,
    process_generation="",
):
    now = int(time.time())
    if active_by_user is None:
        stat_set("users_gap", "1")
        return None
    confirmed_bytes = 0
    day_stamp, week_stamp, month_stamp = traffic_stamps()
    active_pairs = {(proxy, ip) for proxy, ips in active_by_user.items() for ip in ips}
    cleanup_enabled, _ = bot_cleanup_settings()
    zero_started = now if cleanup_enabled else 0
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        after_gap = bool(conn.execute("DELETE FROM stats WHERE key='users_gap'").rowcount)
        if cleanup_enabled:
            conn.execute(
                """
                UPDATE proxy_clients
                SET zero_since=?
                WHERE COALESCE(traffic_bytes,0)=0 AND COALESCE(zero_since,0)=0
                """,
                (now,),
            )
            for proxy in active_by_user:
                if proxy not in (user_octets or {}):
                    conn.execute("UPDATE proxy_clients SET zero_since=0 WHERE proxy=? AND COALESCE(traffic_bytes,0)=0", (proxy,))
            ignored_pairs = {
                (row["proxy"], row["ip"])
                for row in conn.execute("SELECT proxy,ip FROM ignored_clients").fetchall()
            }
        else:
            conn.execute(
                "UPDATE proxy_clients SET zero_since=0 WHERE COALESCE(traffic_bytes,0)=0 AND COALESCE(zero_since,0)<>0"
            )
            ignored_pairs = set()
        for proxy, ips in recent_by_user.items():
            for ip in ips:
                if (proxy, ip) in ignored_pairs:
                    continue
                conn.execute(
                    """
                    INSERT INTO proxy_clients(proxy,ip,last_seen,zero_since)
                    VALUES(?,?,?,?)
                    ON CONFLICT(proxy,ip) DO NOTHING
                    """,
                    (proxy, ip, now, zero_started),
                )
        for proxy, ip in active_pairs:
            if (proxy, ip) in ignored_pairs:
                continue
            row = conn.execute(
                "SELECT total_seconds,last_seen,active_since FROM proxy_clients WHERE proxy=? AND ip=?",
                (proxy, ip),
            ).fetchone()
            if row:
                last_seen = safe_int(row["last_seen"], now)
                active_since = safe_int(row["active_since"], 0)
                total_seconds = safe_int(row["total_seconds"], 0)
                elapsed = 0
                if active_since:
                    elapsed = 0 if after_gap else min(max(0, now - last_seen), 30)
                    total_seconds += elapsed
                else:
                    active_since = now
                conn.execute(
                    """
                    UPDATE proxy_clients
                    SET last_seen=?, active_since=?, total_seconds=?
                    WHERE proxy=? AND ip=?
                    """,
                    (now, active_since, total_seconds, proxy, ip),
                )
                if elapsed > 0:
                    conn.execute(
                        """
                        INSERT INTO proxy_client_online_daily(proxy,ip,day,seconds)
                        VALUES(?,?,?,?)
                        ON CONFLICT(proxy,ip,day) DO UPDATE SET
                            seconds=COALESCE(proxy_client_online_daily.seconds,0)+excluded.seconds
                        """,
                        (proxy, ip, day_stamp, elapsed),
                    )
            else:
                conn.execute(
                    """
                    INSERT INTO proxy_clients(proxy,ip,first_seen,last_seen,active_since,zero_since)
                    VALUES(?,?,?,?,?,?)
                    """,
                    (proxy, ip, now, now, now, zero_started),
                )
        rows = conn.execute(
            "SELECT proxy,ip,last_seen,total_seconds FROM proxy_clients WHERE active_since>0"
        ).fetchall()
        for row in rows:
            key = (row["proxy"], row["ip"])
            if key in active_pairs:
                continue
            elapsed = 0 if after_gap else min(max(0, now - safe_int(row["last_seen"], now)), 30)
            total_seconds = safe_int(row["total_seconds"], 0) + elapsed
            conn.execute(
                "UPDATE proxy_clients SET active_since=0,last_seen=?,total_seconds=? WHERE proxy=? AND ip=?",
                (now, total_seconds, row["proxy"], row["ip"]),
            )
            if elapsed > 0:
                conn.execute(
                    """
                    INSERT INTO proxy_client_online_daily(proxy,ip,day,seconds)
                    VALUES(?,?,?,?)
                    ON CONFLICT(proxy,ip,day) DO UPDATE SET
                        seconds=COALESCE(proxy_client_online_daily.seconds,0)+excluded.seconds
                    """,
                    (row["proxy"], row["ip"], day_stamp, elapsed),
                )
        for proxy, current_total in (user_octets or {}).items():
            current_total = safe_int(current_total, 0)
            traffic_key = proxy_stat_key(proxy)
            stat_key = f"proxy_traffic_seen_{traffic_key}"
            pending_key = f"proxy_traffic_pending_{traffic_key}"
            generation_key = f"proxy_traffic_generation_{traffic_key}"
            stat_rows = {
                row["key"]: row["value"]
                for row in conn.execute(
                    "SELECT key,value FROM stats WHERE key IN (?,?)",
                    (stat_key, generation_key),
                ).fetchall()
            }
            previous_text = stat_rows.get(stat_key, "")
            previous_generation = stat_rows.get(generation_key, "")
            if previous_generation and not process_generation:
                continue
            if previous_text == "":
                conn.execute("INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)", (stat_key, str(current_total)))
                historical_row = conn.execute(
                    "SELECT COALESCE(SUM(traffic_bytes),0) value FROM proxy_clients WHERE proxy=?",
                    (proxy,),
                ).fetchone()
                # An existing database can predate the runtime baseline key;
                # do not import the same process counter into it twice.
                delta = 0 if safe_int(historical_row["value"] if historical_row else 0, 0) > 0 else current_total
            elif process_generation and previous_generation and process_generation != previous_generation:
                delta = current_total
                conn.execute("INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)", (stat_key, str(current_total)))
            else:
                previous_total = safe_int(previous_text, current_total)
                # Telemt keeps these counters only in process memory.  After a
                # recreate/restart they begin at zero, so the first non-zero
                # sample belongs to the new process and must not be discarded.
                delta = current_total if current_total < previous_total else current_total - previous_total
                conn.execute("INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)", (stat_key, str(current_total)))
            if process_generation:
                conn.execute(
                    "INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)",
                    (generation_key, process_generation),
                )
            if delta <= 0:
                continue
            confirmed_bytes += delta
            # The key counter is authoritative even when no IP can be attributed.
            conn.execute("""
                INSERT INTO proxy_key_traffic_daily(proxy, day, bytes) VALUES(?,?,?)
                ON CONFLICT(proxy,day) DO UPDATE SET bytes=bytes+excluded.bytes
            """, (proxy, day_stamp, delta))
            candidates = sorted(active_by_user.get(proxy) or [])
            visible_candidates = [ip for ip in candidates if (proxy, ip) not in ignored_pairs]
            ips = visible_candidates or candidates
            if not ips and not after_gap:
                # Traffic counters are sampled periodically; a short session may
                # end between samples. Use Telemt's recent-IP window as an
                # explicitly approximate fallback when no IP is active now.
                recent_candidates = sorted((recent_by_user or {}).get(proxy) or [])
                visible_recent = [ip for ip in recent_candidates if (proxy, ip) not in ignored_pairs]
                ips = visible_recent or recent_candidates
            if not ips or after_gap:
                conn.execute("""
                    INSERT INTO stats(key,value) VALUES(?,?)
                    ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+excluded.value
                """, (pending_key, delta))
                continue
            share, remainder = divmod(delta, len(ips))
            for index, ip in enumerate(ips):
                amount = share + (1 if index < remainder else 0)
                if amount <= 0:
                    continue
                conn.execute("DELETE FROM ignored_clients WHERE proxy=? AND ip=?", (proxy, ip))
                conn.execute(
                    """
                    INSERT INTO proxy_clients(
                        proxy,ip,last_seen,traffic_bytes,zero_since,
                        traffic_day_bytes,traffic_week_bytes,traffic_month_bytes,
                        traffic_day_stamp,traffic_week_stamp,traffic_month_stamp
                    )
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(proxy,ip) DO UPDATE SET
                        last_seen=excluded.last_seen,
                        traffic_bytes=COALESCE(proxy_clients.traffic_bytes,0)+excluded.traffic_bytes,
                        zero_since=0,
                        traffic_day_bytes=CASE
                            WHEN proxy_clients.traffic_day_stamp=excluded.traffic_day_stamp
                            THEN COALESCE(proxy_clients.traffic_day_bytes,0)+excluded.traffic_day_bytes
                            ELSE excluded.traffic_day_bytes
                        END,
                        traffic_week_bytes=CASE
                            WHEN proxy_clients.traffic_week_stamp=excluded.traffic_week_stamp
                            THEN COALESCE(proxy_clients.traffic_week_bytes,0)+excluded.traffic_week_bytes
                            ELSE excluded.traffic_week_bytes
                        END,
                        traffic_month_bytes=CASE
                            WHEN proxy_clients.traffic_month_stamp=excluded.traffic_month_stamp
                            THEN COALESCE(proxy_clients.traffic_month_bytes,0)+excluded.traffic_month_bytes
                            ELSE excluded.traffic_month_bytes
                        END,
                        traffic_day_stamp=excluded.traffic_day_stamp,
                        traffic_week_stamp=excluded.traffic_week_stamp,
                        traffic_month_stamp=excluded.traffic_month_stamp
                    """,
                    (proxy, ip, now, amount, 0, amount, amount, amount, day_stamp, week_stamp, month_stamp),
                )
                conn.execute(
                    """
                    INSERT INTO proxy_client_traffic_daily(proxy,ip,day,bytes)
                    VALUES(?,?,?,?)
                    ON CONFLICT(proxy,ip,day) DO UPDATE SET
                        bytes=COALESCE(proxy_client_traffic_daily.bytes,0)+excluded.bytes
                    """,
                    (proxy, ip, day_stamp, amount),
                )

        delta_bytes = confirmed_bytes if len(user_octets or {}) == len(active_by_user) else None
        record_sample(conn, delta_bytes, len({ip for proxy, ip in active_pairs - ignored_pairs}), now)
    return delta_bytes


def proxy_traffic_totals():
    """Durable key totals including bytes with no attributable client."""
    day, _, month = traffic_stamps()
    today = dt.date.fromisoformat(day)
    monday = (today - dt.timedelta(days=today.weekday())).isoformat()
    with db() as conn:
        rows = conn.execute("""
            SELECT proxy, SUM(bytes) AS total, SUM(CASE WHEN day=? THEN bytes ELSE 0 END) AS today,
                SUM(CASE WHEN day BETWEEN ? AND ? THEN bytes ELSE 0 END) AS week,
                SUM(CASE WHEN substr(day,1,7)=? THEN bytes ELSE 0 END) AS month
            FROM proxy_key_traffic_daily GROUP BY proxy
        """, (day, monday, day, month)).fetchall()
    return {row["proxy"]: {"total": row["total"], "day": row["today"],
            "week": row["week"], "month": row["month"]} for row in rows}


def blocked_entries():
    with db() as conn:
        rows = conn.execute("SELECT entry FROM blocked WHERE mode='block'").fetchall()
    return {row["entry"] for row in rows}

def allowed_entries(proxy=None):
    with db() as conn:
        if proxy:
            rows = conn.execute(
                "SELECT entry FROM proxy_allowed WHERE proxy=?",
                (proxy,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT entry FROM proxy_allowed").fetchall()
    return {row["entry"] for row in rows}

def proxy_allowed_map():
    with db() as conn:
        rows = conn.execute("SELECT proxy, entry FROM proxy_allowed").fetchall()
    result = {}
    for row in rows:
        result.setdefault(row["proxy"], set()).add(row["entry"])
    return result

def access_rules_snapshot():
    with db() as conn:
        blocked = [tuple(row) for row in conn.execute(
            "SELECT entry, mode, blocked_at, COALESCE(note,'') FROM blocked WHERE mode='block'"
        ).fetchall()]
        allowed = [tuple(row) for row in conn.execute(
            "SELECT proxy, entry, COALESCE(note,''), allowed_at FROM proxy_allowed"
        ).fetchall()]
    return blocked, allowed

def restore_access_rules_snapshot(snapshot):
    blocked, allowed = snapshot
    with db() as conn:
        conn.execute("DELETE FROM blocked WHERE mode='block'")
        conn.execute("DELETE FROM proxy_allowed")
        conn.executemany(
            "INSERT INTO blocked(entry,mode,blocked_at,note) VALUES(?,?,?,?)",
            blocked,
        )
        conn.executemany(
            "INSERT INTO proxy_allowed(proxy,entry,note,allowed_at) VALUES(?,?,?,?)",
            allowed,
        )

def entry_network(value):
    value = str(value or "").strip()
    try:
        if "/" in value:
            return ipaddress.ip_network(value, strict=False)
        address = ipaddress.ip_address(value)
        return ipaddress.ip_network(f"{address}/{address.max_prefixlen}", strict=False)
    except ValueError:
        return None

def collapsed_networks(entries):
    networks = [network for network in (entry_network(item) for item in entries or []) if network]
    result = []
    for version in (4, 6):
        family = [network for network in networks if network.version == version]
        if family:
            result.extend(ipaddress.collapse_addresses(family))
    return sorted(result, key=lambda network: (network.version, int(network.network_address), network.prefixlen))

def networks_except(allowed):
    allowed_networks = collapsed_networks(allowed)
    result = []
    for version, root in ((4, ipaddress.ip_network("0.0.0.0/0")), (6, ipaddress.ip_network("::/0"))):
        remaining = [root]
        for permitted in (network for network in allowed_networks if network.version == version):
            next_remaining = []
            for candidate in remaining:
                if not candidate.overlaps(permitted):
                    next_remaining.append(candidate)
                elif permitted == candidate or permitted.supernet_of(candidate):
                    continue
                elif candidate.supernet_of(permitted):
                    next_remaining.extend(candidate.address_exclude(permitted))
            remaining = next_remaining
            if not remaining:
                break
        result.extend(remaining)
    return collapsed_networks(result)

def proxy_access_deny_map(users=None):
    users = users if users is not None else read_users(include_disabled=False)
    global_blocked = blocked_entries()
    allowed_by_proxy = proxy_allowed_map()
    result = {}
    for user in users:
        username = user["username"]
        mode = user.get("access_mode") if user.get("access_mode") in ("block", "allow") else "block"
        denied = list(collapsed_networks(global_blocked))
        if mode == "allow":
            denied.extend(networks_except(allowed_by_proxy.get(username, set())))
        result[username] = [str(network) for network in collapsed_networks(denied)]
    return result

STATS_BUILD_LOCK = threading.Lock()

def proxy_access_mode(username):
    username = validate_username(username)
    if not username:
        return "block"
    with db() as conn:
        row = conn.execute("SELECT access_mode FROM mt_users WHERE username=?", (username,)).fetchone()
    mode = row["access_mode"] if row else "block"
    return mode if mode in ("block", "allow") else "block"

def confirm_access(path, change=None):
    from diagnostics import data_for, publication, probe
    access = tomllib.loads(path.read_text())["access"]
    expected = {key: access.get("user_enabled", {}).get(key, True) for key in access["users"]}
    for _ in range(8):
        time.sleep(0.35)
        status = publication(data_for("config/state?sections=access"))
        if status in ("invalid", "process_deferred"):
            return False
        if status != "published_match":
            continue
        code, result = probe("users")
        users = result.get("data")
        if code != 200 or result.get("ok") is not True or not isinstance(users, list):
            continue
        if len(users) == len(expected) and all(
            isinstance(u, dict) and u.get("in_runtime") is True and u.get("username") in expected
            and u.get("enabled") is expected[u["username"]] for u in users
        ) and {u["username"] for u in users} == set(expected) and (not change or limits.matches(change, users)):
            return True
    return False


def _signal_reload():
    return run_cmd(["docker", "kill", "--signal", "HUP", "telemt"], timeout=15).returncode == 0


def _publish_access(paused, next_state=None, change=None):
    path = BASE_DIR / "telemt/config.toml"
    previous = path.read_text() if path.is_file() else None
    running, _ = proxy_container_state()
    if not running and (next_state or change):
        return False, "Telemt остановлен. Применение не подтверждено"
    written = False
    try:
        _write_config(load_env(), paused, change)
        written = True
        if running and not (_signal_reload() and confirm_access(path, change)):
            raise RuntimeError("unconfirmed")
        if change:
            limits.commit_change(change)
        if next_state:
            stat_set("proxy_pause", json.dumps(next_state))
        return True, ""
    except Exception:
        if written and previous is not None:
            if ipc.RESTRICTED:
                ipc.request("rollback-config", {})
            else:
                atomic_write_file(path, previous, 0o640, owner=(65532, 10001) if os.geteuid() == 0 else None)
            if running:
                _signal_reload()
        return False, "Применение не подтверждено"


def set_proxy_pause(paused: bool, revision: str) -> dict:
    with configuration_lock():
        state = pause_state()
        if type(paused) is not bool or not isinstance(revision, str):
            return {"ok": False, "error": "Укажите состояние и версию", **state}
        if paused == state["paused"]:
            return {"ok": True, **state}
        if state["revision"] != revision:
            return {"ok": False, "error": "Состояние изменилось. Обновите страницу", **state}
        next_state = {"paused": paused, "revision": secrets.token_hex(12)}
        ok, error = _publish_access(paused, next_state)
        return {"ok": ok, "error": error, **(next_state if ok else state)}


def set_limits(key_id, values):
    with configuration_lock():
        try:
            change = limits.prepare_change(key_id, values)
        except ValueError as exc:
            return {"ok": False, "limit_saved": False, "error": str(exc)}
        ok, error = _publish_access(pause_state()["paused"], change=change)
        return {"ok": ok, "error": error, "limit_saved": ok}


def apply_access_rules():
    with configuration_lock():
        return _publish_access(pause_state()["paused"])


def proxy_container_state():
    running, health = mtproto_control.container_state("telemt")
    if health != "missing":
        return running, health
    return mtproto_control.container_state("mtproto-proxy")

def wait_for_proxy_state(expected_running, timeout=55):
    deadline = time.monotonic() + timeout
    running_since = None
    last_health = "unknown"
    while time.monotonic() < deadline:
        running, health = proxy_container_state()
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

def proxy_command_error(result, fallback):
    detail = (result.stderr or result.stdout or "").strip()
    if result.returncode != 0 and detail:
        return detail[-1200:]
    logs = run_cmd(["docker", "logs", "--tail", "12", "telemt"], timeout=5)
    detail = (logs.stderr or logs.stdout or "").strip()
    return detail[-1200:] if detail else fallback

def start_proxy(recreate=True, apply_rules=True):
    compose = BASE_DIR / "compose.yaml"
    if not compose.exists():
        return False, "Файл конфигурации telemt не найден"
    if recreate and docker_running():
        try:
            flush_traffic_snapshot()
        except Exception:
            # Restarting the service must remain possible even when its
            # metrics endpoint is temporarily unavailable.
            pass
    args = ["up", "-d", "--remove-orphans"]
    if recreate:
        args.append("--force-recreate")
    args.append("telemt")
    result = mtproto_control.compose(*args, timeout=90)
    if result.returncode != 0:
        return False, proxy_command_error(result, "Не удалось запустить telemt")
    ready, health = wait_for_proxy_state(True)
    if not ready:
        return False, proxy_command_error(result, f"telemt не запустился (состояние: {health})")
    filter_args = ["up", "-d", "--no-deps"]
    if recreate:
        filter_args.append("--force-recreate")
    filter_args.append("filter")
    filter_result = mtproto_control.compose(*filter_args, timeout=120)
    if filter_result.returncode != 0:
        detail = (filter_result.stderr or filter_result.stdout or "").strip()
        return False, detail[-1200:] if detail else "Не удалось запустить фильтр MTProto после готовности Telemt"
    filter_ready = False
    for _ in range(60):
        status = run_cmd(["docker", "container", "inspect", "--format", "{{.State.Health.Status}}", "filter"], timeout=5)
        if status.returncode == 0 and status.stdout.strip() == "healthy":
            filter_ready = True
            break
        time.sleep(1)
    if not filter_ready:
        logs = run_cmd(["docker", "logs", "--tail", "30", "filter"], timeout=5)
        detail = (logs.stderr or logs.stdout or "").strip()
        mtproto_control.compose("stop", "--timeout", "20", "telemt", timeout=45)
        return False, detail[-1200:] if detail else "фильтр MTProto не прошёл проверку здоровья; Telemt остановлен"
    if load_env().get("WEB_PROXY_MODE") in {"caddy", "nginx"}:
        mask_args = ["up", "-d", "--no-deps"]
        if recreate:
            mask_args.append("--force-recreate")
        mask_args.append("mtproto-mask")
        mask_result = mtproto_control.compose(*mask_args, timeout=90)
        if mask_result.returncode != 0:
            detail = (mask_result.stderr or mask_result.stdout or "").strip()
            return False, detail[-1200:] if detail else "Не удалось запустить Caddy после готовности Telemt"
    if apply_rules:
        rules_ok, rules_error = apply_access_rules()
        if not rules_ok:
            return False, rules_error or "Не удалось применить правила доступа"
    return True, ""

def stop_proxy():
    compose = BASE_DIR / "compose.yaml"
    if not compose.exists():
        return True, ""
    if docker_running():
        try:
            flush_traffic_snapshot()
        except Exception:
            pass
    # Удалить NFQUEUE/nft правила перед остановкой backend. Caddy и панель остаются работать.
    filter_result = mtproto_control.compose("stop", "--timeout", "15", "filter", timeout=30)
    if filter_result.returncode != 0:
        detail = (filter_result.stderr or filter_result.stdout or "").strip()
        return False, detail[-1200:] if detail else "Не удалось остановить фильтр MTProto"
    result = mtproto_control.compose("stop", "--timeout", "20", "telemt", timeout=45)
    if result.returncode != 0:
        return False, proxy_command_error(result, "Не удалось остановить telemt")
    stopped, health = wait_for_proxy_state(False, timeout=30)
    if not stopped:
        return False, f"telemt не остановился (состояние: {health})"
    rules_ok, rules_error = apply_access_rules()
    if not rules_ok:
        return False, rules_error or "Не удалось применить правила доступа"
    return True, ""

def restart_proxy():
    return start_proxy(recreate=True)

def validate_entry(value):
    value = (value or "").strip()
    try:
        if "/" in value:
            ipaddress.ip_network(value, strict=False)
        else:
            ipaddress.ip_address(value)
        return value
    except ValueError:
        return ""

def entry_matches_ip(ip, entries):
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for entry in entries:
        try:
            if "/" in entry:
                if addr in ipaddress.ip_network(entry, strict=False):
                    return True
            elif addr == ipaddress.ip_address(entry):
                return True
        except ValueError:
            continue
    return False

def flush_traffic_snapshot():
    """Persist only traffic counters before a proxy lifecycle operation."""
    with STATS_BUILD_LOCK:
        (
            active_by_user,
            recent_by_user,
            _connection_counts,
            user_octets,
            metrics,
            process_generation,
        ) = stable_telemt_runtime_snapshot()
        update_proxy_client_sessions(
            active_by_user,
            recent_by_user,
            user_octets,
            process_generation,
        )
        metric_traffic = collect_traffic(metrics, process_generation)
        persistent = sum(
            safe_int(values.get("total"), 0)
            for values in proxy_traffic_totals().values()
        )
        payload = {"trafficTotal": max(safe_int(metric_traffic.get("total"), 0), persistent)}
    checkpoint_db()
    return payload

def user_payload(user, env, primary_name="", active_counts=None, proxy_running=True, include_link=False):
    active_counts = active_counts or {}
    domain = env.get("SERVER_IP", "")
    port = env.get("PROXY_PORT", "")
    fake = build_fake_secret(user["secret"], env.get("FAKE_DOMAIN") or domain)
    is_primary = user["username"] == primary_name
    enabled = bool(user.get("enabled"))
    status = "error" if enabled and not proxy_running else ("enabled" if enabled else "disabled")
    return {
        "username": user["username"],
        "note": user.get("note") or "",
        "enabled": enabled,
        "accessMode": user.get("access_mode") if user.get("access_mode") in ("block", "allow") else "block",
        "primary": is_primary,
        "status": status,
        "error": status == "error",
        "activeClients": int(active_counts.get(user["username"], 0) or 0),
        "connectUrl": public_connect_url(env) if is_primary else "",
        **({"displayUrl": display_connect_url(domain, port, fake)} if include_link else {}),
    }
