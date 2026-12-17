"""One ordered, filtered SQLite view for the panel and CSV downloads."""
import csv
import datetime as dt
import io
import ipaddress

from config import safe_int
from database import db
from telemt import entry_matches_ip, traffic_stamps

PAGE_SIZE = 100
FIELDS = ("proxy", "ip", "country", "region", "city", "provider")
SORT = {
    "ip": "ip_order(ip)", "proxy": "fold(proxy)", "provider": "fold(provider)",
    "country": "fold(country)", "region": "fold(region)", "city": "fold(city)",
    "dayTraffic": "dayTraffic", "totalTraffic": "totalTraffic",
    "totalSeconds": "totalSeconds", "activeSince": "lastSeen",
}


class SnapshotChanged(Exception):
    pass


def _ip_order(value):
    try:
        addr = ipaddress.ip_address(value)
        return bytes([addr.version]) + addr.packed
    except ValueError:
        return b'\xff' + value.encode()


def _location(geo, index):
    parts = [s.strip() for s in geo.split(",") if s.strip()]
    if index == 0:
        return parts[0] if parts else "—"
    if index == 1:
        return parts[1] if len(parts) >= 3 else "—"
    return ", ".join(parts[2:] if len(parts) >= 3 else parts[1:]) or "—"


def prepare_history(conn, active):
    conn.execute("BEGIN")
    conn.execute("CREATE TEMP TABLE live(proxy,ip,PRIMARY KEY(proxy,ip)) WITHOUT ROWID")
    conn.executemany("INSERT OR IGNORE INTO live VALUES (?,?)", active)
    blocked = {r[0] for r in conn.execute("SELECT entry FROM blocked WHERE mode='block'")}
    allowed = {}
    for proxy, entry in conn.execute("SELECT proxy,entry FROM proxy_allowed"):
        allowed.setdefault(proxy, set()).add(entry)
    conn.create_function("blocked_ip", 1, lambda ip: bool(blocked) and entry_matches_ip(ip, blocked))
    conn.create_function("allowed_ip", 2, lambda p, ip: p in allowed and entry_matches_ip(ip, allowed[p]))
    conn.create_function("fold", 1, str.casefold)
    conn.create_function("ip_order", 1, _ip_order)
    conn.create_function("location", 2, _location)
    stamps = traffic_stamps()
    conn.create_function("stamp", 1, stamps.__getitem__, deterministic=True)
    conn.execute("""
        CREATE TEMP VIEW history_rows AS
        SELECT pc.proxy, pc.proxy proxyName, pc.ip,
               COALESCE(NULLIF(si.geo,''),'—') geo,
               location(COALESCE(si.geo,''),0) country, location(COALESCE(si.geo,''),1) region,
               location(COALESCE(si.geo,''),2) city, COALESCE(NULLIF(si.provider,''),'—') provider,
               si.geo_lat lat, si.geo_lon lon, pc.first_seen firstSeen, pc.last_seen lastSeen,
               COALESCE(pc.total_seconds,0) totalSeconds, COALESCE(pc.active_since,0) activeSince,
               MAX(COALESCE(pc.favorite,0),COALESCE(si.favorite,0)) favorite,
               blocked_ip(pc.ip) blocked, allowed_ip(pc.proxy,pc.ip) allowed,
               live.ip IS NOT NULL online, COALESCE(pc.traffic_bytes,0) totalTraffic,
               CASE WHEN pc.traffic_day_stamp=stamp(0) THEN pc.traffic_day_bytes ELSE 0 END dayTraffic,
               CASE WHEN pc.traffic_week_stamp=stamp(1) THEN pc.traffic_week_bytes ELSE 0 END weekTraffic,
               CASE WHEN pc.traffic_month_stamp=stamp(2) THEN pc.traffic_month_bytes ELSE 0 END monthTraffic
        FROM proxy_clients pc LEFT JOIN seen_ips si ON si.ip=pc.ip
        LEFT JOIN live ON live.proxy=pc.proxy AND live.ip=pc.ip
        WHERE NOT EXISTS (SELECT 1 FROM ignored_clients i WHERE i.proxy=pc.proxy AND i.ip=pc.ip)
    """)


