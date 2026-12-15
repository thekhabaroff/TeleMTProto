"""Traffic summaries, geolocation, Telegram ping, and statistics cache."""
import datetime as dt
import errno
import ipaddress
import json
import logging
import math
import queue
import re
import selectors
import socket
import threading
import time
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)
from config import load_env, safe_int
from database import (
    bot_cleanup_settings,
    connect_analytics_settings,
    connection_profile_view_totals,
    db,
    ensure_connection_profile_run,
    primary_username,
    read_users,
    stat_get,
    stat_set,
)
from telemt import (
    STATS_BUILD_LOCK,
    blocked_entries,
    build_fake_secret,
    collect_traffic,
    direct_tg_url,
    display_connect_url,
    entry_matches_ip,
    proxy_allowed_map,
    proxy_process_generation,
    proxy_traffic_totals,
    public_connect_url,
    proxy_container_state,
    stable_telemt_runtime_snapshot,
    telemt_runtime_snapshot,
    telemt_data_status_snapshot,
    traffic_stamps,
    update_proxy_client_sessions,
)

def connection_marketing_stats():
    now = int(time.time())
    with db() as conn:
        run = ensure_connection_profile_run(conn, now=now)
        global_row = conn.execute(
            "SELECT COUNT(*) unique_visitors,COALESCE(SUM(visits),0) total_views,"
            "MIN(first_seen) started_at FROM connect_visitors"
        ).fetchone()
        site_row = conn.execute(
            "SELECT MIN(created_at) started_at FROM mt_users WHERE COALESCE(created_at,0)>0"
        ).fetchone()
        profile_row = connection_profile_view_totals(
            conn,
            run["profile_id"],
            run["profile_name"],
        )
        schedule = conn.execute(
            "SELECT profile_id,expires_at FROM connection_profile_schedule WHERE id=1"
        ).fetchone()
    remaining_seconds = None
    if schedule and safe_int(schedule["profile_id"], -1) == safe_int(run["profile_id"], 0):
        remaining_seconds = max(0, safe_int(schedule["expires_at"], now) - now)
    started_candidates = [
        safe_int(site_row["started_at"] if site_row else 0, 0),
        safe_int(global_row["started_at"] if global_row else 0, 0),
        safe_int(run["started_at"], now),
    ]
    global_started_at = min(value for value in started_candidates if value > 0)
    global_period_seconds = max(0, now - global_started_at)
    return {
        "profileId": safe_int(run["profile_id"], 0),
        "profileName": str(run["profile_name"] or "Стандарт"),
        "profileStartedAt": (
            safe_int(profile_row["started_at"] if profile_row else 0, 0)
            or safe_int(run["started_at"], now)
        ),
        "profileUniqueVisitors": safe_int(profile_row["unique_visitors"] if profile_row else 0, 0),
        "profileViews": safe_int(profile_row["total_views"] if profile_row else 0, 0),
        "globalUniqueVisitors": safe_int(global_row["unique_visitors"] if global_row else 0, 0),
        "globalViews": safe_int(global_row["total_views"] if global_row else 0, 0),
        "globalStartedAt": global_started_at,
        "globalPeriodSeconds": global_period_seconds,
        "globalPeriodDays": max(1, math.ceil(global_period_seconds / 86400)),
        "remainingSeconds": remaining_seconds,
        "remainingDays": max(1, math.ceil(remaining_seconds / 86400)) if remaining_seconds else 0,
    }

def fmt_bytes(value):
    try:
        value = int(value)
    except Exception:
        value = 0
    if value >= 1_000_000_000:
        return f"{value / 1_000_000_000:.1f}GB"
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}MB"
    if value >= 1_000:
        return f"{value / 1_000:.1f}kB"
    return f"{value}B"

def update_seen(ips):
    if not ips:
        return
    with db() as conn:
        for ip in ips:
            conn.execute(
                """
                INSERT INTO seen_ips(ip) VALUES(?)
                ON CONFLICT(ip) DO UPDATE SET last_seen=strftime('%s','now')
                """,
                (ip,),
            )

def uptime_seconds(started_at=None):
    raw = (started_at if started_at is not None else proxy_process_generation()).strip()
    if not raw:
        return 0
    try:
        started = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return max(0, int((dt.datetime.now(dt.timezone.utc) - started).total_seconds()))
    except Exception:
        return 0

def fmt_uptime(seconds):
    seconds = int(seconds or 0)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, seconds = divmod(rest, 60)
    if days:
        return f"{days}д {hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

def traffic_period_value(name, stamp, total):
    stamp_key = f"traffic_{name}"
    base_key = f"traffic_{name}_base"
    if stat_get(stamp_key) != stamp:
        stat_set(stamp_key, stamp)
        stat_set(base_key, total)
    base = safe_int(stat_get(base_key, str(total)) or total, total)
    if total < base:
        base = total
        stat_set(base_key, base)
    value = max(0, total - base)
    stat_set(f"traffic_{name}_last", value)
    return value

def ignored_client_pairs():
    enabled, _ = bot_cleanup_settings()
    if not enabled:
        return set()
    with db() as conn:
        rows = conn.execute("SELECT proxy,ip FROM ignored_clients").fetchall()
    return {(row["proxy"], row["ip"]) for row in rows}

