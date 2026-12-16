"""Per-key policy. Discover safe file mappings, never mutate via the Telemt API."""
import datetime as dt
import json
import re

from database import db, read_users
from diagnostics import data_for, publication


FIELDS = ("expiration_rfc3339", "data_quota_bytes", "max_unique_ips", "max_tcp_conns",
          "rate_limit_up_bps", "rate_limit_down_bps")


TABLES = {
    "expiration_rfc3339": "user_expirations",
    "data_quota_bytes": "user_data_quota",
    "max_unique_ips": "user_max_unique_ips",
    "max_tcp_conns": "user_max_tcp_conns",
    "rate_limit_up_bps": "user_rate_limits",
    "rate_limit_down_bps": "user_rate_limits",
}


def discover():
    caps = data_for("capabilities")
    version = caps.get("software_version")
    if not version or version != data_for("system/info").get("version"):
        return {}
    operations = {op.get("path") for op in caps.get("operations") or []
                  if isinstance(op, dict) and op.get("method") == "GET"
                  and op.get("enabled") is True and op.get("supported") is True
                  and op.get("available") is not False}
    if not {"/v1/config/schema", "/v1/config/state", "/v1/users"} <= operations:
        return {}
    if publication(data_for("config/state?sections=access")) != "published_match":
        return {}
    tables = {}
    for entry in data_for("config/schema").get("fields") or []:
        if not isinstance(entry, dict):
            continue
        field = (entry.get("api") or {}).get("request_field")
        if field not in FIELDS or (entry.get("apply") or {}).get("watcher") != "supported":
            continue
        path = "access." + TABLES[field] + ".{username}"
        if field.startswith("rate_limit_"):
            path += "." + field.removeprefix("rate_limit_")
        if entry.get("path") != path:
            continue
        if field == "data_quota_bytes" and "/v1/stats/users/quota" not in operations:
            continue
        if field.startswith("rate_limit") and entry.get("unit") not in ("bps", "bits_per_second", "bit/s"):
            continue
        if field == "expiration_rfc3339" and (entry.get("value") or {}).get("type") != "string":
            continue
        tables[field] = TABLES[field]
    return tables


def validate_limits(values: dict, capabilities: dict) -> dict:
    if not isinstance(values, dict) or set(values) - set(FIELDS):
        raise ValueError("Неизвестный параметр ограничения")
    result = {}
    for field, raw in values.items():
        if raw in ("", None):
            continue
        if not capabilities.get(field):
            raise ValueError("Поддержка ограничения не подтверждена для этой сборки Telemt")
        if field == "expiration_rfc3339":
            try:
                instant = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                if not instant.tzinfo:
                    raise ValueError
                result[field] = instant.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
            except (ValueError, OverflowError) as exc:
                raise ValueError("Укажите дату и время с часовым поясом") from exc
        else:
            if not re.fullmatch(r"[1-9][0-9]{0,15}", str(raw)) or int(raw) > 2**53-1:
                raise ValueError("Введите целое положительное число или очистите поле")
            # Schema and users DTO agree on bits per second. No byte conversion.
            result[field] = int(raw)
    return result


def quota_snapshot() -> dict:
    result = {}
    for user in data_for("stats/users/quota").get("users") or []:
        if not isinstance(user, dict) or not isinstance(user.get("username"), str):
            continue
        quota, used = user.get("data_quota_bytes"), user.get("used_bytes")
        schedule = user.get("quota_schedule_state")
        state = "unknown"
        remaining = None
        if schedule in ("error", "overdue", "pending"):
            state = "schedule_error" if schedule == "error" else schedule
        elif "data_quota_bytes" in user and quota in (None, 0):
            state = "unlimited"
        elif type(quota) is int and quota > 0 and type(used) is int and used >= 0:
            remaining = max(0, quota - used)
            state = "exhausted" if not remaining else "available"
        result[user["username"]] = {
            "state": state, "quota_exhausted": state == "exhausted",
            "available": state in ("available", "unlimited"), "used_bytes": used,
            "remaining_bytes": remaining, "period": user.get("active_quota_period"),
            "schedule": schedule, "nextReset": user.get("quota_next_reset_epoch_secs"),
        }
    return result


def has_active_limits():
    with db() as conn:
        return bool(conn.execute("SELECT 1 FROM mt_users WHERE limits_json<>'{}' LIMIT 1").fetchone())


def limits_payload(username):
    user = next((row for row in read_users() if row["username"] == username), None)
    if not user:
        return None
    return {"key_id": user["key_id"], "values": json.loads(user["limits_json"]).get("values", {}),
            "supported": list(discover()), "quota": quota_snapshot().get(username, {"state": "unknown"})}


def prepare_change(key_id, values):
    user = next((row for row in read_users() if row["key_id"] == key_id), None)
    if not user:
        raise ValueError("Ключ не найден")
    tables = discover()
    previous = json.loads(user["limits_json"])
    if any(tables.get(field) != path for field, path in previous.get("tables", {}).items()):
        raise ValueError("Эта сборка не подтвердила поддержку прежних ограничений")
    normalized = validate_limits(values, tables)
    policy = {"values": normalized, "tables": {k: tables[k] for k in normalized}} if normalized else {}
    return {"key_id": key_id, "username": user["username"], "previous_json": user["limits_json"],
            "next_json": json.dumps(policy, sort_keys=True)}


def config_sections(users, change=None):
    sections = {}
    for user in users:
        policy = user.get("limits_json") or "{}"
        if change and change["key_id"] == user.get("key_id"):
            policy = change["next_json"]
        policy = json.loads(policy)
        for field, value in policy.get("values", {}).items():
            table = policy["tables"][field]
            if field not in FIELDS or TABLES[field] != table:
                raise ValueError("Некорректная политика ключа")
            name = json.dumps(user["username"], ensure_ascii=False)
            if field.startswith("rate_limit_"):
                name += "." + field.removeprefix("rate_limit_")
            sections.setdefault(table, []).append(f"{name} = {json.dumps(value)}")
    return "".join(f"\n[access.{name}]\n" + "\n".join(rows) + "\n" for name, rows in sections.items())


def matches(change, users):
    policy = json.loads(change["next_json"]).get("values", {})
    previous = json.loads(change["previous_json"]).get("values", {})
    actual = next((u for u in users if u["username"] == change["username"]), {})
    for field in set(policy) | set(previous):
        if field not in actual:
            return False
        value = actual[field]
        if field == "expiration_rfc3339" and value is not None:
            value = validate_limits({field: value}, {field: True})[field]
        if value != policy.get(field):
            return False
    return True


def commit_change(change):
    with db() as conn:
        updated = conn.execute("""UPDATE mt_users SET limits_json=? WHERE key_id=? AND username=?
            AND limits_json=?""", (change["next_json"], change["key_id"], change["username"],
                                   change["previous_json"]))
        if updated.rowcount != 1:
            raise ValueError("Ключ изменён параллельно")
