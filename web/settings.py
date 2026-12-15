"""Panel configuration, user, and connection profile operations."""
import html
import ipaddress
import json
import math
import re
import secrets
import socket
import time
import mtproto_control
import urllib.error
import urllib.parse
import urllib.request
from auth import (
    SESSION_COOKIE,
    active_session_count,
    hash_password,
    panel_access_cookie_header,
    panel_access_url,
    panel_cookie_token,
)
from config import (
    BASE_DIR,
    DB_FILE,
    ENV_FILE,
    load_env,
    run_cmd,
    safe_int,
    valid_raw_secret,
    validate_username,
    write_env,
)
from database import (
    BOT_CLEANUP_DEFAULT_MINUTES,
    BOT_CLEANUP_MAX_MINUTES,
    BOT_CLEANUP_MIN_MINUTES,
    bot_cleanup_settings,
    connection_profile_name,
    connect_analytics_settings,
    db,
    init_db,
    primary_user,
    primary_username,
    read_users,
    reset_connection_profile_views,
    start_connection_profile_run,
    stat_get,
    stat_set,
)
from stats import (
    ignored_client_pairs,
    invalidate_stats_cache,
    purge_zero_traffic_clients,
    refresh_geo_cache,
    stats_payload_cached,
    update_seen,
)
from telemt import (
    access_rules_snapshot,
    apply_access_rules,
    build_fake_secret,
    docker_running,
    entry_matches_ip,
    proxy_allowed_map,
    proxy_container_state,
    public_connect_url,
    restore_access_rules_snapshot,
    start_proxy,
    stop_proxy,
    telemt_runtime_snapshot,
    traffic_stamps,
    user_payload,
    write_telemt_config,
)

def set_primary_user(username):
    username = validate_username(username)
    if not username:
        return False, "Некорректное название прокси"
    with db() as conn:
        row = conn.execute("SELECT 1 FROM mt_users WHERE username=? AND enabled=1", (username,)).fetchone()
    if not row:
        return False, "Основным может быть только включённый прокси"
    stat_set("primary_user", username)
    if not apply_runtime_config(update_nginx=True, manage_proxy=False):
        return False, "Не удалось применить конфигурацию Caddy"
    return True, ""

def apply_runtime_config(update_nginx=False, env=None, manage_proxy=True, recreate_proxy=False):
    if env is None:
        env = load_env()
    users = read_users(include_disabled=True)
    if not users:
        init_db()
        users = read_users(include_disabled=True)
    user = primary_user()
    existing_compose = BASE_DIR / "compose.yaml"
    if not env.get("TELEMT_DATA_VOLUME") and existing_compose.is_file() and not existing_compose.is_symlink():
        existing_text = existing_compose.read_text(encoding="utf-8")
        existing_volume = re.search(
            r"(?m)^\s+name:\s*(?:\$\{TELEMT_DATA_VOLUME:-([A-Za-z0-9_.-]+)\}|([A-Za-z0-9_.-]+))\s*$",
            existing_text,
        )
        if existing_volume:
            env["TELEMT_DATA_VOLUME"] = existing_volume.group(1) or existing_volume.group(2)
    env.setdefault("TELEMT_DATA_VOLUME", "mtproto-telemt-data")
    env["TELEMT_SECRET"] = user["secret"]
    env["PROXY_SECRET"] = build_fake_secret(user["secret"], env.get("FAKE_DOMAIN") or env.get("SERVER_IP") or "")
    env.setdefault("TELEMT_IMAGE_TAG", "latest")
    env.setdefault("WEB_PROXY_MODE", "caddy")
    env.setdefault("MTPROTO_MASK_HOST", "127.0.0.1")
    env.setdefault("MTPROTO_MASK_PORT", "18443")
    env.setdefault("PANEL_PORT", "9088")
    env.setdefault("PANEL_BIND_ADDRESS", "127.0.0.1")
    try:
        if ENV_FILE.exists() or (BASE_DIR / "telemt" / "config.toml").exists() or DB_FILE.exists():
            mtproto_control.backup_state("config-change", keep=20)
    except Exception as exc:
        return False
    write_env(env)
    if env.get("SERVER_IP") and env.get("PROXY_SECRET") and env.get("PROXY_PORT"):
        mtproto_control.render_connect_page()
    # Caddy uses the tracked Caddyfile template; runtime secrets are passed through Compose environment.
    if users:
        write_telemt_config(env)
    if users and manage_proxy and (BASE_DIR / "compose.yaml").exists():
        ok, _detail = start_proxy(recreate=recreate_proxy, apply_rules=False)
        if not ok:
            return False
    apply_access_rules()
    # Caddy owns the mask site and ACME certificate lifecycle.
    return True

def set_bot_cleanup_settings(data):
    enabled_raw = data.get("enabled", False)
    enabled = enabled_raw if isinstance(enabled_raw, bool) else str(enabled_raw).lower() in ("1", "true", "yes", "on")
    minutes = safe_int(data.get("minutes"), BOT_CLEANUP_DEFAULT_MINUTES)
    if minutes < BOT_CLEANUP_MIN_MINUTES or minutes > BOT_CLEANUP_MAX_MINUTES:
        return False, "Периодичность должна быть от 1 до 10 минут", None
    previous_enabled, _ = bot_cleanup_settings()
    now = int(time.time())
    with db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO stats(key,value) VALUES('bot_cleanup_enabled',?)",
            ("1" if enabled else "0",),
        )
        conn.execute(
            "INSERT OR REPLACE INTO stats(key,value) VALUES('bot_cleanup_minutes',?)",
            (str(minutes),),
        )
        if enabled and not previous_enabled:
            conn.execute("DELETE FROM ignored_clients")
            conn.execute(
                "UPDATE proxy_clients SET zero_since=? WHERE COALESCE(traffic_bytes,0)=0",
                (now,),
            )
        elif not enabled:
            conn.execute("DELETE FROM ignored_clients")
            conn.execute("UPDATE proxy_clients SET zero_since=0 WHERE COALESCE(traffic_bytes,0)=0")
    invalidate_stats_cache()
    return True, "", {"enabled": enabled, "minutes": minutes}

def access_payload(page=1, group="all"):
    cleanup_enabled, cleanup_minutes = bot_cleanup_settings()
    stats_snapshot = stats_payload_cached()
    purge_zero_traffic_clients()
    day_stamp, _, _ = traffic_stamps()
    if "activeClients" in stats_snapshot:
        active_pairs = {
            (str(item.get("proxy") or ""), str(item.get("ip") or ""))
            for item in stats_snapshot.get("activeClients", [])
            if isinstance(item, dict)
        }
        active_pairs = {(proxy, ip) for proxy, ip in active_pairs if proxy and ip}
    else:
        active_by_user, _recent_by_user, _connection_counts, _user_octets = telemt_runtime_snapshot()
        active_pairs = {(proxy, ip) for proxy, ips in active_by_user.items() for ip in ips}
    ignored_pairs = ignored_client_pairs()
    online_pairs = active_pairs - ignored_pairs
    online_ips = sorted({ip for _proxy, ip in online_pairs})
    update_seen(online_ips)
    refresh_geo_cache(online_ips)
    with db() as conn:
        block_entries = conn.execute(
            "SELECT entry, 'block' mode, COALESCE(note,'') note, blocked_at, '' proxy, 'Все прокси' proxy_name FROM blocked WHERE mode='block' ORDER BY blocked_at DESC"
        ).fetchall()
        allow_entries = conn.execute(
            """
            SELECT pa.entry, 'allow' mode, COALESCE(pa.note,'') note,
                   pa.allowed_at blocked_at, pa.proxy,
                   pa.proxy proxy_name
            FROM proxy_allowed pa
            ORDER BY pa.allowed_at DESC, pa.proxy, pa.entry
            """
        ).fetchall()
        history_counts = conn.execute(
            """
            SELECT COUNT(*) total,
                   COALESCE(SUM(CASE
                       WHEN MAX(COALESCE(pc.favorite,0), COALESCE(s.favorite,0))>0 THEN 1
                       ELSE 0
                   END),0) favorites
            FROM proxy_clients pc LEFT JOIN seen_ips s ON s.ip=pc.ip
            """
        ).fetchone()
        zero_traffic_count = conn.execute(
            "SELECT COUNT(*) FROM proxy_clients WHERE COALESCE(traffic_bytes,0)=0"
        ).fetchone()[0]
        history_group = "favorite" if group == "favorite" else "all"
        history_total = safe_int(history_counts["favorites"], 0) if history_group == "favorite" else safe_int(history_counts["total"], 0)
        page_size = 100
        page_count = max(1, math.ceil(history_total / page_size))
        page = min(page_count, max(1, safe_int(page, 1)))
        favorite_filter = "WHERE MAX(COALESCE(pc.favorite,0), COALESCE(s.favorite,0))>0" if history_group == "favorite" else ""
        history = conn.execute(
            """
            SELECT pc.proxy, pc.proxy proxy_name,
                   pc.ip, COALESCE(NULLIF(s.geo,''),'—') geo,
                   COALESCE(NULLIF(s.provider,''),'—') provider,
                   s.geo_lat, s.geo_lon, pc.first_seen, pc.last_seen,
                   COALESCE(pc.active_since,0) active_since,
                   COALESCE(pc.total_seconds,0) total_seconds,
                   COALESCE(pc.traffic_bytes,0) total_traffic,
                   COALESCE(pc.traffic_day_bytes,0) day_traffic,
                   COALESCE(pc.traffic_day_stamp,'') day_traffic_stamp,
                   MAX(COALESCE(pc.favorite,0), COALESCE(s.favorite,0)) favorite
            FROM proxy_clients pc
            LEFT JOIN seen_ips s ON s.ip=pc.ip
            """ + favorite_filter + """
            ORDER BY favorite DESC, pc.last_seen DESC, pc.proxy, pc.ip
            LIMIT ? OFFSET ?
            """,
            (page_size, (page - 1) * page_size),
        ).fetchall()
    block_set = {row["entry"] for row in block_entries}
    allowed_by_proxy = proxy_allowed_map()
    return {
        "mode": "proxy",
        "online": len(online_pairs),
        "blocked": len(block_entries),
        "allowed": len(allow_entries),
        "botCleanupEnabled": cleanup_enabled,
        "botCleanupMinutes": cleanup_minutes,
        "botCleanupCandidateCount": safe_int(zero_traffic_count, 0),
        "historyTotal": safe_int(history_counts["total"], 0),
        "favoriteHistoryTotal": safe_int(history_counts["favorites"], 0),
        "favoriteOnline": sum(safe_int(proxy.get("favoriteOnlineCount"), 0) for proxy in stats_snapshot.get("proxies", [])),
        "regularOnline": sum(safe_int(proxy.get("regularOnlineCount"), 0) for proxy in stats_snapshot.get("proxies", [])),
        "historyPage": page,
        "historyPages": page_count,
        "historyPageSize": page_size,
        "historyGroup": history_group,
        "historyVisibleTotal": history_total,
        "entries": [],
        "blockedEntries": [dict(row) for row in block_entries],
        "allowedEntries": [dict(row) for row in allow_entries],
        "history": [
            {
                "proxy": row["proxy"],
                "proxyName": row["proxy_name"],
                "ip": row["ip"],
                "geo": row["geo"],
                "provider": row["provider"],
                "lat": row["geo_lat"],
                "lon": row["geo_lon"],
                "firstSeen": row["first_seen"],
                "lastSeen": row["last_seen"],
                "activeSince": row["active_since"],
                "totalSeconds": row["total_seconds"],
                "totalTraffic": row["total_traffic"],
                "dayTraffic": row["day_traffic"] if row["day_traffic_stamp"] == day_stamp else 0,
                "online": (row["proxy"], row["ip"]) in online_pairs,
                "blocked": entry_matches_ip(row["ip"], block_set),
                "allowed": entry_matches_ip(row["ip"], allowed_by_proxy.get(row["proxy"], set())),
                "favorite": bool(row["favorite"]),
            }
            for row in history
        ],
    }