def purge_zero_traffic_clients(now=None):
    now = safe_int(now, int(time.time()))
    enabled, minutes = bot_cleanup_settings()
    if not enabled:
        return 0
    cutoff = now - minutes * 60
    stale_tombstone_cutoff = now - IGNORED_CLIENT_RETENTION_SECONDS
    with db() as conn:
        rows = conn.execute(
            """
            SELECT pc.proxy, pc.ip
            FROM proxy_clients pc
            WHERE COALESCE(pc.traffic_bytes,0)=0
              AND COALESCE(pc.zero_since,0)>0
              AND pc.zero_since<=?
            """,
            (cutoff,),
        ).fetchall()
        removed_ips = set()
        for row in rows:
            proxy, ip = row["proxy"], row["ip"]
            conn.execute(
                """
                INSERT INTO ignored_clients(proxy,ip,ignored_at) VALUES(?,?,?)
                ON CONFLICT(proxy,ip) DO UPDATE SET ignored_at=excluded.ignored_at
                """,
                (proxy, ip, now),
            )
            conn.execute("DELETE FROM proxy_client_traffic_daily WHERE proxy=? AND ip=?", (proxy, ip))
            conn.execute("DELETE FROM proxy_client_online_daily WHERE proxy=? AND ip=?", (proxy, ip))
            conn.execute("DELETE FROM proxy_clients WHERE proxy=? AND ip=?", (proxy, ip))
            removed_ips.add(ip)

        # Older zero-traffic entries can survive only in seen_ips after their
        # per-proxy row has already disappeared.  Tombstone them for every
        # enabled proxy so Telemt's recent-IP cache cannot add them back.
        orphan_rows = conn.execute(
            """
            SELECT s.ip
            FROM seen_ips s
            WHERE COALESCE(NULLIF(s.first_seen,0),s.last_seen,0)<=?
              AND NOT EXISTS (
                  SELECT 1 FROM proxy_clients pc WHERE pc.ip=s.ip
              )
            """,
            (cutoff,),
        ).fetchall()
        orphan_rows = [row for row in orphan_rows if row["ip"] not in removed_ips]
        enabled_proxies = [
            row["username"]
            for row in conn.execute("SELECT username FROM mt_users WHERE enabled=1").fetchall()
        ]
        if not enabled_proxies:
            enabled_proxies = [
                row["proxy"]
                for row in conn.execute("SELECT DISTINCT proxy FROM proxy_clients WHERE proxy<>''").fetchall()
            ]
        for row in orphan_rows:
            ip = row["ip"]
            for proxy in enabled_proxies:
                conn.execute(
                    """
                    INSERT INTO ignored_clients(proxy,ip,ignored_at) VALUES(?,?,?)
                    ON CONFLICT(proxy,ip) DO UPDATE SET ignored_at=excluded.ignored_at
                    """,
                    (proxy, ip, now),
                )
            removed_ips.add(ip)
        for ip in removed_ips:
            conn.execute(
                """
                DELETE FROM seen_ips
                WHERE ip=?
                  AND NOT EXISTS (SELECT 1 FROM proxy_clients pc WHERE pc.ip=seen_ips.ip)
                """,
                (ip,),
            )
        conn.execute("DELETE FROM ignored_clients WHERE ignored_at<?", (stale_tombstone_cutoff,))
    return len(rows) + len(orphan_rows)

def fmt_duration(seconds):
    seconds = safe_int(seconds, 0)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, _ = divmod(rest, 60)
    if days:
        return f"{days}д {hours}ч {minutes}м"
    if hours:
        return f"{hours}ч {minutes}м"
    return f"{minutes}м"

def proxy_client_rows(active_by_user):
    blocked = blocked_entries()
    allowed_by_proxy = proxy_allowed_map()
    ignored_pairs = ignored_client_pairs()
    day_stamp, week_stamp, month_stamp = traffic_stamps()
    with db() as conn:
        rows = conn.execute(
            """
            SELECT pc.proxy, pc.ip, pc.first_seen, pc.last_seen, pc.total_seconds,
                   pc.active_since, MAX(COALESCE(pc.favorite,0),COALESCE(si.favorite,0)) favorite, COALESCE(pc.traffic_bytes,0) traffic_bytes,
                   COALESCE(pc.traffic_day_bytes,0) traffic_day_bytes,
                   COALESCE(pc.traffic_week_bytes,0) traffic_week_bytes,
                   COALESCE(pc.traffic_month_bytes,0) traffic_month_bytes,
                   COALESCE(pc.traffic_day_stamp,'') traffic_day_stamp,
                   COALESCE(pc.traffic_week_stamp,'') traffic_week_stamp,
                   COALESCE(pc.traffic_month_stamp,'') traffic_month_stamp,
                   COALESCE(NULLIF(si.geo,''),'—') geo,
                   si.geo_lat geo_lat, si.geo_lon geo_lon,
                   COALESCE(NULLIF(si.provider,''),'—') provider
            FROM proxy_clients pc
            LEFT JOIN seen_ips si ON si.ip=pc.ip
            ORDER BY pc.proxy, pc.first_seen DESC, pc.ip
            """
        ).fetchall()
        daily_rows = conn.execute(
            """
            SELECT proxy, ip, day, COALESCE(bytes,0) bytes
            FROM proxy_client_traffic_daily
            WHERE day >= date('now','-90 days')
            ORDER BY day
            """
        ).fetchall()
        online_rows = conn.execute(
            """
            SELECT proxy, ip, day, COALESCE(seconds,0) seconds
            FROM proxy_client_online_daily
            WHERE day >= date('now','-90 days')
            ORDER BY day
            """
        ).fetchall()
    daily = {}
    for drow in daily_rows:
        daily.setdefault((drow["proxy"], drow["ip"]), []).append({
            "day": drow["day"],
            "bytes": safe_int(drow["bytes"], 0),
            "human": fmt_bytes(drow["bytes"]),
        })
    online_daily = {}
    for orow in online_rows:
        online_daily.setdefault((orow["proxy"], orow["ip"]), []).append({
            "day": orow["day"],
            "seconds": safe_int(orow["seconds"], 0),
            "human": fmt_duration(orow["seconds"]),
        })
    grouped = {}
    for row in rows:
        proxy = row["proxy"]
        pair = (proxy, row["ip"])
        online = row["ip"] in active_by_user.get(proxy, set()) and pair not in ignored_pairs
        day_traffic = safe_int(row["traffic_day_bytes"], 0) if row["traffic_day_stamp"] == day_stamp else 0
        week_traffic = safe_int(row["traffic_week_bytes"], 0) if row["traffic_week_stamp"] == week_stamp else 0
        month_traffic = safe_int(row["traffic_month_bytes"], 0) if row["traffic_month_stamp"] == month_stamp else 0
        item = {
            "ip": row["ip"], "geo": row["geo"], "provider": row["provider"],
            "lat": row["geo_lat"], "lon": row["geo_lon"], "online": online,
            "favorite": bool(row["favorite"]),
            "blocked": entry_matches_ip(row["ip"], blocked),
            "allowed": entry_matches_ip(row["ip"], allowed_by_proxy.get(proxy, set())),
            "firstSeen": row["first_seen"], "lastSeen": row["last_seen"],
            "activeSince": row["active_since"],
            "totalSeconds": safe_int(row["total_seconds"], 0),
            "totalTime": fmt_duration(row["total_seconds"]),
            "totalTraffic": safe_int(row["traffic_bytes"], 0),
            "totalTrafficHuman": fmt_bytes(row["traffic_bytes"]),
            "dayTraffic": day_traffic, "dayTrafficHuman": fmt_bytes(day_traffic),
            "weekTraffic": week_traffic, "weekTrafficHuman": fmt_bytes(week_traffic),
            "monthTraffic": month_traffic, "monthTrafficHuman": fmt_bytes(month_traffic),
            "trafficSeries": daily.get(pair, []), "onlineSeries": online_daily.get(pair, []),
        }
        grouped.setdefault(proxy, []).append(item)

    today = dt.date.today()
    starts = {
        "today": int(dt.datetime.combine(today, dt.time.min).timestamp()),
        "week": int(dt.datetime.combine(today - dt.timedelta(days=6), dt.time.min).timestamp()),
        "month": int(dt.datetime.combine(today - dt.timedelta(days=29), dt.time.min).timestamp()),
    }
    by_proxy, unique_by_ip = {}, {}
    for proxy, items in grouped.items():
        items.sort(key=lambda item: (-safe_int(item["firstSeen"], 0), item["ip"]))
        favorites = [item for item in items if item["favorite"]]
        regular = [item for item in items if not item["favorite"]]
        by_proxy[proxy] = {
            "total": len(items),
            "online": sum(bool(item["online"]) for item in items),
            "blocked": sum(bool(item["blocked"]) for item in items),
            "favorites": len(favorites),
            "favoriteOnline": sum(bool(item["online"]) for item in favorites),
            "regular": len(regular),
            "regularOnline": sum(bool(item["online"]) for item in regular),
        }
        for item in items:
            previous = unique_by_ip.get(item["ip"])
            if previous is None:
                unique_by_ip[item["ip"]] = {
                    "favorite": bool(item["favorite"]), "blocked": bool(item["blocked"]),
                    "online": bool(item["online"]), "lastSeen": safe_int(item["lastSeen"], 0),
                }
                continue
            previous["favorite"] = previous["favorite"] or bool(item["favorite"])
            previous["blocked"] = previous["blocked"] or bool(item["blocked"])
            previous["online"] = previous["online"] or bool(item["online"])
            previous["lastSeen"] = max(previous["lastSeen"], safe_int(item["lastSeen"], 0))

    summary = {
        "byProxy": by_proxy,
        "uniqueClientIps": len(unique_by_ip),
        "favoriteClientIps": sum(item["favorite"] for item in unique_by_ip.values()),
        "blockedClientIps": sum(item["blocked"] for item in unique_by_ip.values()),
    }
    for period, start in starts.items():
        summary[f"uniqueOnline{period.title()}"] = sum(
            item["online"] or item["lastSeen"] >= start for item in unique_by_ip.values()
        )
    return {proxy: items[:100] for proxy, items in grouped.items()}, summary


