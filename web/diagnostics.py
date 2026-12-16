"""Authenticated, allow-listed service diagnostics from local read-only probes."""
import json
import re
import socket
import ssl
import urllib.error
import urllib.request

import mtproto_control
from config import load_env, safe_int
from database import stat_get, stat_set


def probe(path):
    try:
        try:
            response = urllib.request.urlopen("http://127.0.0.1:9091/v1/" + path, timeout=1)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            status = response.getcode()
            try:
                payload = json.loads(response.read(4 * 1024 * 1024))
            except ValueError:
                payload = {}
            return status, payload if isinstance(payload, dict) else {}
    except (OSError, ValueError):
        return None, {}


def data_for(path):
    status, payload = probe(path)
    if status == 200 and payload.get("ok") is True and isinstance(payload.get("data"), dict):
        return payload["data"]
    return {}


def readiness(status, payload):
    if status == 404:
        return "unsupported", "unsupported"
    body = payload.get("data")
    body = body if isinstance(body, dict) else {}
    if status == 503 or (status == 200 and body.get("ready") is False):
        reason = body.get("reason")
        return "not_ready", reason if reason in ("admission_closed", "no_healthy_upstreams") else "not_ready"
    if status == 200 and payload.get("ok") is True and body.get("ready") is True:
        return "ready", ""
    return "unknown", "unknown"


def readiness_probe(now):
    state, reason = readiness(*probe("health/ready"))
    if state == "ready":
        stat_set("ready_success", now)
    return {"ready": state, "reason": reason, "checkedAt": now,
            "lastSuccessAt": safe_int(stat_get("ready_success"), 0) or None}


def publication(state):
    comparison = state.get("comparison")
    if state.get("runtime_sample_current") is not True or not isinstance(comparison, dict):
        return "unknown"
    if state.get("desired_status") == "invalid":
        return "invalid"
    if state.get("desired_status") != "valid":
        return "unknown"
    status = comparison.get("status")
    return status if status in ("published_match", "process_deferred", "pending_publication") else "unknown"


def certificate_expiry():
    env = load_env()
    domain = env.get("PANEL_DOMAIN") or env.get("SERVER_IP")
    if not domain:
        return None
    try:
        context = ssl.create_default_context()
        with socket.create_connection(("127.0.0.1", int(env.get("PROXY_PORT") or 443)), timeout=2) as raw:
            with context.wrap_socket(raw, server_hostname=domain) as conn:
                return int(ssl.cert_time_to_seconds(conn.getpeercert()["notAfter"]))
    except (OSError, ValueError, KeyError):
        return None


def service_state(running, health):
    if not running:
        return "unknown" if health == "unknown" else "stopped"
    return health if health in ("starting", "healthy", "unhealthy") else "running"


def diagnostics_snapshot(now: int) -> dict:
    from stats import current_snapshot
    sample = current_snapshot()
    info = data_for("system/info")
    gates = data_for("runtime/gates")
    state = data_for("config/state")
    dcs = data_for("stats/dcs")
    capabilities = data_for("capabilities")
    version = info.get("version")
    mode = gates.get("use_middle_proxy")
    mode = "direct" if mode is False or gates.get("reroute_active") is True else ("middle" if mode is True else "unknown")
    return {
        **{k: sample[k] for k in ("ready", "reason", "checkedAt", "lastSuccessAt", "paused",
                                   "usersState", "metricsState", "sampledAt", "activePairs", "activeConnections", "active")},
        "process": service_state(sample["running"], sample["proxyHealth"]),
        "version": version if isinstance(version, str) and re.fullmatch(r"v?\d+\.\d+\.\d+", version) else None,
        "uptimeSeconds": safe_int(info.get("uptime_seconds"), sample["uptimeSeconds"]),
        "filter": service_state(*mtproto_control.container_state("filter")),
        "caddy": service_state(*mtproto_control.container_state("caddy")),
        "certificateExpiresAt": certificate_expiry(),
        "route": mode,
        "dcAvailable": dcs.get("middle_proxy_enabled") is True and not dcs.get("reason"),
        "config": publication(state),
        "sources": {name: {"lastSuccessAt": source["lastSuccessAt"],
                           "ageSeconds": now - source["lastSuccessAt"] if source["lastSuccessAt"] else None}
                    for name, source in sample["telemtDataStatus"]["sources"].items()},
        "capabilities": {"discovery": bool(capabilities), "config": bool(state), "routes": bool(gates),
                         "readiness": sample["ready"] not in ("unknown", "unsupported"), "dcs": bool(dcs)},
    }