PAGE_LAYOUT_OBJECTS = (
    "ad",
    "logo",
    "telegramLogo",
    "serviceLogo",
    "title",
    "animation",
    "connectLabel",
    "button",
    "discord",
    "telegramLink",
)

CONNECT_PAGE_THEMES = (
    "standard",
    "lagoon",
    "deepblue",
    "violet",
    "emerald",
    "amber",
    "rose",
    "red",
    "purple",
)

def sanitize_page_layout(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:
            value = {}
    if not isinstance(value, dict):
        value = {}
    try:
        width = max(0, min(5000, int(float(value.get("width") or 0))))
        height = max(0, min(5000, int(float(value.get("height") or 0))))
    except (TypeError, ValueError):
        width, height = 0, 0
    try:
        normal_height = max(380, min(5000, int(float(value.get("normalHeight") or height or 380))))
    except (TypeError, ValueError):
        normal_height = 380
    objects = {}
    raw_objects = value.get("objects") if isinstance(value.get("objects"), dict) else {}
    for key in PAGE_LAYOUT_OBJECTS:
        point = raw_objects.get(key)
        if not isinstance(point, dict):
            continue
        raw_x, raw_y = point.get("x"), point.get("y")
        if raw_x is None or raw_y is None:
            continue
        try:
            x_value, y_value = float(raw_x), float(raw_y)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(x_value) or not math.isfinite(y_value) or x_value == -1 or y_value == -1:
            continue
        x = round(max(-5000.0, min(5000.0, x_value)), 2)
        y = round(max(-5000.0, min(5000.0, y_value)), 2)
        try:
            scale = round(max(0.25, min(4.0, float(point.get("scale") or 1))), 3)
        except (TypeError, ValueError):
            scale = 1.0
        saved = {"x": x, "y": y, "scale": scale}
        for anchor in ("cx", "cy"):
            try:
                anchor_value = round(max(-10.0, min(10.0, float(point.get(anchor)))), 6)
            except (TypeError, ValueError):
                continue
            saved[anchor] = anchor_value
        objects[key] = saved
    content = {}
    raw_content = value.get("content") if isinstance(value.get("content"), dict) else {}
    for object_id, point in list(raw_content.items())[:500]:
        object_id = str(object_id or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,80}", object_id) or not isinstance(point, dict):
            continue
        try:
            x = round(max(-5000.0, min(5000.0, float(point.get("x") or 0))), 2)
            y = round(max(-5000.0, min(5000.0, float(point.get("y") or 0))), 2)
            item_width = round(max(0.0, min(5000.0, float(point.get("width") or 0))), 2)
            item_scale = round(max(0.1, min(8.0, float(point.get("scale") or 1))), 4)
        except (TypeError, ValueError):
            continue
        kind = "image" if point.get("type") == "image" else "text"
        saved = {"type": kind, "x": x, "y": y, "width": item_width, "scale": item_scale}
        for anchor in ("cx", "cy", "rw"):
            try:
                anchor_value = round(max(-10.0, min(10.0, float(point.get(anchor)))), 6)
            except (TypeError, ValueError):
                continue
            saved[anchor] = anchor_value
        content[object_id] = saved
    return {
        "version": 4,
        "original": False,
        "width": width,
        "height": height,
        "normalHeight": normal_height,
        "objects": objects,
        "content": content,
    }

def load_page_layout(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        value = {
            "version": 4,
            "original": False,
            "width": 1600,
            "height": 900,
            "normalHeight": 720,
            "objects": {},
            "content": {},
        }
    return sanitize_page_layout(value)

def settings_payload():
    env = load_env()
    primary_name = primary_username()
    _active_by_user, _recent_by_user, active_counts, _user_octets = telemt_runtime_snapshot()
    users = read_users(include_disabled=True)
    proxy_running, proxy_health = proxy_container_state()
    with db() as conn:
        row = conn.execute("SELECT username FROM panel_admin WHERE id=1").fetchone()
    legacy_hide_logo = str(env.get("PROXY_HIDE_LOGO", "0") or "0").lower() in ("1", "true", "yes", "on")
    has_logo_url = bool((env.get("PROXY_LOGO_URL", "") or "").strip())
    show_telegram_logo = str(env.get("PROXY_SHOW_TELEGRAM_LOGO", "") or "").lower()
    show_service_logo = str(env.get("PROXY_SHOW_SERVICE_LOGO", "") or "").lower()
    if not show_telegram_logo:
        show_telegram_logo = "1" if not legacy_hide_logo and not has_logo_url else "0"
    if not show_service_logo:
        show_service_logo = "1" if not legacy_hide_logo and has_logo_url else "0"
    analytics_settings = connect_analytics_settings()
    return {
        "domain": env.get("SERVER_IP", ""),
        "panelDomain": env.get("PANEL_DOMAIN") or env.get("SERVER_IP", ""),
        "connectDomain": env.get("CONNECT_DOMAIN") or env.get("PANEL_DOMAIN") or env.get("SERVER_IP", ""),
        "connectPublicUrl": env.get("CONNECT_PUBLIC_URL", ""),
        "port": env.get("PROXY_PORT", "8443"),
        "name": env.get("PROXY_NAME", "") or "MTProto Proxy",
        "description": env.get("PROXY_DESCRIPTION", ""),
        "logoUrl": env.get("PROXY_LOGO_URL", ""),
        "commentLogo": str(env.get("PROXY_COMMENT_LOGO", "0") or "0").lower() in ("1", "true", "yes", "on"),
        "hideTitle": str(env.get("PROXY_HIDE_TITLE", "0") or "0").lower() in ("1", "true", "yes", "on"),
        "hideLogo": str(env.get("PROXY_HIDE_LOGO", "0") or "0").lower() in ("1", "true", "yes", "on"),
        "adLabel": str(env.get("PROXY_SHOW_AD_LABEL", "0") or "0").lower() in ("1", "true", "yes", "on"),
        "hideConnectButton": str(env.get("PROXY_HIDE_CONNECT_BUTTON", "0") or "0").lower() in ("1", "true", "yes", "on"),
        "hideLoader": str(env.get("PROXY_HIDE_LOADER", "0") or "0").lower() in ("1", "true", "yes", "on"),
        "connectAnimation": str(env.get("PROXY_CONNECT_ANIMATION", "0") or "0").lower() in ("1", "true", "yes", "on"),
        "connectLabel": str(env.get("PROXY_CONNECT_LABEL", "0") or "0").lower() in ("1", "true", "yes", "on"),
        "connectAnimationStyle": env.get("PROXY_CONNECT_ANIMATION_STYLE", "line") if env.get("PROXY_CONNECT_ANIMATION_STYLE", "line") in ("line", "pulse", "dots", "wave", "scan") else "line",
        "connectAnimationPosition": env.get("PROXY_CONNECT_ANIMATION_POSITION", "bottom") if env.get("PROXY_CONNECT_ANIMATION_POSITION", "bottom") in ("top", "bottom") else "bottom",
        "showTelegramLogo": show_telegram_logo in ("1", "true", "yes", "on"),
        "showServiceLogo": show_service_logo in ("1", "true", "yes", "on"),
        "backgroundEnabled": str(env.get("PROXY_BACKGROUND_ENABLED", "0") or "0").lower() in ("1", "true", "yes", "on"),
        "backgroundUrl": env.get("PROXY_BACKGROUND_URL", ""),
        "backgroundMode": env.get("PROXY_BACKGROUND_MODE", "width") if env.get("PROXY_BACKGROUND_MODE", "width") in ("original", "height", "width", "tile") else "width",
        "applyTheme": str(env.get("PROXY_APPLY_THEME", "0") or "0").lower() in ("1", "true", "yes", "on"),
        "connectTheme": env.get("PROXY_THEME", "standard") if env.get("PROXY_THEME", "standard") in CONNECT_PAGE_THEMES else "standard",
        "showDiscordLink": str(env.get("PROXY_SHOW_DISCORD_LINK", "0") or "0").lower() in ("1", "true", "yes", "on"),
        "discordUrl": env.get("PROXY_DISCORD_URL", ""),
        "showTelegramLink": str(env.get("PROXY_SHOW_TELEGRAM_LINK", "0") or "0").lower() in ("1", "true", "yes", "on"),
        "telegramUrl": env.get("PROXY_TELEGRAM_URL", ""),
        "pageLayout": load_page_layout(env.get("PROXY_PAGE_LAYOUT", "")),
        "fakeTls": env.get("FAKE_DOMAIN", ""),
        "maskPort": env.get("MTPROTO_MASK_PORT", "18443"),
        "panelPort": env.get("PANEL_PORT", "9088"),
        "running": proxy_running,
        "proxyHealth": proxy_health,
        "primaryUser": primary_name,
        "connectUrl": public_connect_url(env),
        "panelCookieName": env.get("PANEL_COOKIE_NAME", ""),
        "panelCookieValue": env.get("PANEL_COOKIE_VALUE", ""),
        "panelAccessUrl": panel_access_url(env),
        "adminUsername": row["username"] if row else "",
        "sessionCookie": SESSION_COOKIE,
        "activeSessions": active_session_count(),
        **analytics_settings,
        "users": [user_payload(user, env, primary_name, active_counts, proxy_running) for user in users],
    }

def sanitize_description_html(value):
    text = str(value or "").strip().replace("\r\n", "\n").replace("\r", "\n")
    if re.search(r"&lt;\s*/?\s*(font|span|b|strong|i|em|u|div|p|br|a|img)\b", text, re.I):
        text = html.unescape(text)
    if not text:
        return ""
    text = re.sub(r"<\s*(script|style)[^>]*>.*?<\s*/\s*\1\s*>", "", text, flags=re.I | re.S)
    text = re.sub(r"\s+on[a-z0-9_-]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", text, flags=re.I | re.S)
    text = re.sub(r"javascript\s*:", "", text, flags=re.I)
    url_re = re.compile(r"(https?://[^\s<]+)", re.I)

    def safe_url(raw, image=False):
        raw = html.unescape(str(raw or "").strip())
        if image:
            compact = re.sub(r"\s+", "", raw)
            if len(compact) <= 260000 and re.fullmatch(r"data:image/(png|jpe?g|gif|webp);base64,[A-Za-z0-9+/=]+", compact, re.I):
                return html.escape(compact, quote=True)
        parsed = urllib.parse.urlparse(raw)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            return ""
        return html.escape(raw, quote=True)

    def escape_text(raw):
        raw = str(raw or "").replace("&amp;nbsp;", "&nbsp;").replace("\xa0", "&nbsp;")
        return html.escape(raw, quote=False).replace("&amp;nbsp;", "&nbsp;")

    def link_plain(raw):
        result = []
        pos = 0
        for match in url_re.finditer(raw):
            result.append(escape_text(raw[pos:match.start()]))
            url = match.group(1).rstrip(".,);]")
            tail = match.group(1)[len(url):]
            safe = safe_url(url)
            if safe:
                label = html.escape(url, quote=False)
                result.append(f'<a href="{safe}" target="_blank" rel="noopener noreferrer">{label}</a>')
            else:
                result.append(escape_text(match.group(1)))
            result.append(escape_text(tail))
            pos = match.end()
        result.append(escape_text(raw[pos:]))
        return "".join(result)

    def autolink_html(markup):
        parts = re.split(r"(<[^>]+>)", markup)
        return "".join(part if part.startswith("<") and part.endswith(">") else link_plain(part) for part in parts)

    if "<" not in text and ">" not in text:
        return link_plain(text).replace("\n", "<br>")[:260000]
    allowed = {"b", "strong", "i", "em", "u", "span", "div", "p", "br", "font", "a", "img"}
    color_re = re.compile(r"(?:^|;)\s*color\s*:\s*(#[0-9a-fA-F]{3,8}|rgba?\([0-9, .%]+\)|[a-zA-Z]+)", re.I)
    stroke_color_re = re.compile(r"(?:^|;)\s*(?:-webkit-)?text-stroke-color\s*:\s*(#[0-9a-fA-F]{3,8}|rgba?\([0-9, .%]+\)|[a-zA-Z]+)", re.I)
    stroke_width_re = re.compile(r"(?:^|;)\s*(?:-webkit-)?text-stroke-width\s*:\s*((?:0\.5|1(?:\.0)?|1\.5|2(?:\.0)?|2\.5|3(?:\.0)?)px)", re.I)
    stroke_shorthand_re = re.compile(r"(?:^|;)\s*(?:-webkit-)?text-stroke\s*:\s*(?:((?:0\.5|1(?:\.0)?|1\.5|2(?:\.0)?|2\.5|3(?:\.0)?)px)\s+(#[0-9a-fA-F]{3,8}|rgba?\([0-9, .%]+\)|[a-zA-Z]+)|(#[0-9a-fA-F]{3,8}|rgba?\([0-9, .%]+\)|[a-zA-Z]+)\s+((?:0\.5|1(?:\.0)?|1\.5|2(?:\.0)?|2\.5|3(?:\.0)?)px))", re.I)
    align_re = re.compile(r"text-align\s*:\s*(left|center|right|justify)", re.I)
    weight_re = re.compile(r"font-weight\s*:\s*(bold|[6-9]00)", re.I)
    italic_re = re.compile(r"font-style\s*:\s*italic", re.I)
    underline_re = re.compile(r"text-decoration(?:-line)?\s*:\s*[^;]*underline", re.I)
    size_re = re.compile(r"font-size\s*:\s*((?:100|[1-9][0-9]|[1-9])px)", re.I)
    family_re = re.compile(r"font-family\s*:\s*([A-Za-zА-Яа-яЁё0-9 _,'\"-]{1,80})", re.I)
    font_color_re = re.compile(r"\scolor\s*=\s*(\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.I | re.S)
    attr_re = re.compile(r"\s{}\s*=\s*(\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.I | re.S)

    def attr_value(attrs, name):
        found = re.search(attr_re.pattern.format(re.escape(name)), attrs or "", re.I | re.S)
        if not found:
            return ""
        return next((g for g in found.groups()[1:] if g is not None), "")

    def clean_tag(match):
        raw = match.group(0)
        tag_match = re.match(r"<\s*(/?)\s*([a-z0-9]+)([^>]*)>", raw, re.I | re.S)
        if not tag_match:
            return html.escape(raw, quote=False)
        closing, name, attrs = tag_match.groups()
        name = name.lower()
        if name not in allowed:
            return html.escape(raw, quote=False)
        if closing:
            if name in ("br", "img"):
                return ""
            return "</span>" if name == "font" else f"</{name}>"
        if name == "br":
            return "<br>"
        if name == "a":
            href = safe_url(attr_value(attrs, "href"))
            return f'<a href="{href}" target="_blank" rel="noopener noreferrer">' if href else "<a>"
        if name == "img":
            src = safe_url(attr_value(attrs, "src"), image=True)
            if not src:
                return ""
            alt = html.escape(attr_value(attrs, "alt")[:120], quote=True)
            img_styles = []
            raw_style = attr_value(attrs, "style")
            width_px = 0
            width_match = re.search(r"(?:^|;)\s*width\s*:\s*([0-9]{1,4})px", raw_style or "", re.I)
            raw_width = attr_value(attrs, "width").strip()
            if width_match:
                width_px = int(width_match.group(1) or 0)
            elif re.fullmatch(r"[0-9]{1,4}", raw_width or ""):
                width_px = int(raw_width)
            if 16 <= width_px <= 1200:
                img_styles.append(f"width:{width_px}px")
                img_styles.append("height:auto")
            style_attr = f' style="{";".join(img_styles)}"' if img_styles else ""
            return f'<img src="{src}" alt="{alt}" loading="lazy"{style_attr}>'
        class_name = attr_value(attrs, "class").strip()
        raw_style = attr_value(attrs, "style")
        if name == "div" and class_name == "telemtproto-message-canvas":
            width_match = re.search(r"(?:^|;)\s*width\s*:\s*([0-9]{2,4})px", raw_style, re.I)
            height_match = re.search(r"(?:^|;)\s*min-height\s*:\s*([0-9]{1,4})px", raw_style, re.I)
            width_px = max(320, min(5000, int(width_match.group(1)))) if width_match else 0
            height_px = max(180, min(5000, int(height_match.group(1)))) if height_match else 180
            width_style = f"width:{width_px}px;" if width_px else ""
            return f'<div class="telemtproto-message-canvas" style="position:relative;{width_style}min-height:{height_px}px">'
        if name == "span" and class_name == "telemtproto-image-box":
            left_match = re.search(r"(?:^|;)\s*left\s*:\s*(-?[0-9]{1,4}(?:\.[0-9]{1,3})?)(%|px)", raw_style, re.I)
            top_match = re.search(r"(?:^|;)\s*top\s*:\s*(-?[0-9]{1,4}(?:\.[0-9]{1,3})?)px", raw_style, re.I)
            transform_match = re.search(r"(?:^|;)\s*transform\s*:\s*(translateX\(-(?:50|100)%\))", raw_style, re.I)
            if left_match and left_match.group(2) == "%":
                left_value = f"{max(-100.0, min(200.0, float(left_match.group(1)))):.4f}%"
            elif left_match:
                left_value = f"{max(-5000.0, min(5000.0, float(left_match.group(1)))):.3f}".rstrip("0").rstrip(".") + "px"
            else:
                left_value = "0px"
            top_px = max(-5000.0, min(5000.0, float(top_match.group(1)))) if top_match else 0.0
            top_value = f"{top_px:.3f}".rstrip("0").rstrip(".")
            transform = f";transform:{transform_match.group(1)}" if transform_match else ""
            object_id = attr_value(attrs, "data-object-id").strip()
            object_attr = f' data-object-id="{object_id}"' if re.fullmatch(r"[A-Za-z0-9_-]{6,80}", object_id) else ""
            return f'<span class="telemtproto-image-box"{object_attr} style="position:absolute;left:{left_value};top:{top_value}px{transform}">'
        if name == "span" and class_name == "telemtproto-text-box":
            left_match = re.search(r"(?:^|;)\s*left\s*:\s*(-?[0-9]{1,4}(?:\.[0-9]{1,3})?)(%|px)", raw_style, re.I)
            top_match = re.search(r"(?:^|;)\s*top\s*:\s*(-?[0-9]{1,4}(?:\.[0-9]{1,3})?)px", raw_style, re.I)
            width_match = re.search(r"(?:^|;)\s*width\s*:\s*([0-9]{1,4}(?:\.[0-9]{1,3})?)(%|px)", raw_style, re.I)
            align_match = align_re.search(raw_style)
            if left_match and left_match.group(2) == "%":
                left_value = f"{max(-100.0, min(200.0, float(left_match.group(1)))):.4f}%"
            elif left_match:
                left_value = f"{max(-5000.0, min(5000.0, float(left_match.group(1)))):.3f}".rstrip("0").rstrip(".") + "px"
            else:
                left_value = "0px"
            top_px = max(-5000.0, min(5000.0, float(top_match.group(1)))) if top_match else 0.0
            top_value = f"{top_px:.3f}".rstrip("0").rstrip(".")
            if width_match and width_match.group(2) == "%":
                width = f"{max(8.0, min(100.0, float(width_match.group(1)))):.3f}%"
            elif width_match:
                width = f"{max(24, min(4800, int(float(width_match.group(1)))))}px"
            else:
                width = "44px"
            align = f";text-align:{align_match.group(1).lower()}" if align_match else ""
            object_id = attr_value(attrs, "data-object-id").strip()
            object_attr = f' data-object-id="{object_id}"' if re.fullmatch(r"[A-Za-z0-9_-]{6,80}", object_id) else ""
            return f'<span class="telemtproto-text-box"{object_attr} style="position:absolute;left:{left_value};top:{top_value}px;width:{width}{align}">'
        safe_styles = []
        style_match = re.search(r"style\s*=\s*(\"([^\"]*)\"|'([^']*)'|([^\s>]+))", attrs or "", re.I | re.S)
        style = ""
        if style_match:
            style = next((g for g in style_match.groups()[1:] if g is not None), "")
        color = color_re.search(style)
        if not color and name == "font":
            font_color = font_color_re.search(attrs or "")
            if font_color:
                raw_color = next((g for g in font_color.groups()[1:] if g is not None), "")
                if re.fullmatch(r"#[0-9a-fA-F]{3,8}|[a-zA-Z]+", raw_color.strip()):
                    safe_styles.append(f"color:{raw_color.strip()}")
            font_face = attr_value(attrs, "face").strip()
            if re.fullmatch(r"[A-Za-zА-Яа-яЁё0-9 _,'-]{1,80}", font_face):
                safe_styles.append(f"font-family:{font_face}")
        if color:
            safe_styles.append(f"color:{color.group(1)}")
        stroke_color = stroke_color_re.search(style)
        stroke_width = stroke_width_re.search(style)
        stroke_shorthand = stroke_shorthand_re.search(style)
        stroke_color_value = stroke_color.group(1) if stroke_color else ""
        stroke_width_value = stroke_width.group(1) if stroke_width else ""
        if stroke_shorthand and not (stroke_color_value and stroke_width_value):
            stroke_width_value = stroke_shorthand.group(1) or stroke_shorthand.group(4) or ""
            stroke_color_value = stroke_shorthand.group(2) or stroke_shorthand.group(3) or ""
        if stroke_color_value and stroke_width_value and stroke_color_value.lower() != "transparent":
            safe_styles.append(f"-webkit-text-stroke-color:{stroke_color_value}")
            safe_styles.append(f"-webkit-text-stroke-width:{stroke_width_value}")
            safe_styles.append("paint-order:stroke fill")
        align = align_re.search(style)
        if align:
            safe_styles.append(f"text-align:{align.group(1).lower()}")
        weight = weight_re.search(style)
        if weight:
            weight_value = weight.group(1).lower()
            safe_styles.append(f"font-weight:{'700' if weight_value == 'bold' else weight_value}")
        if italic_re.search(style):
            safe_styles.append("font-style:italic")
        if underline_re.search(style):
            safe_styles.append("text-decoration:underline")
        size = size_re.search(style)
        if size:
            safe_styles.append(f"font-size:{size.group(1)}")
        family = family_re.search(style)
        if family:
            safe_styles.append(f"font-family:{family.group(1).strip()}")
        tag = "span" if name == "font" else name
        class_attr = ' class="telemtproto-text-content"' if name == "span" and class_name == "telemtproto-text-content" else ""
        style_attr = f' style="{";".join(safe_styles)}"' if safe_styles else ""
        return f"<{tag}{class_attr}{style_attr}>"

    cleaned = autolink_html(re.sub(r"</?[^>]+>", clean_tag, text))
    return cleaned.replace("\n", "<br>")[:260000]

def update_proxy_settings(data):
    env = load_env()
    old_domain = env.get("SERVER_IP", "")
    old_panel_domain = env.get("PANEL_DOMAIN") or old_domain
    old_connect_domain = env.get("CONNECT_DOMAIN") or old_panel_domain
    old_port = env.get("PROXY_PORT", "")
    old_fake_tls = env.get("FAKE_DOMAIN", "")
    domain = (data.get("domain") or "").strip().lower()
    if not domain:
        return False, "Домен не может быть пустым"
    panel_domain = (data.get("panelDomain") or old_panel_domain or domain).strip().lower()
    connect_domain = (data.get("connectDomain") or old_connect_domain or panel_domain).strip().lower()
    connect_public_url = str(
        data.get("connectPublicUrl") if "connectPublicUrl" in data else env.get("CONNECT_PUBLIC_URL", "")
    ).strip()
    domain_pattern = r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if not re.fullmatch(domain_pattern, panel_domain):
        return False, "Укажите корректный домен панели управления"
    if not re.fullmatch(domain_pattern, connect_domain):
        return False, "Укажите корректный домен страницы подключения"
    if connect_public_url:
        try:
            parsed_public_url = urllib.parse.urlsplit(connect_public_url)
            if (
                parsed_public_url.scheme.lower() != "https"
                or not parsed_public_url.hostname
                or parsed_public_url.username
                or parsed_public_url.password
                or parsed_public_url.query
                or parsed_public_url.fragment
            ):
                raise ValueError
            public_path = parsed_public_url.path or "/"
            if not public_path.startswith("/") or "//" in public_path:
                raise ValueError
            public_host = parsed_public_url.hostname.lower()
            if not re.fullmatch(domain_pattern, public_host):
                raise ValueError
            public_netloc = public_host
            if parsed_public_url.port and parsed_public_url.port != 443:
                public_netloc = f"{public_host}:{parsed_public_url.port}"
            connect_public_url = urllib.parse.urlunsplit(("https", public_netloc, public_path, "", ""))
        except (TypeError, ValueError):
            return False, "Укажите корректную публичную HTTPS-ссылку страницы подключения"
    port = str(data.get("port") or "").strip()
    if not port.isdigit() or not (1 <= int(port) <= 65535):
        return False, "Порт должен быть числом от 1 до 65535"
    fake_tls = (data.get("fakeTls") or domain).strip().lower()
    name = (data.get("name") or "MTProto Proxy").strip()
    description = sanitize_description_html(data.get("description") or "")
    page_layout = sanitize_page_layout(data.get("pageLayout") if "pageLayout" in data else env.get("PROXY_PAGE_LAYOUT", ""))
    logo_url = (data.get("logoUrl") or "").strip()
    background_url = re.sub(r"\s+", "", str(data.get("backgroundUrl") or "").strip())
    background_mode = data.get("backgroundMode") if data.get("backgroundMode") in ("original", "height", "width", "tile") else "width"
    connect_theme = data.get("connectTheme") if data.get("connectTheme") in CONNECT_PAGE_THEMES else "standard"
    discord_url = str(data.get("discordUrl") or "").strip()
    telegram_url = str(data.get("telegramUrl") or "").strip()
    if len(description) > 260000:
        return False, "Комментарий слишком большой. Максимум около 250 КБ"
    if len(logo_url) > 500:
        return False, "Ссылка на логотип слишком длинная"
    if logo_url and not logo_url.lower().startswith(("http://", "https://")):
        return False, "Ссылка на логотип должна начинаться с http:// или https://"
    if background_url:
        is_data_image = len(background_url) <= 260000 and re.fullmatch(r"data:image/(png|jpe?g|gif|webp);base64,[A-Za-z0-9+/=]+", background_url, re.I)
        if not is_data_image and not background_url.lower().startswith(("http://", "https://")):
            return False, "Для фона укажите URL изображения или загрузите файл"
    for social_url, label in ((discord_url, "Discord"), (telegram_url, "Telegram")):
        if len(social_url) > 1000:
            return False, f"Ссылка {label} слишком длинная"
        if social_url and not social_url.lower().startswith(("http://", "https://")):
            return False, f"Ссылка {label} должна начинаться с http:// или https://"
    env["SERVER_IP"] = domain
    env["PANEL_DOMAIN"] = panel_domain
    env["CONNECT_DOMAIN"] = connect_domain
    env["CONNECT_PUBLIC_URL"] = connect_public_url
    if port != old_port:
        shared_443 = port == "443" and env.get("WEB_PROXY_MODE", "native") == "native" and bool(env.get("MTPROTO_LISTEN_PORT"))
        if not mtproto_control.port_available(
            port,
            allow_shared_443=shared_443,
            current_port=old_port,
            current_running=docker_running(),
        ):
            return False, "Порт уже занят. Выберите другой порт прокси"
        if str(port) == "443" and env.get("WEB_PROXY_MODE", "native") == "native" and not env.get("MTPROTO_LISTEN_PORT"):
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                env["MTPROTO_LISTEN_PORT"] = str(listener.getsockname()[1])
    env["PROXY_PORT"] = port
    env["FAKE_DOMAIN"] = fake_tls
    env["PROXY_NAME"] = name
    env["PROXY_DESCRIPTION"] = description
    env["PROXY_LOGO_URL"] = logo_url
    animation_position = data.get("connectAnimationPosition") if data.get("connectAnimationPosition") in ("top", "bottom") else "bottom"
    animation_style = data.get("connectAnimationStyle") if data.get("connectAnimationStyle") in ("line", "pulse", "dots", "wave", "scan") else "line"
    env["PROXY_COMMENT_LOGO"] = "1" if data.get("commentLogo") else "0"
    env["PROXY_HIDE_TITLE"] = "1" if data.get("hideTitle") else "0"
    env["PROXY_HIDE_LOGO"] = "1" if data.get("hideLogo") else "0"
    env["PROXY_SHOW_AD_LABEL"] = "1" if data.get("adLabel") else "0"
    env["PROXY_HIDE_CONNECT_BUTTON"] = "1" if data.get("hideConnectButton") else "0"
    env["PROXY_HIDE_LOADER"] = "1" if data.get("hideLoader") else "0"
    env["PROXY_CONNECT_ANIMATION"] = "1" if data.get("connectAnimation") else "0"
    env["PROXY_CONNECT_LABEL"] = "1" if data.get("connectLabel") else "0"
    env["PROXY_CONNECT_ANIMATION_STYLE"] = animation_style
    env["PROXY_CONNECT_ANIMATION_POSITION"] = animation_position
    env["PROXY_SHOW_TELEGRAM_LOGO"] = "1" if data.get("showTelegramLogo") else "0"
    env["PROXY_SHOW_SERVICE_LOGO"] = "1" if data.get("showServiceLogo") else "0"
    env["PROXY_BACKGROUND_ENABLED"] = "1" if data.get("backgroundEnabled") else "0"
    env["PROXY_BACKGROUND_URL"] = background_url
    env["PROXY_BACKGROUND_MODE"] = background_mode
    env["PROXY_APPLY_THEME"] = "1" if data.get("applyTheme") else "0"
    env["PROXY_THEME"] = connect_theme
    env["PROXY_SHOW_DISCORD_LINK"] = "1" if data.get("showDiscordLink") else "0"
    env["PROXY_DISCORD_URL"] = discord_url
    env["PROXY_SHOW_TELEGRAM_LINK"] = "1" if data.get("showTelegramLink") else "0"
    env["PROXY_TELEGRAM_URL"] = telegram_url
    env["PROXY_PAGE_LAYOUT"] = json.dumps(page_layout, ensure_ascii=False, separators=(",", ":"))
    env.setdefault("TELEMT_IMAGE_TAG", "latest")
    env.setdefault("WEB_PROXY_MODE", "caddy")
    env.setdefault("MTPROTO_MASK_HOST", "127.0.0.1")
    env.setdefault("MTPROTO_MASK_PORT", "18443")
    env.setdefault("PANEL_PORT", "9088")
    env.setdefault("PANEL_BIND_ADDRESS", "127.0.0.1")
    runtime_changed = any([
        old_domain != env.get("SERVER_IP", ""),
        old_panel_domain != env.get("PANEL_DOMAIN", ""),
        old_connect_domain != env.get("CONNECT_DOMAIN", ""),
        old_port != env.get("PROXY_PORT", ""),
        old_fake_tls != env.get("FAKE_DOMAIN", ""),
    ])
    if not apply_runtime_config(update_nginx=runtime_changed, env=env, manage_proxy=False):
        return False, "Не удалось применить конфигурацию Caddy"
    if runtime_changed and read_users(include_disabled=False) and (BASE_DIR / "compose.yaml").exists():
        ok, detail = start_proxy(recreate=runtime_changed)
        if not ok:
            return False, detail or "Не удалось применить конфигурацию telemt"
    return True, ""

CONNECTION_PROFILE_BOOLEAN_FIELDS = (
    "hideTitle",
    "hideLogo",
    "adLabel",
    "hideConnectButton",
    "hideLoader",
    "connectAnimation",
    "connectLabel",
    "showTelegramLogo",
    "showServiceLogo",
    "backgroundEnabled",
    "applyTheme",
    "showDiscordLink",
    "showTelegramLink",
)

def connection_profile_snapshot(env=None):
    env = env or load_env()
    truthy = lambda key: str(env.get(key, "0") or "0").lower() in ("1", "true", "yes", "on")
    legacy_hide_logo = truthy("PROXY_HIDE_LOGO")
    has_logo_url = bool((env.get("PROXY_LOGO_URL", "") or "").strip())
    telegram_value = str(env.get("PROXY_SHOW_TELEGRAM_LOGO", "") or "").lower()
    service_value = str(env.get("PROXY_SHOW_SERVICE_LOGO", "") or "").lower()
    show_telegram = telegram_value in ("1", "true", "yes", "on") if telegram_value else not legacy_hide_logo and not has_logo_url
    show_service = service_value in ("1", "true", "yes", "on") if service_value else not legacy_hide_logo and has_logo_url
    style = env.get("PROXY_CONNECT_ANIMATION_STYLE", "line")
    if style not in ("line", "pulse", "dots", "wave", "scan"):
        style = "line"
    background_mode = env.get("PROXY_BACKGROUND_MODE", "width")
    if background_mode not in ("original", "height", "width", "tile"):
        background_mode = "width"
    return {
        "description": sanitize_description_html(env.get("PROXY_DESCRIPTION", "")),
        "hideTitle": truthy("PROXY_HIDE_TITLE"),
        "hideLogo": legacy_hide_logo,
        "adLabel": truthy("PROXY_SHOW_AD_LABEL"),
        "hideConnectButton": truthy("PROXY_HIDE_CONNECT_BUTTON"),
        "hideLoader": truthy("PROXY_HIDE_LOADER"),
        "connectAnimation": truthy("PROXY_CONNECT_ANIMATION"),
        "connectLabel": truthy("PROXY_CONNECT_LABEL"),
        "connectAnimationStyle": style,
        "showTelegramLogo": show_telegram,
        "showServiceLogo": show_service,
        "backgroundEnabled": truthy("PROXY_BACKGROUND_ENABLED"),
        "backgroundUrl": env.get("PROXY_BACKGROUND_URL", ""),
        "backgroundMode": background_mode,
        "applyTheme": truthy("PROXY_APPLY_THEME"),
        "connectTheme": env.get("PROXY_THEME", "standard") if env.get("PROXY_THEME", "standard") in CONNECT_PAGE_THEMES else "standard",
        "showDiscordLink": truthy("PROXY_SHOW_DISCORD_LINK"),
        "discordUrl": env.get("PROXY_DISCORD_URL", ""),
        "showTelegramLink": truthy("PROXY_SHOW_TELEGRAM_LINK"),
        "telegramUrl": env.get("PROXY_TELEGRAM_URL", ""),
        "pageLayout": load_page_layout(env.get("PROXY_PAGE_LAYOUT", "")),
    }

def default_connection_profile_payload():
    return {
        "description": "",
        "hideTitle": False,
        "hideLogo": False,
        "adLabel": False,
        "hideConnectButton": False,
        "hideLoader": False,
        "connectAnimation": False,
        "connectLabel": True,
        "connectAnimationStyle": "line",
        "showTelegramLogo": True,
        "showServiceLogo": False,
        "backgroundEnabled": False,
        "backgroundUrl": "",
        "backgroundMode": "width",
        "applyTheme": False,
        "connectTheme": "standard",
        "showDiscordLink": False,
        "discordUrl": "",
        "showTelegramLink": False,
        "telegramUrl": "",
        "pageLayout": {
            "version": 4,
            "original": False,
            "width": 1600,
            "height": 900,
            "normalHeight": 720,
            "objects": {},
            "content": {},
        },
    }

def sanitize_connection_profile_payload(value):
    if not isinstance(value, dict):
        return None, "Некорректные данные профиля"
    current = connection_profile_snapshot()
    payload = {key: bool(value.get(key, current.get(key, False))) for key in CONNECTION_PROFILE_BOOLEAN_FIELDS}
    payload["description"] = sanitize_description_html(value.get("description", current["description"]))
    payload["connectAnimationStyle"] = value.get("connectAnimationStyle") if value.get("connectAnimationStyle") in ("line", "pulse", "dots", "wave", "scan") else current["connectAnimationStyle"]
    payload["backgroundMode"] = value.get("backgroundMode") if value.get("backgroundMode") in ("original", "height", "width", "tile") else current["backgroundMode"]
    payload["connectTheme"] = value.get("connectTheme") if value.get("connectTheme") in CONNECT_PAGE_THEMES else current["connectTheme"]
    payload["pageLayout"] = sanitize_page_layout(value.get("pageLayout", current["pageLayout"]))
    for key, label, limit in (
        ("backgroundUrl", "фона", 260000),
        ("discordUrl", "Discord", 1000),
        ("telegramUrl", "Telegram", 1000),
    ):
        raw = re.sub(r"\s+", "", str(value.get(key, current.get(key, "")) or "").strip()) if key == "backgroundUrl" else str(value.get(key, current.get(key, "")) or "").strip()
        if len(raw) > limit:
            return None, f"Ссылка {label} слишком длинная"
        is_data = key == "backgroundUrl" and bool(re.fullmatch(r"data:image/(png|jpe?g|gif|webp);base64,[A-Za-z0-9+/=]+", raw, re.I))
        if raw and not is_data and not raw.lower().startswith(("http://", "https://")):
            return None, f"Ссылка {label} должна начинаться с http:// или https://"
        payload[key] = raw
    return payload, ""

def apply_connection_profile_payload(payload):
    payload, error = sanitize_connection_profile_payload(payload)
    if error:
        return False, error
    env = load_env()
    request = {
        "domain": env.get("SERVER_IP", ""),
        "panelDomain": env.get("PANEL_DOMAIN") or env.get("SERVER_IP", ""),
        "connectDomain": env.get("CONNECT_DOMAIN") or env.get("PANEL_DOMAIN") or env.get("SERVER_IP", ""),
        "port": env.get("PROXY_PORT", "8443"),
        "fakeTls": env.get("FAKE_DOMAIN") or env.get("SERVER_IP", ""),
        "name": env.get("PROXY_NAME", "") or "MTProto Proxy",
        "logoUrl": env.get("PROXY_LOGO_URL", ""),
        **payload,
    }
    return update_proxy_settings(request)

def ensure_standard_connection_profile():
    canonical = default_connection_profile_payload()
    canonical_json = json.dumps(canonical, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    current_json = json.dumps(connection_profile_snapshot(), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    with db() as conn:
        row = conn.execute("SELECT id,payload FROM connection_profiles WHERE built_in=1 ORDER BY id LIMIT 1").fetchone()
        migrated = conn.execute("SELECT value FROM stats WHERE key='connection_profile_standard_v3'").fetchone()
        if not row:
            cursor = conn.execute(
                "INSERT INTO connection_profiles(name,payload,built_in) VALUES('Стандарт',?,1)",
                (canonical_json,),
            )
            standard_id = int(cursor.lastrowid)
            conn.execute("INSERT OR REPLACE INTO stats(key,value) VALUES('connection_profile_active_id',?)", (str(standard_id),))
            conn.execute("INSERT OR REPLACE INTO stats(key,value) VALUES('connection_profile_standard_v3','1')")
            return standard_id

        standard_id = int(row["id"])
        if not migrated:
            atmosphere_id = 0
            if current_json != canonical_json:
                atmosphere = conn.execute("SELECT id,built_in FROM connection_profiles WHERE name='Атмосфера' COLLATE NOCASE").fetchone()
                if atmosphere and not atmosphere["built_in"]:
                    atmosphere_id = int(atmosphere["id"])
                    conn.execute(
                        "UPDATE connection_profiles SET payload=?,updated_at=strftime('%s','now') WHERE id=?",
                        (current_json, atmosphere_id),
                    )
                elif not atmosphere:
                    atmosphere_id = int(conn.execute(
                        "INSERT INTO connection_profiles(name,payload,built_in) VALUES('Атмосфера',?,0)",
                        (current_json,),
                    ).lastrowid)
                active = conn.execute("SELECT value FROM stats WHERE key='connection_profile_active_id'").fetchone()
                active_id = safe_int(active["value"], standard_id) if active else standard_id
                if atmosphere_id and active_id in (0, standard_id):
                    conn.execute(
                        "INSERT OR REPLACE INTO stats(key,value) VALUES('connection_profile_active_id',?)",
                        (str(atmosphere_id),),
                    )
            conn.execute("INSERT OR REPLACE INTO stats(key,value) VALUES('connection_profile_standard_v3','1')")

        conn.execute(
            "UPDATE connection_profiles SET name='Стандарт',payload=?,built_in=1,updated_at=strftime('%s','now') WHERE id=?",
            (canonical_json, standard_id),
        )
        return standard_id

def matching_connection_profile_id(payload, preferred_id=0):
    if not isinstance(payload, dict):
        return 0
    with db() as conn:
        rows = conn.execute(
            "SELECT id,payload FROM connection_profiles "
            "ORDER BY CASE WHEN id=? THEN 0 ELSE 1 END,built_in DESC,id",
            (safe_int(preferred_id, 0),),
        ).fetchall()
    for row in rows:
        try:
            stored = json.loads(row["payload"] or "{}")
        except Exception:
            continue
        if stored == payload:
            return int(row["id"])
    return 0

def expire_connection_profile_schedule():
    now = int(time.time())
    with db() as conn:
        row = conn.execute("SELECT * FROM connection_profile_schedule WHERE id=1").fetchone()
        if not row or int(row["expires_at"] or 0) > now:
            return False
        conn.execute("DELETE FROM connection_profile_schedule WHERE id=1")
    standard_id = ensure_standard_connection_profile()
    standard = get_connection_profile(standard_id)
    if not standard:
        return False
    ok, _ = apply_connection_profile_payload(standard["payload"])
    if ok:
        stat_set("connection_profile_active_id", standard_id)
        stat_set("connection_profile_active_name", standard["name"])
        start_connection_profile_run(standard_id, standard["name"])
        invalidate_stats_cache()
    return ok

def connection_profiles_payload():
    expire_connection_profile_schedule()
    standard_id = ensure_standard_connection_profile()
    with db() as conn:
        rows = conn.execute("SELECT id,name,built_in,created_at,updated_at FROM connection_profiles ORDER BY built_in DESC, lower(name), id").fetchall()
        schedule = conn.execute("SELECT profile_id,profile_name,started_at,expires_at FROM connection_profile_schedule WHERE id=1").fetchone()
    active_id = safe_int(stat_get("connection_profile_active_id", standard_id), standard_id)
    if schedule:
        active_id = int(schedule["profile_id"] or 0)
    else:
        actual_profile_id = matching_connection_profile_id(connection_profile_snapshot(), active_id)
        if active_id != actual_profile_id:
            active_id = actual_profile_id
            stat_set("connection_profile_active_id", active_id)
    now = int(time.time())
    active_profile = next((row for row in rows if int(row["id"]) == active_id), None)
    active_name = (
        schedule["profile_name"]
        if schedule
        else (
            active_profile["name"]
            if active_profile
            else (connection_profile_name(stat_get("connection_profile_active_name", "")) or "Стандарт")
        )
    )
    schedule_payload = None
    if schedule:
        remaining = max(0, int(schedule["expires_at"] or 0) - now)
        schedule_payload = {
            "profileId": int(schedule["profile_id"]),
            "profileName": schedule["profile_name"],
            "startedAt": int(schedule["started_at"]),
            "expiresAt": int(schedule["expires_at"]),
            "remainingSeconds": remaining,
            "remainingDays": max(1, math.ceil(remaining / 86400)) if remaining else 0,
        }
    return {
        "profiles": [
            {
                "id": int(row["id"]),
                "name": row["name"],
                "builtIn": bool(row["built_in"]),
                "active": int(row["id"]) == active_id,
            }
            for row in rows
        ],
        "activeProfileId": active_id,
        "activeProfileName": active_name,
        "schedule": schedule_payload,
    }

def save_connection_profile(data):
    name = connection_profile_name(data.get("name"))
    if not name:
        return False, "Название профиля: от 1 до 48 символов", None
    payload, error = sanitize_connection_profile_payload(data.get("payload"))
    if error:
        return False, error, None
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    requested_id = safe_int(data.get("profileId"), 0)
    with db() as conn:
        target = conn.execute(
            "SELECT id,built_in FROM connection_profiles WHERE id=?",
            (requested_id,),
        ).fetchone() if requested_id else None
        if requested_id and not target:
            return False, "Профиль для обновления не найден", None
        if target and target["built_in"]:
            return False, "Профиль «Стандарт» нельзя перезаписать", None
        collision = conn.execute(
            "SELECT id,built_in FROM connection_profiles WHERE name=? COLLATE NOCASE AND id<>?",
            (name, requested_id),
        ).fetchone() if requested_id else None
        if collision:
            return False, "Профиль с таким названием уже существует", None
        if target:
            conn.execute(
                "UPDATE connection_profiles SET name=?,payload=?,updated_at=strftime('%s','now') WHERE id=?",
                (name, encoded, target["id"]),
            )
            profile_id = int(target["id"])
        else:
            existing = conn.execute(
                "SELECT id,built_in FROM connection_profiles WHERE name=? COLLATE NOCASE",
                (name,),
            ).fetchone()
            if existing and existing["built_in"]:
                return False, "Профиль «Стандарт» нельзя перезаписать", None
            if existing:
                conn.execute(
                    "UPDATE connection_profiles SET payload=?,updated_at=strftime('%s','now') WHERE id=?",
                    (encoded, existing["id"]),
                )
                profile_id = int(existing["id"])
            else:
                profile_id = int(conn.execute("INSERT INTO connection_profiles(name,payload) VALUES(?,?)", (name, encoded)).lastrowid)
    return True, "", profile_id

def get_connection_profile(profile_id):
    with db() as conn:
        row = conn.execute("SELECT id,name,payload,built_in FROM connection_profiles WHERE id=?", (safe_int(profile_id, 0),)).fetchone()
    if not row:
        return None
    try:
        payload = json.loads(row["payload"] or "{}")
    except Exception:
        payload = {}
    return {"id": int(row["id"]), "name": row["name"], "builtIn": bool(row["built_in"]), "payload": payload}

def apply_connection_profile(profile_id):
    profile = get_connection_profile(profile_id)
    if not profile:
        return False, "Профиль не найден"
    ok, error = apply_connection_profile_payload(profile["payload"])
    if ok:
        stat_set("connection_profile_active_id", profile["id"])
        stat_set("connection_profile_active_name", profile["name"])
        start_connection_profile_run(profile["id"], profile["name"])
    return ok, error

def schedule_connection_profile(profile_id, days, reset_views=False):
    profile = get_connection_profile(profile_id)
    days = safe_int(days, 0)
    if not profile:
        return False, "Профиль не найден"
    if not 1 <= days <= 365:
        return False, "Срок должен быть от 1 до 365 дней"
    with db() as conn:
        existing = conn.execute("SELECT previous_payload FROM connection_profile_schedule WHERE id=1").fetchone()
    previous = existing["previous_payload"] if existing else json.dumps(connection_profile_snapshot(), ensure_ascii=False, separators=(",", ":"))
    ok, error = apply_connection_profile(profile["id"])
    if not ok:
        return False, error
    if reset_views:
        reset_connection_profile_views(profile["id"], profile["name"])
    now = int(time.time())
    with db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO connection_profile_schedule(id,profile_id,profile_name,previous_payload,started_at,expires_at) VALUES(1,?,?,?,?,?)",
            (profile["id"], profile["name"], previous, now, now + days * 86400),
        )
    return True, ""

def schedule_applied_connection_profile(profile_id, profile_name, days, reset_views=False):
    days = safe_int(days, 0)
    if not 1 <= days <= 365:
        return False, "Срок должен быть от 1 до 365 дней"
    profile = get_connection_profile(profile_id)
    if profile:
        profile_id = profile["id"]
        profile_name = profile["name"]
    else:
        profile_id = 0
        profile_name = connection_profile_name(profile_name) or "Стандарт"
    standard_id = ensure_standard_connection_profile()
    standard = get_connection_profile(standard_id)
    if not standard:
        return False, "Профиль «Стандарт» не найден"
    fallback = json.dumps(standard["payload"], ensure_ascii=False, separators=(",", ":"))
    now = int(time.time())
    with db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO connection_profile_schedule(id,profile_id,profile_name,previous_payload,started_at,expires_at) VALUES(1,?,?,?,?,?)",
            (profile_id, profile_name, fallback, now, now + days * 86400),
        )
    stat_set("connection_profile_active_id", profile_id)
    stat_set("connection_profile_active_name", profile_name)
    if reset_views:
        reset_connection_profile_views(profile_id, profile_name)
    start_connection_profile_run(profile_id, profile_name)
    invalidate_stats_cache()
    return True, ""

def delete_connection_profile(profile_id):
    profile = get_connection_profile(profile_id)
    if not profile:
        return False, "Профиль не найден"
    if profile["builtIn"]:
        return False, "Профиль «Стандарт» удалить нельзя"
    with db() as conn:
        schedule = conn.execute("SELECT 1 FROM connection_profile_schedule WHERE id=1 AND profile_id=?", (profile["id"],)).fetchone()
        if schedule:
            return False, "Сначала отключите таймер этого профиля"
        conn.execute("DELETE FROM connection_profiles WHERE id=?", (profile["id"],))
    return True, ""

def cancel_connection_profile_schedule():
    with db() as conn:
        conn.execute("DELETE FROM connection_profile_schedule WHERE id=1")
    return True, ""

def update_admin_credentials(data):
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if len(username) < 3:
        return False, "Логин должен быть от 3 символов"
    with db() as conn:
        if password:
            if len(password) < 6:
                return False, "Пароль должен быть от 6 символов"
            conn.execute(
                "UPDATE panel_admin SET username=?, password_hash=? WHERE id=1",
                (username, hash_password(password)),
            )
            conn.execute("DELETE FROM panel_sessions")
        else:
            conn.execute("UPDATE panel_admin SET username=? WHERE id=1", (username,))
    return True, ""

def reset_panel_access_cookie():
    env = load_env()
    previous = dict(env)
    env["PANEL_COOKIE_NAME"] = env.get("PANEL_COOKIE_NAME") or panel_cookie_token(16)
    old_value = env.get("PANEL_COOKIE_VALUE") or ""
    while True:
        env["PANEL_COOKIE_VALUE"] = panel_cookie_token(16)
        if env["PANEL_COOKIE_VALUE"] != old_value:
            break
    env.setdefault("PANEL_PORT", "9088")
    if not apply_runtime_config(update_nginx=True, env=env, manage_proxy=False):
        write_env(previous)
        apply_runtime_config(update_nginx=True, env=previous, manage_proxy=False)
        return None, "", "Не удалось применить новую ссылку в Caddy"
    if env.get("WEB_PROXY_MODE") in {"nginx", "caddy"}:
        try:
            result = mtproto_control.compose(
                "up", "-d", "--no-deps", "--force-recreate", "mtproto-mask", timeout=90
            )
        except Exception:
            result = None
        if result is None or result.returncode != 0:
            write_env(previous)
            apply_runtime_config(update_nginx=True, env=previous, manage_proxy=False)
            try:
                mtproto_control.compose(
                    "up", "-d", "--no-deps", "--force-recreate", "mtproto-mask", timeout=90
                )
            except Exception:
                pass
            return None, "", "Не удалось обновить cookie-доступ в маскировочном Caddy"
    return settings_payload(), panel_access_cookie_header(env), ""

def apply_users_runtime():
    if read_users(include_disabled=True):
        if not apply_runtime_config(update_nginx=False, manage_proxy=False):
            return False, "Не удалось записать конфигурацию telemt"
        ok, detail = start_proxy(recreate=True)
    else:
        ok, detail = stop_proxy()
    if not ok:
        return False, detail or "Не удалось применить состояние прокси"
    return True, ""

def delete_proxy_records(conn, username):
    for table in (
        "proxy_allowed",
        "proxy_clients",
        "proxy_client_traffic_daily",
        "proxy_client_online_daily",
        "ignored_clients",
    ):
        conn.execute(f"DELETE FROM {table} WHERE proxy=?", (username,))

def add_or_update_user(data, existing=None):
    username = validate_username(data.get("username"))
    if not username:
        return False, "Название прокси: буквы, цифры, пробелы, _ или -, до 48 символов"
    existing = validate_username(existing) if existing else None
    stored_primary = stat_get("primary_user", "")
    secret_value = (data.get("secret") or "").strip().lower()
    if not secret_value and data.get("keepSecretIfEmpty"):
        lookup = existing or username
        with db() as conn:
            row = conn.execute("SELECT secret FROM mt_users WHERE username=?", (lookup,)).fetchone()
        secret_value = row["secret"] if row else secrets.token_hex(16)
    elif not secret_value:
        secret_value = secrets.token_hex(16)
    if secret_value.startswith("ee") and len(secret_value) >= 34:
        secret_value = secret_value[2:34]
    if not valid_raw_secret(secret_value):
        return False, "Секрет должен быть 32 hex или FakeTLS ee..."
    note = (data.get("note") or "").strip()
    enabled = 1 if data.get("enabled", True) else 0
    with db() as conn:
        if existing:
            current = conn.execute(
                "SELECT access_mode FROM mt_users WHERE username=?",
                (existing,),
            ).fetchone()
            if not current:
                return False, "Прокси не найден"
        if existing and existing != username:
            row = conn.execute("SELECT 1 FROM mt_users WHERE username=?", (username,)).fetchone()
            if row:
                return False, "Прокси с таким названием уже есть"
            conn.execute(
                "UPDATE mt_users SET username=?, secret=?, note=?, enabled=?, updated_at=strftime('%s','now') WHERE username=?",
                (username, secret_value, note, enabled, existing),
            )
            for table in (
                "proxy_allowed",
                "proxy_clients",
                "proxy_client_traffic_daily",
                "proxy_client_online_daily",
                "ignored_clients",
            ):
                conn.execute(f"UPDATE {table} SET proxy=? WHERE proxy=?", (username, existing))
        elif existing:
            conn.execute(
                "UPDATE mt_users SET secret=?, note=?, enabled=?, updated_at=strftime('%s','now') WHERE username=?",
                (secret_value, note, enabled, username),
            )
        else:
            conn.execute(
                "INSERT INTO mt_users(username,secret,note,enabled,access_mode,updated_at) VALUES(?,?,?,?,'block',strftime('%s','now'))",
                (username, secret_value, note, enabled),
            )
    if existing and stored_primary == existing:
        stat_set("primary_user", username)
    if enabled and not primary_username():
        stat_set("primary_user", username)
    if not enabled and primary_username() == username:
        users = [user for user in read_users(include_disabled=False) if user["username"] != username]
        if users:
            stat_set("primary_user", users[0]["username"])
    return apply_users_runtime()

def delete_user(username):
    username = validate_username(username)
    if not username:
        return False, "Некорректное название прокси"
    users = read_users(include_disabled=True)
    if len(users) <= 1:
        return False, "Нельзя удалить последний прокси"
    with db() as conn:
        conn.execute("DELETE FROM mt_users WHERE username=?", (username,))
        delete_proxy_records(conn, username)
    if primary_username() == username:
        users = read_users(include_disabled=False) or read_users(include_disabled=True)
        if users:
            stat_set("primary_user", users[0]["username"])
    return apply_users_runtime()

def regenerate_user(username):
    username = validate_username(username)
    if not username:
        return False, "Некорректное название прокси"
    with db() as conn:
        row = conn.execute("SELECT 1 FROM mt_users WHERE username=?", (username,)).fetchone()
        if not row:
            return False, "Прокси не найден"
        conn.execute(
            "UPDATE mt_users SET secret=?, updated_at=strftime('%s','now') WHERE username=?",
            (secrets.token_hex(16), username),
        )
    return apply_users_runtime()

def bulk_user_action(data):
    action = data.get("action")
    raw_names = data.get("usernames") or []
    usernames = []
    seen = set()
    for item in raw_names:
        username = validate_username(item)
        if username and username not in seen:
            usernames.append(username)
            seen.add(username)
    if not usernames:
        return False, "Выберите хотя бы один прокси"
    existing = {user["username"] for user in read_users(include_disabled=True)}
    usernames = [username for username in usernames if username in existing]
    if not usernames:
        return False, "Выбранные прокси не найдены"

    if action == "stop":
        stored_primary = stat_get("primary_user", "")
        with db() as conn:
            for username in usernames:
                conn.execute(
                    "UPDATE mt_users SET enabled=0, updated_at=strftime('%s','now') WHERE username=?",
                    (username,),
                )
        if stored_primary in usernames:
            users = read_users(include_disabled=False) or read_users(include_disabled=True)
            if users:
                stat_set("primary_user", users[0]["username"])
        return apply_users_runtime()

    if action == "start":
        with db() as conn:
            for username in usernames:
                conn.execute(
                    "UPDATE mt_users SET enabled=1, updated_at=strftime('%s','now') WHERE username=?",
                    (username,),
                )
        if not primary_username():
            users = read_users(include_disabled=False)
            if users:
                stat_set("primary_user", users[0]["username"])
        return apply_users_runtime()

    if action == "regenerate":
        with db() as conn:
            for username in usernames:
                conn.execute(
                    "UPDATE mt_users SET secret=?, updated_at=strftime('%s','now') WHERE username=?",
                    (secrets.token_hex(16), username),
                )
        return apply_users_runtime()

    if action == "delete":
        stored_primary = stat_get("primary_user", "")
        users = read_users(include_disabled=True)
        remaining = [user for user in users if user["username"] not in usernames]
        if not remaining:
            return False, "Нельзя удалить все прокси"
        with db() as conn:
            for username in usernames:
                conn.execute("DELETE FROM mt_users WHERE username=?", (username,))
                delete_proxy_records(conn, username)
        if stored_primary in usernames:
            users = read_users(include_disabled=False) or read_users(include_disabled=True)
            if users:
                stat_set("primary_user", users[0]["username"])
        return apply_users_runtime()

    return False, "Неизвестное массовое действие"

def valid_client_ip(value):
    value = (value or "").strip()
    try:
        ipaddress.ip_address(value)
        return value
    except ValueError:
        return ""

def set_client_favorite(data):
    proxy = validate_username(data.get("proxy"))
    ip = valid_client_ip(data.get("ip"))
    if not proxy or not ip:
        return False, "Некорректный клиент"
    favorite = 1 if data.get("favorite") else 0
    now = int(time.time())
    with db() as conn:
        conn.execute(
            """
            INSERT INTO proxy_clients(proxy,ip,first_seen,last_seen,favorite)
            VALUES(?,?,?,?,?)
            ON CONFLICT(proxy,ip) DO UPDATE SET favorite=excluded.favorite
            """,
            (proxy, ip, now, now, favorite),
        )
        global_favorite = conn.execute(
            "SELECT COALESCE(MAX(favorite),0) value FROM proxy_clients WHERE ip=?",
            (ip,),
        ).fetchone()["value"]
        conn.execute(
            """
            INSERT INTO seen_ips(ip,favorite,first_seen,last_seen) VALUES(?,?,?,?)
            ON CONFLICT(ip) DO UPDATE SET favorite=excluded.favorite
            """,
            (ip, int(global_favorite or 0), now, now),
        )
    invalidate_stats_cache()
    return True, ""

def set_client_blocked(data):
    ip = valid_client_ip(data.get("ip"))
    if not ip:
        return False, "Некорректный IP"
    blocked = bool(data.get("blocked"))
    snapshot = access_rules_snapshot()
    with db() as conn:
        if blocked:
            conn.execute(
                "INSERT OR REPLACE INTO blocked(entry,mode,note,blocked_at) VALUES(?,'block',?,strftime('%s','now'))",
                (ip, ""),
            )
            conn.execute("DELETE FROM proxy_allowed WHERE entry=?", (ip,))
        else:
            conn.execute("DELETE FROM blocked WHERE entry=? AND mode='block'", (ip,))
    invalidate_stats_cache()
    ok, detail = apply_access_rules()
    if not ok:
        restore_access_rules_snapshot(snapshot)
        apply_access_rules()
    return ok, detail

def disconnect_client_ip(ip):
    ip = valid_client_ip(ip)
    if not ip:
        return False, "Некорректный IP"
    port = str(load_env().get("PROXY_PORT") or "8443")
    result = run_cmd(["ss", "-K", "dst", ip, "sport", "=", f":{port}"], timeout=12)
    detail = (result.stderr or result.stdout or "").strip()
    if result.returncode != 0 or "Operation not permitted" in detail:
        return False, detail or "Не удалось завершить соединение"
    return True, ""

def set_access_ip_action(data):
    ip = valid_client_ip(data.get("ip"))
    proxy = validate_username(data.get("proxy"))
    action = str(data.get("action") or "").strip().lower()
    if not ip:
        return False, "Некорректный IP"
    if action == "disconnect":
        return disconnect_client_ip(ip)
    if action in ("allow", "unallow", "favorite", "unfavorite") and not proxy:
        return False, "Не указан прокси пользователя"
    if action == "allow":
        with db() as conn:
            if not conn.execute("SELECT 1 FROM mt_users WHERE username=?", (proxy,)).fetchone():
                return False, "Прокси больше не существует"
    if action in ("favorite", "unfavorite"):
        return set_client_favorite({"proxy": proxy, "ip": ip, "favorite": action == "favorite"})

    now = int(time.time())
    snapshot = access_rules_snapshot()
    with db() as conn:
        if action == "block":
            conn.execute(
                "INSERT OR REPLACE INTO blocked(entry,mode,note,blocked_at) VALUES(?,'block',?,?)",
                (ip, "", now),
            )
            conn.execute("DELETE FROM proxy_allowed WHERE entry=?", (ip,))
        elif action == "unblock":
            conn.execute("DELETE FROM blocked WHERE entry=? AND mode='block'", (ip,))
        elif action == "allow":
            conn.execute("DELETE FROM blocked WHERE entry=? AND mode='block'", (ip,))
            conn.execute(
                "INSERT OR REPLACE INTO proxy_allowed(proxy,entry,note,allowed_at) VALUES(?,?,?,?)",
                (proxy, ip, "", now),
            )
        elif action == "unallow":
            conn.execute("DELETE FROM proxy_allowed WHERE proxy=? AND entry=?", (proxy, ip))
        else:
            return False, "Неизвестное действие"

    invalidate_stats_cache()
    ok, detail = apply_access_rules()
    if not ok:
        restore_access_rules_snapshot(snapshot)
        apply_access_rules()
    if ok and action == "block":
        disconnect_client_ip(ip)
    return ok, detail

def reset_client_traffic(data):
    proxy = validate_username(data.get("proxy"))
    ip = valid_client_ip(data.get("ip"))
    if not proxy or not ip:
        return False, "Некорректный клиент"
    with db() as conn:
        conn.execute(
            """
            UPDATE proxy_clients
            SET traffic_bytes=0,
                zero_since=?,
                traffic_day_bytes=0,
                traffic_week_bytes=0,
                traffic_month_bytes=0,
                traffic_day_stamp='',
                traffic_week_stamp='',
                traffic_month_stamp=''
            WHERE proxy=? AND ip=?
            """,
            (int(time.time()), proxy, ip),
        )
        conn.execute("DELETE FROM proxy_client_traffic_daily WHERE proxy=? AND ip=?", (proxy, ip))
    invalidate_stats_cache()
    return True, ""