def proxy_client_page(proxy, group="regular", page=1, filters=None):
    """Return one filtered page of a proxy's saved client history."""
    proxy = str(proxy or "").strip()
    group = "favorite" if group == "favorite" else "regular"
    try:
        page = max(1, int(page))
    except (TypeError, ValueError):
        page = 1
    page_size = 100
    filters = filters if isinstance(filters, dict) else {}
    active_by_user = telemt_runtime_snapshot()[0]
    active_ips = set(active_by_user.get(proxy, set()))
    blocked = blocked_entries()
    allowed = proxy_allowed_map().get(proxy, set())
    ignored = ignored_client_pairs()
    day_stamp, week_stamp, month_stamp = traffic_stamps()
    with db() as conn:
        rows = conn.execute(
            """
            SELECT pc.proxy, pc.ip, pc.first_seen, pc.last_seen, pc.total_seconds,
                   pc.active_since,
                   MAX(COALESCE(pc.favorite,0),COALESCE(si.favorite,0)) favorite,
                   COALESCE(pc.traffic_bytes,0) traffic_bytes,
                   COALESCE(pc.traffic_day_bytes,0) traffic_day_bytes,
                   COALESCE(pc.traffic_week_bytes,0) traffic_week_bytes,
                   COALESCE(pc.traffic_month_bytes,0) traffic_month_bytes,
                   COALESCE(pc.traffic_day_stamp,'') traffic_day_stamp,
                   COALESCE(pc.traffic_week_stamp,'') traffic_week_stamp,
                   COALESCE(pc.traffic_month_stamp,'') traffic_month_stamp,
                   COALESCE(NULLIF(si.geo,''),'—') geo,
                   si.geo_lat geo_lat, si.geo_lon geo_lon,
                   COALESCE(NULLIF(si.provider,''),'—') provider
            FROM proxy_clients pc
            LEFT JOIN seen_ips si ON si.ip=pc.ip
            WHERE pc.proxy=?
            ORDER BY pc.first_seen DESC, pc.ip
            """,
            (proxy,),
        ).fetchall()

    def geo_fields(value):
        parts = [part.strip() for part in str(value or "").split(",") if part.strip()]
        if not parts or parts == ["—"]:
            return {"country": "—", "region": "—", "city": "—"}
        if len(parts) > 2:
            return {"country": parts[0], "region": parts[1], "city": ", ".join(parts[2:])}
        return {"country": parts[0], "region": "—", "city": parts[1] if len(parts) > 1 else "—"}

    def contains(value, needle):
        return not needle or needle.casefold() in str(value or "").casefold()

    query = str(filters.get("q") or "").strip()
    status_filter = str(filters.get("status") or "all")
    field_filters = filters.get("fields") if isinstance(filters.get("fields"), dict) else {}
    items = []
    for row in rows:
        ip = str(row["ip"])
        pair = (proxy, ip)
        if pair in ignored:
            continue
        favorite = bool(row["favorite"])
        if favorite != (group == "favorite"):
            continue
        geo = geo_fields(row["geo"])
        online = ip in active_ips
        is_blocked = entry_matches_ip(ip, blocked)
        if status_filter == "online" and (not online or is_blocked):
            continue
        if status_filter == "offline" and (online or is_blocked):
            continue
        if status_filter == "blocked" and not is_blocked:
            continue
        searchable = [ip, proxy, row["provider"], geo["country"], geo["region"], geo["city"]]
        if query and not any(contains(value, query) for value in searchable):
            continue
        if not contains(proxy, field_filters.get("proxy", "")):
            continue
        if not contains(ip, field_filters.get("ip", "")):
            continue
        if any(not contains(geo[key], field_filters.get(key, "")) for key in ("country", "region", "city")):
            continue
        if not contains(row["provider"], field_filters.get("provider", "")):
            continue
        day_traffic = safe_int(row["traffic_day_bytes"], 0) if row["traffic_day_stamp"] == day_stamp else 0
        items.append({
            "ip": ip, "geo": row["geo"], "provider": row["provider"],
            "lat": row["geo_lat"], "lon": row["geo_lon"], "online": online,
            "favorite": favorite,
            "blocked": is_blocked,
            "allowed": entry_matches_ip(ip, allowed),
            "firstSeen": safe_int(row["first_seen"], 0), "lastSeen": safe_int(row["last_seen"], 0),
            "activeSince": safe_int(row["active_since"], 0),
            "totalSeconds": safe_int(row["total_seconds"], 0),
            "totalTime": fmt_duration(row["total_seconds"]),
            "totalTraffic": safe_int(row["traffic_bytes"], 0),
            "totalTrafficHuman": fmt_bytes(row["traffic_bytes"]),
            "dayTraffic": day_traffic, "dayTrafficHuman": fmt_bytes(day_traffic),
            "weekTraffic": safe_int(row["traffic_week_bytes"], 0) if row["traffic_week_stamp"] == week_stamp else 0,
            "monthTraffic": safe_int(row["traffic_month_bytes"], 0) if row["traffic_month_stamp"] == month_stamp else 0,
        })

    sort_mode = str(filters.get("sort") or "activeSince")
    sort_dir = "asc" if filters.get("dir") == "asc" else "desc"
    def sort_key(item):
        if sort_mode == "ip":
            try:
                address = ipaddress.ip_address(item["ip"])
                return (0, address.version, int(address))
            except ValueError:
                return (1, 0, item["ip"])
        if sort_mode in ("country", "region", "city"):
            return (geo_fields(item["geo"])[sort_mode].casefold(), item["ip"])
        if sort_mode == "provider":
            return (str(item["provider"] or "—").casefold(), item["ip"])
        if sort_mode == "dayTraffic":
            return (item["dayTraffic"], item["ip"])
        if sort_mode == "totalTraffic":
            return (item["totalTraffic"], item["ip"])
        if sort_mode == "totalSeconds":
            return (item["totalSeconds"], item["ip"])
        return (item["lastSeen"] or item["activeSince"] or item["firstSeen"], item["ip"])

    items.sort(key=sort_key, reverse=sort_dir == "desc")
    total = len(items)
    online_count = sum(bool(item["online"]) for item in items)
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, pages)
    selected = items[(page - 1) * page_size:page * page_size]
    ips = [item["ip"] for item in selected]
    if ips:
        placeholders = ",".join("?" for _ in ips)
        with db() as conn:
            daily_rows = conn.execute(
                f"SELECT ip, day, COALESCE(bytes,0) bytes FROM proxy_client_traffic_daily "
                f"WHERE proxy=? AND ip IN ({placeholders}) AND day >= date('now','-90 days') ORDER BY day",
                (proxy, *ips),
            ).fetchall()
            online_rows = conn.execute(
                f"SELECT ip, day, COALESCE(seconds,0) seconds FROM proxy_client_online_daily "
                f"WHERE proxy=? AND ip IN ({placeholders}) AND day >= date('now','-90 days') ORDER BY day",
                (proxy, *ips),
            ).fetchall()
        traffic_by_ip, online_by_ip = {}, {}
        for row in daily_rows:
            traffic_by_ip.setdefault(row["ip"], []).append({"day": row["day"], "bytes": safe_int(row["bytes"], 0), "human": fmt_bytes(row["bytes"])})
        for row in online_rows:
            online_by_ip.setdefault(row["ip"], []).append({"day": row["day"], "seconds": safe_int(row["seconds"], 0), "human": fmt_duration(row["seconds"])})
        for item in selected:
            item["trafficSeries"] = traffic_by_ip.get(item["ip"], [])
            item["onlineSeries"] = online_by_ip.get(item["ip"], [])
    return {"proxy": proxy, "group": group, "page": page, "pageSize": page_size,
            "total": total, "online": online_count, "pages": pages, "items": selected}


