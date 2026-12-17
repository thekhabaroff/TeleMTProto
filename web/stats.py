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
import secrets
from series import record_sample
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
    stored_telemt_metric_totals,
    proxy_stat_key,
    pause_state,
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

def _format_client_traffic(item):
    for field in ("dayTraffic", "weekTraffic", "monthTraffic", "totalTraffic"):
        item[field + "Human"] = fmt_bytes(item[field])
    return item


def proxy_client_rows(active_by_user):
    """Keep summary counters global, but materialize only the preview per proxy."""
    from history import prepare_history
    starts = [int(dt.datetime.combine(dt.date.today()-dt.timedelta(days=d), dt.time.min).timestamp())
              for d in (0, 6, 29)]
    previews, by_proxy = {}, {}
    with db() as conn:
        prepare_history(conn, ((p, ip) for p, ips in active_by_user.items() for ip in ips))
        summary = dict(conn.execute("""
            SELECT COUNT(*) uniqueClientIps, COALESCE(SUM(fav),0) favoriteClientIps,
                   COALESCE(SUM(ban),0) blockedClientIps,
                   COUNT(CASE WHEN active OR seen>=? THEN 1 END) uniqueOnlineToday,
                   COUNT(CASE WHEN active OR seen>=? THEN 1 END) uniqueOnlineWeek,
                   COUNT(CASE WHEN active OR seen>=? THEN 1 END) uniqueOnlineMonth
            FROM (SELECT ip, MAX(favorite) fav, MAX(blocked) ban, MAX(online) active,
                         MAX(lastSeen) seen FROM history_rows GROUP BY ip)
        """, starts).fetchone())
        for row in conn.execute("""
            SELECT proxy, COUNT(*) total, SUM(online) online, SUM(blocked) blocked,
                   SUM(favorite) favorites, SUM(favorite AND online) favoriteOnline,
                   SUM(NOT favorite) regular, SUM(NOT favorite AND online) regularOnline
            FROM history_rows GROUP BY proxy
        """):
            proxy = row["proxy"]
            by_proxy[proxy] = dict(row)
            previews[proxy] = [_format_client_traffic(dict(r)) for r in conn.execute(
                "SELECT * FROM history_rows WHERE proxy=? ORDER BY online DESC,lastSeen DESC,ip LIMIT 100", (proxy,))]
    summary["byProxy"] = by_proxy
    return previews, summary


def proxy_client_page(proxy, group="regular", page=1, filters=None):
    from history import query_history
    proxy = str(proxy or "").strip()
    if not proxy:
        raise ValueError("Не указан прокси")
    group = "favorite" if group == "favorite" else "regular"
    filters = {**(filters or {}), "proxy": proxy, "group": group}
    result = query_history(filters, filters.get("sort"), page, filters.get("snapshotId"))
    selected = result["items"]
    for item in selected:
        item["totalTime"] = fmt_duration(item["totalSeconds"])
        _format_client_traffic(item)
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
    return result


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

STATS_BACKGROUND_INTERVAL = 5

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
    if not connect_analytics_settings()["geoLookupEnabled"]:
        return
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
    stale = active_by_user is None
    if stale:
        stat_set("users_gap", "1")
        active_by_user, connection_counts, sampled_at = STATS_CACHE.get("good", ({}, {}, None))
        recent_by_user = {}
    else:
        sampled_at = payload_ts
        STATS_CACHE["good"] = (active_by_user, connection_counts, sampled_at)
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
    if not stale:
        update_seen(all_known_ips)
        schedule_geo_refresh(all_known_ips)
        update_proxy_client_sessions(
            active_by_user, recent_by_user, user_octets, process_generation,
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
    if stale:
        with db() as conn:
            record_sample(conn, None, None, payload_ts)
    traffic = collect_traffic(metrics, process_generation) if metrics is not None else stored_telemt_metric_totals()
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
        if traffic_by_proxy:
            traffic[period] = value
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
        unassigned_traffic = safe_int(stat_get("proxy_traffic_pending_" + proxy_stat_key(username)), 0)
        proxies.append({
            "username": username,
            "note": user.get("note") or "",
            "enabled": bool(user.get("enabled")),
            "accessMode": user.get("access_mode") if user.get("access_mode") in ("block", "allow") else "block",
            "primary": username == primary_name,
            "connectUrl": connect_url if username == primary_name else "",
            "online": safe_int(counts.get("online"), 0),
            "connections": safe_int(connection_counts.get(username), safe_int(counts.get("online"), 0)),
            "clientCount": safe_int(counts.get("total"), 0),
            "blockedCount": safe_int(counts.get("blocked"), 0),
            "favoriteClientCount": safe_int(counts.get("favorites"), 0),
            "favoriteOnlineCount": safe_int(counts.get("favoriteOnline"), 0),
            "regularClientCount": safe_int(counts.get("regular"), 0),
            "regularOnlineCount": safe_int(counts.get("regularOnline"), 0),
            "unassignedTraffic": unassigned_traffic,
            "unassignedTrafficHuman": fmt_bytes(unassigned_traffic),
            "totalTraffic": user_total_traffic,
            "totalTrafficHuman": fmt_bytes(user_total_traffic),
            "dayTraffic": user_day_traffic,
            "dayTrafficHuman": fmt_bytes(user_day_traffic),
            "uptime": fmt_uptime(service_uptime),
            "uptimeSeconds": service_uptime,
            "clients": clients,
        })
    from diagnostics import readiness_probe
    sources = telemt_data_status_snapshot()
    return {
        "ts": payload_ts,
        "snapshotId": secrets.token_hex(12),
        "sampledAt": sampled_at,
        "usersState": sources["sources"]["users"]["state"],
        "metricsState": sources["sources"]["metrics"]["state"],
        "stale": stale,
        "online": current_users if sampled_at else None,
        "activePairs": len(active_client_pairs),
        "trafficPerIpEstimated": True,
        "telemtDataStatus": sources,
        **pause_state(),
        **readiness_probe(payload_ts),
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
        "active": current_users if sampled_at else None,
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


def current_snapshot() -> dict:
    """Readers share the last collector result, including stale data."""
    with STATS_CACHE_LOCK:
        cached = STATS_CACHE.get("payload")
    return cached if cached is not None else stats_payload_cached()


def stats_live_payload():
    return current_snapshot()
