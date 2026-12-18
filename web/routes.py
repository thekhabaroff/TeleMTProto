"""HTTP request handlers and panel routes."""
import time
from diagnostics import diagnostics_snapshot
from telemt import set_proxy_pause, set_limits
from limits import limits_payload
from stats import current_snapshot
import hmac
import ipaddress
import json
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from auth import (
    CONNECT_VISITOR_COOKIE,
    SESSION_COOKIE,
    SESSION_MAX,
    connect_visitor_id,
    create_session,
    delete_session,
    has_admin,
    hash_password,
    read_cookie,
    reset_panel_sessions,
    valid_session,
    verify_password,
)
from config import load_env, safe_int, validate_username
from database import (
    connection_profile_name,
    connect_analytics_settings,
    cleanup_connect_analytics,
    db,
    init_db,
    record_connect_visit,
    start_connection_profile_run,
    stat_set,
    save_connect_analytics_settings,
)
from settings import (
    access_payload,
    add_or_update_user,
    apply_connection_profile,
    bulk_user_action,
    cancel_connection_profile_schedule,
    connection_profile_snapshot,
    connection_profiles_payload,
    delete_connection_profile,
    delete_user,
    get_connection_profile,
    matching_connection_profile_id,
    regenerate_user,
    reset_client_traffic,
    reset_panel_access_cookie,
    save_connection_profile,
    schedule_applied_connection_profile,
    schedule_connection_profile,
    set_access_ip_action,
    set_bot_cleanup_settings,
    set_client_blocked,
    set_client_favorite,
    set_primary_user,
    settings_payload,
    update_admin_credentials,
    update_proxy_settings,
)
from stats import invalidate_stats_cache, proxy_client_page, stats_live_payload, stats_payload_cached, telegram_ping_snapshot
from metrics import server_metrics_payload
from history import FIELDS, SnapshotChanged, export_csv
from series import daily_series
from telemt import (
    access_rules_snapshot,
    apply_access_rules,
    flush_traffic_snapshot,
    proxy_container_state,
    restart_proxy,
    restore_access_rules_snapshot,
    validate_entry,
)
from updates import (
    PANEL_VERSION,
    public_mtproto_version,
    update_service,
    update_telemt_service,
    version_payload,
)

import os
import auth
import policy as hp
import client as ipc
import hashlib

HTML_PAGE = Path(__file__).with_name("index.html").read_text(encoding="utf-8")

ASSETS = {}
for filename in (
    'connect.js', 'charts.js', 'preferences.js', 'panel.js', 'tables.js', 'marketing.js',
    'panel.css', 'navigation.css', 'statistics.css', 'tables.css', 'access.css',
    'marketing.css', 'settings.css', 'dialogs.css', 'responsive.css',
):
    content = Path(__file__).with_name(filename).read_bytes()
    path = "/assets/" + filename
    ASSETS[path] = content
    HTML_PAGE = HTML_PAGE.replace(path+'"',path+"?v="+hashlib.sha256(content).hexdigest()[:16]+'"')