def geo_map(ips):
    if not ips:
        return {}
    with db() as conn:
        rows = conn.execute(
            "SELECT ip, COALESCE(NULLIF(geo,''),'—') geo FROM seen_ips WHERE ip IN ({})".format(
                ",".join("?" for _ in ips)
            ),
            ips,
        ).fetchall()
    return {row["ip"]: row["geo"] for row in rows}

COUNTRY_NAMES = {
    "AD": "Andorra", "AE": "United Arab Emirates", "AF": "Afghanistan", "AG": "Antigua and Barbuda",
    "AI": "Anguilla", "AL": "Albania", "AM": "Armenia", "AO": "Angola", "AR": "Argentina",
    "AT": "Austria", "AU": "Australia", "AZ": "Azerbaijan", "BA": "Bosnia and Herzegovina",
    "BB": "Barbados", "BD": "Bangladesh", "BE": "Belgium", "BG": "Bulgaria", "BH": "Bahrain",
    "BR": "Brazil", "BY": "Belarus", "CA": "Canada", "CH": "Switzerland", "CL": "Chile",
    "CN": "China", "CO": "Colombia", "CZ": "Czechia", "DE": "Germany", "DK": "Denmark",
    "EE": "Estonia", "ES": "Spain", "FI": "Finland", "FR": "France", "GB": "United Kingdom",
    "GE": "Georgia", "GR": "Greece", "HK": "Hong Kong", "HR": "Croatia", "HU": "Hungary",
    "ID": "Indonesia", "IE": "Ireland", "IL": "Israel", "IN": "India", "IR": "Iran", "IT": "Italy",
    "JP": "Japan", "KG": "Kyrgyzstan", "KR": "South Korea", "KZ": "Kazakhstan", "LT": "Lithuania",
    "LU": "Luxembourg", "LV": "Latvia", "MD": "Moldova", "ME": "Montenegro", "MK": "North Macedonia",
    "MX": "Mexico", "MY": "Malaysia", "NL": "Netherlands", "NO": "Norway", "NZ": "New Zealand",
    "PL": "Poland", "PT": "Portugal", "RO": "Romania", "RS": "Serbia", "RU": "Russia",
    "SE": "Sweden", "SG": "Singapore", "SI": "Slovenia", "SK": "Slovakia", "TH": "Thailand",
    "TJ": "Tajikistan", "TR": "Turkey", "UA": "Ukraine", "UK": "United Kingdom", "US": "United States",
    "UZ": "Uzbekistan", "VN": "Vietnam",
}