def _selection(filters, sort):
    conditions, params = [], []
    if filters.get("exactIp"):
        conditions.append("ip=?")
        params.append(str(filters["exactIp"]))
    if filters.get("proxy"):
        conditions.append("proxy=?")
        params.append(str(filters["proxy"]))
    if filters.get("group") in ("favorite", "regular"):
        conditions.append("favorite=?")
        params.append(int(filters["group"] == "favorite"))
    status = filters.get("status")
    if status in ("online", "offline"):
        conditions.append("NOT blocked AND online=?")
        params.append(int(status == "online"))
    if status == "blocked":
        conditions.append("blocked")
    quick = str(filters.get("q") or "").strip().casefold()
    if quick:
        conditions.append("(instr(fold(ip),?) OR instr(fold(proxy),?) OR instr(fold(provider),?) OR instr(fold(geo),?))")
        params.extend([quick]*4)
    fields = filters.get("fields")
    if isinstance(fields, dict):
        for key in FIELDS:
            needle = str(fields.get(key) or "").strip().casefold()
            if needle:
                conditions.append(f"instr(fold({key}),?)")
                params.append(needle)
    where = " FROM history_rows" + (" WHERE " + " AND ".join(conditions) if conditions else "")
    direction = "ASC" if filters.get("dir") == "asc" else "DESC"
    order = f" ORDER BY online DESC, {SORT.get(str(sort), 'lastSeen')} {direction}, proxy, ip"
    return where, params, order


def _start(conn, snapshot_id):
    from stats import current_snapshot
    snapshot = current_snapshot()
    current_id = str(snapshot.get("snapshotId") or "")
    if snapshot_id and current_id != snapshot_id:
        raise SnapshotChanged
    prepare_history(conn, ((item["proxy"], item["ip"]) for item in snapshot.get("activeClients", [])))
    return current_id


def query_history(filters: dict, sort: str, page: int, snapshot_id: str) -> dict:
    where, params, order = _selection(filters, sort)
    with db() as conn:
        current_id = _start(conn, snapshot_id)
        total, online = conn.execute("SELECT COUNT(*), COALESCE(SUM(online),0)" + where, params).fetchone()
        pages = max(1, (total + PAGE_SIZE-1)//PAGE_SIZE)
        page = min(pages, max(1, safe_int(page, 1)))
        rows = conn.execute("SELECT *" + where + order + " LIMIT ? OFFSET ?",
                            [*params, PAGE_SIZE, (page-1)*PAGE_SIZE])
        items = [dict(row) for row in rows]
        for item in items:
            for field in ("online", "favorite", "blocked", "allowed"):
                item[field] = bool(item[field])
            item["trafficEstimated"] = True
        return {"proxy": filters.get("proxy", ""), "group": filters.get("group", "all"),
                "items": items, "total": total, "online": online, "page": page, "pages": pages,
                "pageSize": PAGE_SIZE, "snapshotId": current_id}


def _safe(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def export_csv(filters, sort, snapshot_id):
    where, params, order = _selection(filters, sort)
    with db() as conn:
        _start(conn, snapshot_id)
        cursor = conn.execute(
            "SELECT proxy,ip,geo,provider,firstSeen,lastSeen,online,blocked,favorite,totalSeconds,"
            "dayTraffic,totalTraffic" + where + order, params)
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["Прокси", "IP", "География", "Провайдер", "Первое подключение (Unix, с)",
                         "Последнее подключение (Unix, с)", "Онлайн", "Заблокирован", "Избранное",
                         "Время (с)", f"Трафик за {dt.date.today()} (байты, оценка по IP)",
                         "Трафик за всё время (байты, оценка по IP)"])
        yield output.getvalue().encode("utf-8-sig")
        while batch := cursor.fetchmany(256):
            output.seek(0)
            output.truncate()
            writer.writerows(map(_safe, row) for row in batch)
            yield output.getvalue().encode("utf-8")