class Handler(BaseHTTPRequestHandler):
    server_version = "MTProtoPanel/1.0"

    def log_message(self, *_args):
        return

    def parsed(self):
        return urllib.parse.urlparse(self.path)

    def send_json(self, payload, status=200, cookie=None):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("X-MTProto-Panel-Version", PANEL_VERSION)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", str(len(data)))
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def send_html(self):
        version = public_mtproto_version()
        import html
        page = HTML_PAGE.replace("__PANEL_VERSION__", html.escape(version, quote=True))
        data = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("X-MTProto-Panel-Version", PANEL_VERSION)
        self.send_header("Content-Length", str(len(data)))
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def send_disk_html(self, file_path):
        try:
            data = Path(file_path).read_bytes()
        except OSError:
            self.send_json({"error": "Не найдено"}, 404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("X-Robots-Tag", "noindex, nofollow, noarchive")
        self.send_header("Content-Length", str(len(data)))
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def session_token(self):
        return read_cookie(self.headers.get("Cookie", ""), SESSION_COOKIE)

    def authenticated(self):
        return has_admin() and valid_session(self.session_token())

    def require_auth(self):
        if self.authenticated():
            return True
        self.send_json({"error": "Нужен вход в панель"}, 401)
        return False

    def do_GET(self):
        try:
            self.handle_get()
        except ipc.Unavailable as exc:
            self.send_json({"error":str(exc)},503)

    def handle_get(self):
        init_db()
        path = self.parsed().path
        if path in ASSETS:
            data = ASSETS[path]
            self.send_response(200)
            self.send_header("Content-Type", ("text/css" if path.endswith(".css") else "text/javascript") + "; charset=utf-8")
            self.send_header("Cache-Control", "private, no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/healthz":
            self.send_json({"ok": True})
            return
        if path == "/connect":
            self.send_disk_html("/var/www/html/connect.html")
            return
        if path in ("/__telemtproto_cover", "/__mtproto_cover"):
            self.send_disk_html("/var/www/html/mtproto-cover/index.html")
            return
        if path in ("/", "/auth/login", "/setup"):
            self.send_html()
            return
        if path == "/api/bootstrap":
            proxy_running, proxy_health = proxy_container_state()
            self.send_json({
                "csrf": hp.csrf_token(self.session_token()),
                "setupRequired": not has_admin(),
                "authenticated": self.authenticated(),
                "name": load_env().get("PROXY_NAME") or "MTProto Proxy",
                "logoUrl": load_env().get("PROXY_LOGO_URL", ""),
                "running": proxy_running,
                "proxyHealth": proxy_health,
            })
            return
        if path == "/api/limits":
            if self.require_auth():
                name = urllib.parse.parse_qs(self.parsed().query).get("username", [""])[0]
                result = limits_payload(name)
                self.send_json(result or {"error": "Ключ не найден"}, 200 if result else 404)
            return
        if path == "/api/diagnostics":
            if self.require_auth():
                self.send_json(diagnostics_snapshot(int(time.time())))
            return
        if path == "/api/stats":
            if not self.require_auth():
                return
            query = urllib.parse.parse_qs(self.parsed().query)
            self.send_json(current_snapshot())
            return
        if path == "/api/stats/live":
            if not self.require_auth():
                return
            self.send_json(stats_live_payload())
            return
        if path == "/api/server/metrics":
            if not self.require_auth():
                return
            self.send_json(server_metrics_payload())
            return
        if path == "/api/service/ping":
            if not self.require_auth():
                return
            sample = current_snapshot()
            self.send_json({k: sample[k] for k in (
                "telegramPingMs", "telegramPingCheckedAt", "running", "proxyHealth",
                "ready", "paused", "revision", "uptime", "uptimeSeconds", "sampledAt", "stale",
            )})
            return
        if path in ("/api/stats/clients", "/api/access", "/api/stats/series"):
            if not self.require_auth():
                return
            query = urllib.parse.parse_qs(self.parsed().query)

            def value(name, default=""):
                return query.get(name, [default])[0]

            def filters(prefix=""):
                return {
                    "page": value(prefix+"page", "1"),
                    "q": value(prefix+"q"),
                    "status": value(prefix+"status", "all"),
                    "sort": value(prefix+"sort", "activeSince"),
                    "dir": value(prefix+"dir", "desc"),
                    "snapshotId": value("snapshotId"),
                    "fields": {k: value(prefix+"filter_"+k) for k in FIELDS},
                }

            try:
                if path == "/api/stats/series":
                    days = int(value("days", "30"))
                    points = daily_series(value("metric", "traffic"), days, "local")
                    with db() as conn:
                        since = conn.execute(
                            "SELECT date(MIN(minute)*60,'unixepoch','localtime') FROM report_minutes"
                        ).fetchone()[0]
                    self.send_json({"points": points, "since": since})
                elif path == "/api/stats/clients":
                    args = filters()
                    args["exactIp"] = value("exactIp")
                    self.send_json(proxy_client_page(value("proxy"), value("group"), args["page"], args))
                else:
                    group = value("group", "all")
                    other = filters("fav_") if group == "regular" else None
                    self.send_json(access_payload(value("page", "1"), group, filters(), other))
            except SnapshotChanged:
                self.send_json({"error": "Данные изменились. Обновите результаты."}, 409)
            except ValueError:
                self.send_json({"error": "Проверьте параметры отчёта"}, 400)
            return
        if path == "/api/access/conflicts":
            if not self.require_auth():
                return
            query = urllib.parse.parse_qs(self.parsed().query)
            entry = validate_entry(query.get("entry", [""])[0])
            mode = query.get("mode", [""])[0]
            proxy = validate_username(query.get("proxy", [""])[0]) if mode == "allow" else ""
            if not entry or mode not in ("block", "allow") or (mode == "allow" and not proxy):
                self.send_json({"error": "Укажите корректные данные правила"}, 400)
                return
            candidate = ipaddress.ip_network(entry, strict=False)
            with db() as conn:
                if mode == "block":
                    rows = conn.execute("SELECT proxy,entry FROM proxy_allowed").fetchall()
                else:
                    rows = conn.execute("SELECT '' proxy,entry FROM blocked WHERE mode='block'").fetchall()
            conflicts = []
            for row in rows:
                try:
                    existing = ipaddress.ip_network(row["entry"], strict=False)
                    if candidate.version == existing.version and candidate.overlaps(existing):
                        conflicts.append({"entry": row["entry"], "proxy": row["proxy"], "exact": row["entry"] == entry})
                except ValueError:
                    continue
            self.send_json({"conflicts": conflicts})
            return
        if path == "/api/settings":
            if not self.require_auth():
                return
            self.send_json(settings_payload())
            return
        if path == "/api/connection-profiles":
            if not self.require_auth():
                return
            self.send_json(connection_profiles_payload())
            return
        if path in ("/api/backups", "/api/notifications"):
            if self.require_auth():
                self.send_json(ipc.request("backups" if path == "/api/backups" else "notify-status", {}))
            return
        if path == "/api/sessions":
            if self.require_auth():
                self.send_json({"sessions": auth.sessions(self.session_token())})
            return
        if path == "/api/service/version":
            if not self.require_auth():
                return
            query = urllib.parse.parse_qs(self.parsed().query)
            self.send_json(version_payload(force=query.get("force", ["0"])[0] == "1"))
            return
        self.send_json({"error": "Не найдено"}, 404)

    def do_POST(self):
        init_db()
        path = self.parsed().path
        try:
            self.handle_post(path)
        except ipc.Unavailable as exc:
            self.send_json({"error":str(exc)},503)
        except hp.RequestError as exc:
            self.close_connection = True
            self.send_json({"error": str(exc)}, exc.status)

    def handle_post(self, path):
        public = path == "/api/public/connect-view"
        internal = path == "/api/internal/traffic/flush"
        signing_in = path in ("/api/setup", "/api/login")
        if public:
            hp.visit_gate.attempt()
        elif not internal:
            env = load_env()
            if not signing_in and path != "/api/logout" and not self.require_auth():
                return
            hp.check_browser(self.headers, env.get("PANEL_DOMAIN") or env.get("SERVER_IP"), self.session_token())
            if signing_in:
                hp.login_gate.attempt()
        self.connection.settimeout(12)
        large = path.startswith("/api/connection-profiles/") or path == "/api/settings/proxy"
        limit = 4096 if public else (2097152 if large else 65536)
        data = {} if internal else hp.read_json(self, limit)
        if signing_in or path == "/api/settings/admin":
            if any(not isinstance(data.get(k, ""), str) for k in ("username","password")):
                raise hp.RequestError(400, "Проверьте логин и пароль")
        if path in ("/api/settings/admin", "/api/panel-cookie/reset", "/api/service/telemt/update") and not valid_session(self.session_token(), recent=True):
            password = data.pop("currentPassword", "")
            if not isinstance(password, str) or not password:
                raise hp.RequestError(428, "Подтвердите пароль администратора")
            hp.login_gate.attempt()
            with db() as conn:
                existing = conn.execute("SELECT password_hash FROM panel_admin WHERE id=1").fetchone()
            if not existing or not verify_password(existing[0],password):
                raise hp.RequestError(403, "Неверный пароль")
            hp.login_gate.reset()
        if path == "/api/internal/traffic/flush":
            remote = self.client_address[0] if self.client_address else ""
            try:
                expected = Path(ipc.FLUSH_KEY).read_text().strip() if ipc.RESTRICTED else ""
            except OSError:
                expected = ""
            supplied = (self.headers.get("X-MTProto-Panel-Token") or "").strip()
            try:
                local_request = ipaddress.ip_address(remote).is_loopback
            except ValueError:
                local_request = False
            if not local_request or not expected or not supplied.isascii() or not hmac.compare_digest(supplied, expected):
                self.send_json({"error": "Доступ запрещён"}, 403)
                return
            payload = flush_traffic_snapshot()
            self.send_json({"ok": True, "trafficTotal": payload.get("trafficTotal", 0)})
            return
        if path == "/api/public/connect-view":
            cleanup_connect_analytics()
            if not connect_analytics_settings()["connectAnalyticsEnabled"]:
                clear_cookie = f"{CONNECT_VISITOR_COOKIE}=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0"
                self.send_json({"ok": True, "tracked": False}, cookie=clear_cookie)
                return
            visitor_id = connect_visitor_id(self.headers, self.client_address)
            record_connect_visit(visitor_id)
            self.send_json(
                {"ok": True},
                cookie=f"{CONNECT_VISITOR_COOKIE}={visitor_id}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=63072000",
            )
            return
        if path == "/api/setup":
            if has_admin():
                self.send_json({"error": "Администратор уже создан"}, 409)
                return
            username = (data.get("username") or "").strip()
            password = data.get("password") or ""
            if len(username) < 3 or len(password) < 15:
                self.send_json({"error": "Логин от 3 символов, пароль от 15 символов"}, 400)
                return
            try:
                with db() as conn:
                    conn.execute(
                        "INSERT INTO panel_admin(id,username,password_hash) VALUES(1,?,?)",
                        (username, hash_password(password)),
                    )
            except sqlite3.IntegrityError:
                self.send_json({"error": "Администратор уже создан"}, 409)
                return
            hp.login_gate.reset()
            token = create_session(1, self.headers.get("User-Agent",""))
            self.send_json({"ok": True, "authenticated": True}, cookie=f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age={SESSION_MAX}")
            return
        if path == "/api/login":
            username = (data.get("username") or "").strip()
            password = data.get("password") or ""
            if not auth.authenticate(username,password):
                self.send_json({"error": "Неверный логин или пароль"}, 401)
                return
            hp.login_gate.reset()
            token = create_session(1, self.headers.get("User-Agent",""))
            self.send_json({"ok": True}, cookie=f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age={SESSION_MAX}")
            return
        if path == "/api/logout":
            delete_session(self.session_token())
            self.send_json({"ok": True}, cookie=f"{SESSION_COOKIE}=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0")
            return
        if not self.require_auth():
            return
        valid_session(self.session_token(), touch=True)
        if path in ("/api/backups/create", "/api/notifications/test"):
            self.send_json(ipc.request("backup" if path.endswith("create") else "notify-test", {}))
            return
        if path in ("/api/backups/verify","/api/backups/plan"):
            self.send_json(ipc.request(path.split("/")[-1], {"id":data.get("id")}))
            return
        if path == "/api/session/revoke":
            auth.revoke_session(self.session_token(), data.get("id"))
            self.send_json({"sessions": auth.sessions(self.session_token())})
            return
        if path == "/api/panel-link":
            self.send_json({"url": auth.panel_access_url(load_env())})
            return
        if path == "/api/proxy-link":
            from database import read_users
            from telemt import user_payload
            item = next((u for u in read_users(include_disabled=True) if u["username"] == data.get("proxy")), None)
            if not item:
                raise hp.RequestError(404, "Прокси не найден")
            self.send_json({"url": user_payload(item, load_env(), include_link=True)["displayUrl"]})
            return
        if path == "/api/limits":
            result = set_limits(data.get("key_id"), data.get("values"))
            self.send_json(result, 200 if result["ok"] else 400)
            return
        if path == "/api/service/pause":
            result = set_proxy_pause(data.get("paused"), data.get("revision"))
            invalidate_stats_cache()
            self.send_json(result, 200 if result["ok"] else 409)
            return
        if path == "/api/history/export":
            chunks = export_csv(data, data.get("sort"), data.get("snapshotId"))
            try:
                header = next(chunks)
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="history.csv"')
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.close_connection = True
                self.end_headers()
                self.wfile.write(header)
                for chunk in chunks:
                    self.wfile.write(chunk)
            except SnapshotChanged:
                self.send_json({"error": "Данные изменились. Обновите результаты."}, 409)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True
            finally:
                chunks.close()
            return
        if path == "/api/session/reset":
            token = reset_panel_sessions(1)
            self.send_json(
                {"ok": True, "activeSessions": 1},
                cookie=f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age={SESSION_MAX}",
            )
            return
        if path == "/api/panel-cookie/reset":
            payload, cookie, error = reset_panel_access_cookie()
            if error:
                self.send_json({"error": error}, 500)
                return
            self.send_json({"ok": True, "settings": payload}, cookie=cookie)
            return
        if path == "/api/access/proxy/mode":
            proxy = validate_username(data.get("proxy"))
            mode = data.get("mode")
            if not proxy:
                self.send_json({"error": "Не указан прокси"}, 400)
                return
            if mode not in ("block", "allow"):
                self.send_json({"error": "Неизвестный режим"}, 400)
                return
            with db() as conn:
                row = conn.execute("SELECT access_mode FROM mt_users WHERE username=?", (proxy,)).fetchone()
                if not row:
                    self.send_json({"error": "Прокси не найден"}, 404)
                    return
                previous_mode = row["access_mode"] if row["access_mode"] in ("block", "allow") else "block"
                conn.execute(
                    "UPDATE mt_users SET access_mode=?, updated_at=strftime('%s','now') WHERE username=?",
                    (mode, proxy),
                )
            ok, err = apply_access_rules()
            if not ok:
                with db() as conn:
                    conn.execute("UPDATE mt_users SET access_mode=? WHERE username=?", (previous_mode, proxy))
                apply_access_rules()
            invalidate_stats_cache()
            self.send_json({"ok": ok, "error": err} if not ok else {"ok": True, "proxy": proxy, "mode": mode}, 200 if ok else 500)
            return
        if path == "/api/access/bot-cleanup":
            ok, err, cleanup = set_bot_cleanup_settings(data)
            self.send_json(
                {"ok": True, "botCleanup": cleanup} if ok else {"error": err},
                200 if ok else 400,
            )
            return
        if path == "/api/access/add":
            entry = validate_entry(data.get("entry"))
            if not entry:
                self.send_json({"error": "Введите корректный IP или CIDR"}, 400)
                return
            mode = data.get("mode") or "block"
            if mode not in ("block", "allow"):
                self.send_json({"error": "Неизвестный список доступа"}, 400)
                return
            note = (data.get("note") or "").strip()
            proxy = validate_username(data.get("proxy")) if mode == "allow" else ""
            if mode == "allow" and not proxy:
                self.send_json({"error": "Выберите прокси для разрешённого адреса"}, 400)
                return
            snapshot = access_rules_snapshot()
            with db() as conn:
                if mode == "allow":
                    exists = conn.execute("SELECT 1 FROM mt_users WHERE username=?", (proxy,)).fetchone()
                    if not exists:
                        self.send_json({"error": "Прокси не найден"}, 404)
                        return
                    conn.execute("DELETE FROM blocked WHERE entry=? AND mode='block'", (entry,))
                    conn.execute(
                        "INSERT OR REPLACE INTO proxy_allowed(proxy,entry,note,allowed_at) VALUES(?,?,?,strftime('%s','now'))",
                        (proxy, entry, note),
                    )
                else:
                    conn.execute(
                        "INSERT OR REPLACE INTO blocked(entry,mode,note,blocked_at) VALUES(?,'block',?,strftime('%s','now'))",
                        (entry, note),
                    )
                    conn.execute("DELETE FROM proxy_allowed WHERE entry=?", (entry,))
            invalidate_stats_cache()
            ok, err = apply_access_rules()
            if not ok:
                restore_access_rules_snapshot(snapshot)
                apply_access_rules()
            self.send_json({"ok": ok, "error": err} if not ok else {"ok": True}, 200 if ok else 500)
            return
        if path == "/api/access/remove":
            entry = (data.get("entry") or "").strip()
            mode = data.get("mode") or "block"
            if mode not in ("block", "allow"):
                self.send_json({"error": "Неизвестный список доступа"}, 400)
                return
            proxy = validate_username(data.get("proxy")) if mode == "allow" else ""
            if mode == "allow" and not proxy:
                self.send_json({"error": "Не указан прокси"}, 400)
                return
            snapshot = access_rules_snapshot()
            with db() as conn:
                if mode == "allow":
                    conn.execute("DELETE FROM proxy_allowed WHERE proxy=? AND entry=?", (proxy, entry))
                else:
                    conn.execute("DELETE FROM blocked WHERE entry=? AND mode='block'", (entry,))
            invalidate_stats_cache()
            ok, err = apply_access_rules()
            if not ok:
                restore_access_rules_snapshot(snapshot)
                apply_access_rules()
            self.send_json({"ok": ok, "error": err} if not ok else {"ok": True}, 200 if ok else 500)
            return
        if path == "/api/access/clear":
            mode = data.get("mode") or "block"
            if mode not in ("block", "allow"):
                self.send_json({"error": "Неизвестный список доступа"}, 400)
                return
            proxy = validate_username(data.get("proxy")) if mode == "allow" else ""
            if mode == "allow" and not proxy:
                self.send_json({"error": "Не указан прокси"}, 400)
                return
            snapshot = access_rules_snapshot()
            with db() as conn:
                if mode == "allow":
                    conn.execute("DELETE FROM proxy_allowed WHERE proxy=?", (proxy,))
                else:
                    conn.execute("DELETE FROM blocked WHERE mode='block'")
            invalidate_stats_cache()
            ok, err = apply_access_rules()
            if not ok:
                restore_access_rules_snapshot(snapshot)
                apply_access_rules()
            self.send_json({"ok": ok, "error": err} if not ok else {"ok": True}, 200 if ok else 500)
            return
        if path == "/api/access/ip/action":
            ok, err = set_access_ip_action(data)
            self.send_json({"ok": ok, "error": err} if not ok else {"ok": True}, 200 if ok else 400)
            return
        if path == "/api/settings/privacy":
            prior = connect_analytics_settings()
            retention_days = safe_int(data.get("visitorRetentionDays", prior["visitorRetentionDays"]), -1)
            if retention_days not in (0, 90, 180, 365):
                self.send_json({"error": "Выберите срок хранения из списка"}, 400)
                return
            raw_geo_enabled = data.get("geoLookupEnabled", prior["geoLookupEnabled"])
            geo_enabled = raw_geo_enabled is True or str(raw_geo_enabled).strip().lower() in ("1", "true", "yes", "on")
            raw_analytics_enabled = data.get("connectAnalyticsEnabled", prior["connectAnalyticsEnabled"])
            analytics_enabled = raw_analytics_enabled is True or str(raw_analytics_enabled).strip().lower() in ("1", "true", "yes", "on")
            if not save_connect_analytics_settings(analytics_enabled, geo_enabled, retention_days):
                self.send_json({"error": "Не удалось сохранить настройки аналитики"}, 400)
                return
            self.send_json({"ok": True, "settings": settings_payload()})
            return
        if path == "/api/settings/proxy":
            schedule_enabled = bool(data.get("profileScheduleEnabled"))
            schedule_days = safe_int(data.get("profileScheduleDays"), 0)
            reset_profile_views = schedule_enabled and bool(data.get("profileResetViews"))
            if schedule_enabled and not 1 <= schedule_days <= 365:
                self.send_json({"error": "Срок должен быть от 1 до 365 дней"}, 400)
                return
            ok, err = update_proxy_settings(data)
            if ok:
                preferred_id = safe_int(data.get("profileId"), 0)
                if schedule_enabled:
                    ok, err = schedule_applied_connection_profile(
                        preferred_id,
                        data.get("profileName"),
                        schedule_days,
                        reset_views=reset_profile_views,
                    )
                else:
                    cancel_connection_profile_schedule()
                    active_id = matching_connection_profile_id(connection_profile_snapshot(), preferred_id)
                    active = get_connection_profile(active_id) if active_id else None
                    requested_name = connection_profile_name(data.get("profileName"))
                    active_name = active["name"] if active else (requested_name or "Стандарт")
                    stat_set("connection_profile_active_id", active_id)
                    stat_set("connection_profile_active_name", active_name)
                    start_connection_profile_run(
                        active_id,
                        active_name,
                    )
                    invalidate_stats_cache()
            self.send_json(
                {"ok": ok, "error": err}
                if not ok
                else {"ok": True, "settings": settings_payload(), **connection_profiles_payload()},
                200 if ok else 400,
            )
            return
        if path == "/api/connection-profiles/save":
            ok, err, profile_id = save_connection_profile(data)
            self.send_json({"ok": True, "profileId": profile_id, **connection_profiles_payload()} if ok else {"error": err}, 200 if ok else 400)
            return
        if path == "/api/connection-profiles/apply":
            ok, err = apply_connection_profile(data.get("profileId"))
            if ok:
                cancel_connection_profile_schedule()
                invalidate_stats_cache()
            self.send_json({"ok": True, "settings": settings_payload(), **connection_profiles_payload()} if ok else {"error": err}, 200 if ok else 400)
            return
        if path == "/api/connection-profiles/load":
            profile = get_connection_profile(data.get("profileId"))
            self.send_json({"ok": True, "profile": profile} if profile else {"error": "Профиль не найден"}, 200 if profile else 404)
            return
        if path == "/api/connection-profiles/schedule":
            ok, err = schedule_connection_profile(
                data.get("profileId"),
                data.get("days"),
                reset_views=bool(data.get("resetViews")),
            )
            if ok:
                invalidate_stats_cache()
            self.send_json({"ok": True, "settings": settings_payload(), **connection_profiles_payload()} if ok else {"error": err}, 200 if ok else 400)
            return
        if path == "/api/connection-profiles/schedule/cancel":
            ok, err = cancel_connection_profile_schedule()
            self.send_json({"ok": True, **connection_profiles_payload()} if ok else {"error": err}, 200 if ok else 400)
            return
        if path == "/api/connection-profiles/delete":
            ok, err = delete_connection_profile(data.get("profileId"))
            self.send_json({"ok": True, **connection_profiles_payload()} if ok else {"error": err}, 200 if ok else 400)
            return
        if path == "/api/settings/admin":
            ok, err = update_admin_credentials(data)
            self.send_json({"ok": ok, "error": err} if not ok else {"ok": True}, 200 if ok else 400)
            return
        if path == "/api/settings/user/upsert":
            ok, err = add_or_update_user(data, data.get("existing"))
            self.send_json({"ok": ok, "error": err} if not ok else {"ok": True, "settings": settings_payload()}, 200 if ok else 400)
            return
        if path == "/api/settings/user/delete":
            ok, err = delete_user(data.get("username"))
            self.send_json({"ok": ok, "error": err} if not ok else {"ok": True}, 200 if ok else 400)
            return
        if path == "/api/settings/user/regenerate":
            ok, err = regenerate_user(data.get("username"))
            self.send_json({"ok": ok, "error": err} if not ok else {"ok": True, "settings": settings_payload()}, 200 if ok else 400)
            return
        if path == "/api/settings/user/primary":
            ok, err = set_primary_user(data.get("username"))
            self.send_json({"ok": ok, "error": err} if not ok else {"ok": True}, 200 if ok else 400)
            return
        if path == "/api/settings/users/bulk":
            ok, err = bulk_user_action(data)
            payload = {"ok": True, "settings": settings_payload()} if ok and data.get("action") == "regenerate" else {"ok": True}
            self.send_json({"ok": ok, "error": err} if not ok else payload, 200 if ok else 400)
            return
        if path == "/api/stats/client/favorite":
            ok, err = set_client_favorite(data)
            self.send_json({"ok": ok, "error": err} if not ok else {"ok": True}, 200 if ok else 400)
            return
        if path == "/api/stats/client/block":
            ok, err = set_client_blocked(data)
            self.send_json({"ok": ok, "error": err} if not ok else {"ok": True}, 200 if ok else 400)
            return
        if path == "/api/stats/client/traffic/reset":
            ok, err = reset_client_traffic(data)
            self.send_json({"ok": ok, "error": err} if not ok else {"ok": True}, 200 if ok else 400)
            return
        if path == "/api/service/restart":
            ok, detail = restart_proxy()
            self.send_json({"ok": ok, "error": detail} if not ok else {"ok": True}, 200 if ok else 500)
            return
        if path == "/api/service/update":
            ok, detail = update_service()
            self.send_json({"ok": ok, "error": detail} if not ok else {"ok": True}, 200 if ok else 409)
            return
        if path == "/api/service/telemt/update":
            ok, detail = update_telemt_service()
            self.send_json({"ok": ok, "error": detail} if not ok else {"ok": True}, 200 if ok else 500)
            return
        self.send_json({"error": "Не найдено"}, 404)