def country_name(code):
    code = (code or "").strip().upper()
    return COUNTRY_NAMES.get(code, "" if len(code) == 2 else code)

def geo_name(value):
    return re.sub(r"\s+", " ", str(value or "").strip())

def safe_geo_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None

def ipinfo_geo_item(item):
    city = geo_name(item.get("city"))
    region = geo_name(item.get("region"))
    country = country_name(item.get("country"))
    parts = []
    if country:
        parts.append(country)
    if region:
        parts.append(region)
    if city:
        parts.append(city)
    lat = lon = None
    loc = (item.get("loc") or "").strip()
    if "," in loc:
        lat_raw, lon_raw = loc.split(",", 1)
        lat = safe_geo_float(lat_raw)
        lon = safe_geo_float(lon_raw)
    return {
        "geo": ", ".join(parts) or "—",
        "lat": lat,
        "lon": lon,
        "provider": geo_name(item.get("org")),
    }

def fetch_ipinfo_geo(ip):
    if not connect_analytics_settings()["geoLookupEnabled"]:
        return None
    req = urllib.request.Request(
        "https://ipinfo.io/{}/json".format(urllib.parse.quote(ip, safe="")),
        headers={"Accept": "application/json", "User-Agent": "MTProto-Panel/1.0"},
    )
    with urllib.request.urlopen(req, timeout=2) as response:
        item = json.loads(response.read().decode("utf-8", "ignore"))
    if not isinstance(item, dict) or item.get("bogon"):
        return None
    return ipinfo_geo_item(item)

GEO_REFRESH_LOCK = threading.Lock()

GEO_REFRESH_LAST = 0

GEO_REFRESH_INTERVAL = 5

STATS_CACHE_LOCK = threading.Lock()

STATS_CACHE = {"payload": None, "ts": 0.0}

STATS_CACHE_TTL = 6

STATS_BACKGROUND_INTERVAL = 15

TELEGRAM_PING_HOST = "api.telegram.org"

TELEGRAM_PING_PORT = 443

TELEGRAM_PING_INTERVAL = 30

TELEGRAM_PING_TIMEOUT = 5.0

TELEGRAM_PING_LOCK = threading.Lock()

TELEGRAM_PING = {"ms": None, "checked_at": 0}

IGNORED_CLIENT_RETENTION_SECONDS = 30 * 24 * 60 * 60

def invalidate_stats_cache():
    with STATS_CACHE_LOCK:
        STATS_CACHE["payload"] = None
        STATS_CACHE["ts"] = 0.0

def telegram_ping_snapshot():
    with TELEGRAM_PING_LOCK:
        return {
            "ms": TELEGRAM_PING.get("ms"),
            "checked_at": safe_int(TELEGRAM_PING.get("checked_at"), 0),
        }

TELEGRAM_CONNECT_STAGGER = 0.25

TELEGRAM_MAX_ADDRESSES = 8

TELEGRAM_DNS_RESOLVE_LOCK = threading.Lock()

def _order_telegram_addresses(addresses):
    """Interleave IPv4 and IPv6 destinations, preferring the known fast IPv4 path."""
    by_family = {socket.AF_INET: [], socket.AF_INET6: []}
    seen = set()
    for item in addresses:
        family, socktype, proto, canonname, sockaddr = item
        if family not in by_family:
            continue
        key = (family, socktype, proto, sockaddr)
        if key in seen:
            continue
        seen.add(key)
        by_family[family].append(item)
    ordered = []
    for index in range(max(len(by_family[socket.AF_INET]), len(by_family[socket.AF_INET6]))):
        if index < len(by_family[socket.AF_INET]):
            ordered.append(by_family[socket.AF_INET][index])
        if index < len(by_family[socket.AF_INET6]):
            ordered.append(by_family[socket.AF_INET6][index])
    return ordered[:TELEGRAM_MAX_ADDRESSES]

def _resolve_telegram_addresses(deadline):
    """Resolve in a daemon thread so DNS is covered by the overall ping deadline."""
    remaining = deadline - time.perf_counter()
    if remaining <= 0 or not TELEGRAM_DNS_RESOLVE_LOCK.acquire(blocking=False):
        return []
    result = queue.Queue(maxsize=1)

    def resolve():
        try:
            try:
                addresses = socket.getaddrinfo(
                    TELEGRAM_PING_HOST,
                    TELEGRAM_PING_PORT,
                    family=socket.AF_UNSPEC,
                    type=socket.SOCK_STREAM,
                    proto=socket.IPPROTO_TCP,
                )
            except Exception:
                addresses = []
            result.put_nowait(addresses)
        finally:
            TELEGRAM_DNS_RESOLVE_LOCK.release()

    worker = threading.Thread(target=resolve, daemon=True, name="telegram-ping-dns")
    try:
        worker.start()
        addresses = result.get(timeout=max(0.0, deadline - time.perf_counter()))
    except (queue.Empty, RuntimeError):
        if not worker.is_alive():
            try:
                TELEGRAM_DNS_RESOLVE_LOCK.release()
            except RuntimeError:
                pass
        return []
    return _order_telegram_addresses(addresses)

def _happy_eyeballs_tcp_connect(addresses, deadline):
    """Return on the first successful TCP connect, with one shared time budget."""
    selector = selectors.DefaultSelector()
    pending = set()
    index = 0
    next_start = time.perf_counter()
    in_progress = {
        errno.EINPROGRESS,
        errno.EWOULDBLOCK,
        errno.EALREADY,
        errno.EINTR,
        errno.EAGAIN,
    }
    try:
        while index < len(addresses) or pending:
            now = time.perf_counter()
            remaining = deadline - now
            if remaining <= 0:
                break

            if index < len(addresses) and (not pending or now >= next_start):
                family, socktype, proto, _canonname, sockaddr = addresses[index]
                index += 1
                connection = socket.socket(family, socktype, proto)
                connection.setblocking(False)
                try:
                    error = connection.connect_ex(sockaddr)
                except OSError:
                    connection.close()
                    if not pending:
                        next_start = time.perf_counter()
                    continue
                if error in (0, errno.EISCONN):
                    connection.close()
                    return True
                if error not in in_progress:
                    connection.close()
                    if not pending:
                        next_start = time.perf_counter()
                    continue
                try:
                    selector.register(connection, selectors.EVENT_WRITE)
                except (OSError, ValueError):
                    connection.close()
                    if not pending:
                        next_start = time.perf_counter()
                    continue
                pending.add(connection)
                next_start = time.perf_counter() + TELEGRAM_CONNECT_STAGGER
                continue

            wait_for = remaining
            if index < len(addresses) and pending:
                wait_for = min(wait_for, max(0.0, next_start - now))
            for key, _events in selector.select(wait_for):
                connection = key.fileobj
                try:
                    selector.unregister(connection)
                except (KeyError, ValueError):
                    pass
                pending.discard(connection)
                try:
                    error = connection.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                except OSError:
                    error = errno.EIO
                connection.close()
                if error == 0:
                    return True
                if not pending:
                    next_start = time.perf_counter()
        return False
    finally:
        for connection in pending:
            try:
                selector.unregister(connection)
            except (KeyError, ValueError):
                pass
            connection.close()
        selector.close()

def measure_telegram_ping():
    started = time.perf_counter()
    deadline = started + TELEGRAM_PING_TIMEOUT
    latency = None
    try:
        addresses = _resolve_telegram_addresses(deadline)
        if addresses and _happy_eyeballs_tcp_connect(addresses, deadline):
            latency = max(1, int(round((time.perf_counter() - started) * 1000)))
    except Exception:
        latency = None
    with TELEGRAM_PING_LOCK:
        TELEGRAM_PING["ms"] = latency
        TELEGRAM_PING["checked_at"] = int(time.time())
    return latency

def telegram_ping_loop():
    while True:
        measure_telegram_ping()
        time.sleep(TELEGRAM_PING_INTERVAL)

def refresh_geo_cache(ips):
    if not ips or not connect_analytics_settings()["geoLookupEnabled"]:
        return
    now = int(time.time())
    lookup = []
    for ip in dict.fromkeys(ips):
        try:
            addr = ipaddress.ip_address(ip)
            if not addr.is_global:
                continue
        except ValueError:
            continue
        with db() as conn:
            row = conn.execute(
                """SELECT COALESCE(geo,'') geo, geo_lat, geo_lon, COALESCE(geo_ts,0) geo_ts,
                          COALESCE(provider,'') provider, COALESCE(provider_ts,0) provider_ts
                   FROM seen_ips WHERE ip=?""",
                (ip,),
            ).fetchone()
        geo = row["geo"] if row else ""
        lat = row["geo_lat"] if row else None
        lon = row["geo_lon"] if row else None
        try:
            geo_ts = int(row["geo_ts"] if row else 0)
            provider_ts = int(row["provider_ts"] if row else 0)
        except Exception:
            geo_ts = provider_ts = 0
        provider_missing = not row or not row["provider"]
        missing_coords = bool(geo and geo != "—" and (lat is None or lon is None))
        geo_ttl = 3600 if not geo or geo == "—" else 604800
        if missing_coords or now - geo_ts > geo_ttl or (provider_missing and now - provider_ts >= 3600):
            lookup.append(ip)
    attempted = lookup[:25]
    if not attempted:
        return

    updates = {}
    failed_lookups = 0
    failure_type = ""
    for ip in attempted:
        try:
            item = fetch_ipinfo_geo(ip)
        except Exception as exc:
            failed_lookups += 1
            failure_type = type(exc).__name__
            item = None
        if item and (item["geo"] != "—" or item["lat"] is not None or item.get("provider")):
            updates[ip] = item

    if failed_lookups:
        logger.warning(
            "GeoIP lookup failed for %d address(es) (%s)",
            failed_lookups,
            failure_type,
        )

    with db() as conn:
        for ip in attempted:
            item = updates.get(ip)
            if not item:
                conn.execute(
                    """UPDATE seen_ips
                       SET provider_ts=?,
                           geo_ts=CASE WHEN COALESCE(geo,'') IN ('','—') THEN ? ELSE geo_ts END
                       WHERE ip=?""",
                    (now, now, ip),
                )
                continue
            conn.execute(
                """
                INSERT INTO seen_ips(ip,geo,geo_lat,geo_lon,geo_ts,provider,provider_ts)
                VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(ip) DO UPDATE SET
                    geo=CASE WHEN excluded.geo NOT IN ('','—') THEN excluded.geo ELSE seen_ips.geo END,
                    geo_lat=COALESCE(excluded.geo_lat,seen_ips.geo_lat),
                    geo_lon=COALESCE(excluded.geo_lon,seen_ips.geo_lon),
                    geo_ts=CASE WHEN excluded.geo NOT IN ('','—') OR excluded.geo_lat IS NOT NULL OR excluded.geo_lon IS NOT NULL
                                THEN excluded.geo_ts ELSE seen_ips.geo_ts END,
                    provider=CASE WHEN excluded.provider<>'' THEN excluded.provider ELSE seen_ips.provider END,
                    provider_ts=excluded.provider_ts
                """,
                (ip, item.get("geo", "—"), item.get("lat"), item.get("lon"), now,
                 item.get("provider", ""), now),
            )

def schedule_geo_refresh(ips):
    global GEO_REFRESH_LAST
    ips = list(dict.fromkeys(ips or []))
    now = int(time.time())
    with db() as conn:
        missing_provider_rows = conn.execute(
            """SELECT ip FROM seen_ips
               WHERE COALESCE(provider,'')='' AND COALESCE(provider_ts,0)<=?
               ORDER BY COALESCE(provider_ts,0), ip LIMIT 25""",
            (now - 3600,),
        ).fetchall()
    ips.extend(row["ip"] for row in missing_provider_rows if row["ip"] not in ips)
    if not ips:
        return
    if now - GEO_REFRESH_LAST < GEO_REFRESH_INTERVAL:
        return
    if not GEO_REFRESH_LOCK.acquire(blocking=False):
        return
    GEO_REFRESH_LAST = now

    def worker():
        try:
            refresh_geo_cache(ips)
        except Exception:
            logger.exception("Background GeoIP cache refresh failed")
        finally:
            GEO_REFRESH_LOCK.release()

    threading.Thread(target=worker, daemon=True).start()

def stats_payload():
    env = load_env()
    payload_ts = int(time.time())
    marketing = connection_marketing_stats()
    (
        active_by_user,
        recent_by_user,
        connection_counts,
        user_octets,
        metrics,
        process_generation,
    ) = stable_telemt_runtime_snapshot()
    service_uptime = uptime_seconds(process_generation)
    proxy_running, proxy_health = proxy_container_state()
    users = read_users(include_disabled=True)
    ignored_pairs = ignored_client_pairs()
    visible_active_ips = {
        ip
        for proxy, ips in active_by_user.items()
        for ip in ips
        if (proxy, ip) not in ignored_pairs
    }
    all_active_ips = sorted(visible_active_ips)
    visible_recent_ips = {
        ip
        for proxy, ips in recent_by_user.items()
        for ip in ips
        if (proxy, ip) not in ignored_pairs
    }
    all_known_ips = sorted(visible_recent_ips | set(all_active_ips))
    update_seen(all_known_ips)
    schedule_geo_refresh(all_known_ips)
    update_proxy_client_sessions(
        active_by_user,
        recent_by_user,
        user_octets,
        process_generation,
    )
    purge_zero_traffic_clients(payload_ts)
    ignored_pairs = ignored_client_pairs()
    all_active_ips = sorted(
        {
            ip
            for proxy, ips in active_by_user.items()
            for ip in ips
            if (proxy, ip) not in ignored_pairs
        }
    )
    active_client_pairs = [
        {"proxy": proxy, "ip": ip}
        for proxy in sorted(active_by_user)
        for ip in sorted(active_by_user[proxy])
        if (proxy, ip) not in ignored_pairs
    ]
    current_users = len(all_active_ips)
    current_connections = sum(safe_int(value, 0) for value in connection_counts.values()) or current_users
    previous_max = int(stat_get("max_connections", "0") or 0)
    if current_connections > previous_max:
        previous_max = current_connections
        stat_set("max_connections", previous_max)
    traffic = collect_traffic(metrics, process_generation)
    traffic_by_proxy = proxy_traffic_totals()
    visible_proxy_names = {user["username"] for user in users}
    persistent_traffic = {
        period: sum(
            safe_int(traffic_by_proxy.get(username, {}).get(period), 0)
            for username in visible_proxy_names
        )
        for period in ("total", "day", "week", "month")
    }
    for period, value in persistent_traffic.items():
        traffic[period] = max(safe_int(traffic.get(period), 0), safe_int(value, 0))
    connect_url = public_connect_url(env)
    primary_name = primary_username()
    client_rows, client_summary = proxy_client_rows(active_by_user)
    telegram_ping = telegram_ping_snapshot()
    proxies = []
    for user in users:
        username = user["username"]
        clients = client_rows.get(username, [])
        counts = client_summary["byProxy"].get(username, {})
        user_traffic = traffic_by_proxy.get(username, {})
        user_total_traffic = safe_int(user_traffic.get("total"), 0)
        user_day_traffic = safe_int(user_traffic.get("day"), 0)
        proxies.append({
            "username": username,
            "note": user.get("note") or "",
            "enabled": bool(user.get("enabled")),
            "accessMode": user.get("access_mode") if user.get("access_mode") in ("block", "allow") else "block",
            "primary": username == primary_name,
            "connectUrl": connect_url if username == primary_name else "",
            "displayUrl": display_connect_url(env.get("SERVER_IP", ""), env.get("PROXY_PORT", ""), build_fake_secret(user["secret"], env.get("FAKE_DOMAIN") or env.get("SERVER_IP") or "")),
            "tgUrl": direct_tg_url(env.get("SERVER_IP", ""), env.get("PROXY_PORT", ""), build_fake_secret(user["secret"], env.get("FAKE_DOMAIN") or env.get("SERVER_IP") or "")),
            "online": safe_int(counts.get("online"), 0),
            "connections": safe_int(connection_counts.get(username), safe_int(counts.get("online"), 0)),
            "clientCount": safe_int(counts.get("total"), 0),
            "blockedCount": safe_int(counts.get("blocked"), 0),
            "favoriteClientCount": safe_int(counts.get("favorites"), 0),
            "favoriteOnlineCount": safe_int(counts.get("favoriteOnline"), 0),
            "regularClientCount": safe_int(counts.get("regular"), 0),
            "regularOnlineCount": safe_int(counts.get("regularOnline"), 0),
            "totalTraffic": user_total_traffic,
            "totalTrafficHuman": fmt_bytes(user_total_traffic),
            "dayTraffic": user_day_traffic,
            "dayTrafficHuman": fmt_bytes(user_day_traffic),
            "uptime": fmt_uptime(service_uptime),
            "uptimeSeconds": service_uptime,
            "clients": clients,
        })
    return {
        "ts": payload_ts,
        "telemtDataStatus": telemt_data_status_snapshot(),
        "running": proxy_running,
        "proxyHealth": proxy_health,
        "domain": env.get("SERVER_IP", ""),
        "proxyPort": env.get("PROXY_PORT", ""),
        "fakeTls": env.get("FAKE_DOMAIN", ""),
        "name": env.get("PROXY_NAME") or "MTProto Proxy",
        "logoUrl": env.get("PROXY_LOGO_URL", ""),
        "connectUrl": connect_url,
        "connectProfileName": marketing["profileName"],
        "connectProfileStartedAt": marketing["profileStartedAt"],
        "connectProfileUniqueVisitors": marketing["profileUniqueVisitors"],
        "connectProfileViews": marketing["profileViews"],
        "connectUniqueVisitors": marketing["globalUniqueVisitors"],
        "connectTotalViews": marketing["globalViews"],
        "connectGlobalStartedAt": marketing["globalStartedAt"],
        "connectGlobalPeriodSeconds": marketing["globalPeriodSeconds"],
        "connectGlobalPeriodDays": marketing["globalPeriodDays"],
        "connectProfileRemainingSeconds": marketing["remainingSeconds"],
        "connectProfileRemainingDays": marketing["remainingDays"],
        "telegramUrl": "tg://proxy?server={}&port={}&secret={}".format(
            env.get("SERVER_IP", ""),
            env.get("PROXY_PORT", ""),
            env.get("PROXY_SECRET", ""),
        ),
        "active": current_users,
        "activeClients": active_client_pairs,
        **client_summary,
        "activeConnections": current_connections,
        "max": previous_max,
        "trafficRx": traffic["rx"],
        "trafficTx": traffic["tx"],
        "trafficTotal": traffic["total"],
        "trafficDay": traffic["day"],
        "trafficWeek": traffic["week"],
        "trafficMonth": traffic["month"],
        "trafficRxHuman": fmt_bytes(traffic["rx"]),
        "trafficTxHuman": fmt_bytes(traffic["tx"]),
        "trafficTotalHuman": fmt_bytes(traffic["total"]),
        "trafficDayHuman": fmt_bytes(traffic["day"]),
        "trafficWeekHuman": fmt_bytes(traffic["week"]),
        "trafficMonthHuman": fmt_bytes(traffic["month"]),
        "uptime": fmt_uptime(service_uptime),
        "uptimeSeconds": service_uptime,
        "telegramPingMs": telegram_ping["ms"],
        "telegramPingCheckedAt": telegram_ping["checked_at"],
        "proxies": proxies,
    }

def stats_payload_cached(force=False):
    now = time.time()
    with STATS_CACHE_LOCK:
        payload = STATS_CACHE.get("payload")
        ts = float(STATS_CACHE.get("ts") or 0)
        if payload is not None and not force and now - ts < STATS_CACHE_TTL:
            return payload
    if not STATS_BUILD_LOCK.acquire(blocking=False):
        with STATS_CACHE_LOCK:
            payload = STATS_CACHE.get("payload")
            if payload is not None:
                return payload
        with STATS_BUILD_LOCK:
            pass
        with STATS_CACHE_LOCK:
            payload = STATS_CACHE.get("payload")
            if payload is not None:
                return payload
        return stats_payload_cached(force=True)
    try:
        payload = stats_payload()
        with STATS_CACHE_LOCK:
            STATS_CACHE["payload"] = payload
            STATS_CACHE["ts"] = time.time()
        return payload
    finally:
        STATS_BUILD_LOCK.release()


def stats_live_payload():
    """Refresh readiness and online counters without rebuilding history and charts."""
    cached = stats_payload_cached()
    active_by_user, _recent_by_user, connection_counts, _user_octets = telemt_runtime_snapshot()
    ignored_pairs = ignored_client_pairs()
    active_pairs = {
        (str(proxy), str(ip))
        for proxy, ips in active_by_user.items()
        for ip in ips
        if (str(proxy), str(ip)) not in ignored_pairs
    }
    active_ips = {ip for _proxy, ip in active_pairs}
    connections = sum(safe_int(value, 0) for value in connection_counts.values()) or len(active_ips)
    maximum = max(safe_int(cached.get("max"), 0), connections)
    if maximum > safe_int(cached.get("max"), 0):
        stat_set("max_connections", maximum)

    with db() as conn:
        favorite_pairs = {
            (row["proxy"], row["ip"])
            for row in conn.execute(
                """
                SELECT pc.proxy, pc.ip
                FROM proxy_clients pc
                LEFT JOIN seen_ips si ON si.ip=pc.ip
                WHERE MAX(COALESCE(pc.favorite,0),COALESCE(si.favorite,0))>0
                """
            ).fetchall()
        }

    running, health = proxy_container_state()
    proxies = []
    for cached_proxy in cached.get("proxies", []):
        proxy = dict(cached_proxy)
        username = str(proxy.get("username") or "")
        proxy_pairs = {pair for pair in active_pairs if pair[0] == username}
        online_ips = {ip for _name, ip in proxy_pairs}
        favorite_online = sum((username, ip) in favorite_pairs for ip in online_ips)
        proxy["online"] = len(proxy_pairs)
        proxy["connections"] = safe_int(connection_counts.get(username), len(proxy_pairs))
        proxy["favoriteOnlineCount"] = favorite_online
        proxy["regularOnlineCount"] = max(0, len(proxy_pairs) - favorite_online)
        proxy["clients"] = [
            {**client, "online": (username, str(client.get("ip") or "")) in active_pairs}
            for client in cached_proxy.get("clients", [])
        ]
        proxies.append(proxy)

    return {
        **cached,
        "ts": int(time.time()),
        "running": running,
        "proxyHealth": health,
        "telemtDataStatus": telemt_data_status_snapshot(),
        "active": len(active_ips),
        "activeClients": [{"proxy": proxy, "ip": ip} for proxy, ip in sorted(active_pairs)],
        "activeConnections": connections,
        "max": maximum,
        "proxies": proxies,
    }
