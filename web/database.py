"""SQLite storage, migrations, and persistent panel state."""
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from config import (
    BASE_DIR,
    DATA_DIR,
    DB_FILE,
    LEGACY_DB_FILES,
    LEGACY_DB_FILE,
    load_env,
    raw_secret_from_env,
    safe_int,
)

BOT_CLEANUP_DEFAULT_MINUTES = 5

BOT_CLEANUP_MIN_MINUTES = 1

BOT_CLEANUP_MAX_MINUTES = 10

def _unlink_sqlite_sidecars(path):
    for suffix in ("-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        try:
            candidate.unlink(missing_ok=True)
        except OSError:
            pass

def prepare_database_layout():
    """Copy the existing SQLite database into telemt/ before opening the panel."""
    BASE_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not os.getenv("MTPROTO_PANEL_CONTAINER") and not os.getenv("MTPROTO_CONTROLLER") and not (DATA_DIR.stat().st_mode & 0o1000):
        os.chmod(DATA_DIR, 0o700)
    if DB_FILE.exists():
        if DB_FILE.is_symlink() or not DB_FILE.is_file():
            raise RuntimeError("Canonical MTProto database is not a regular file")
        connection = sqlite3.connect(DB_FILE, timeout=5)
        try:
            result = connection.execute("PRAGMA quick_check").fetchone()
            if not result or result[0] != "ok":
                raise RuntimeError("Canonical MTProto database failed quick_check")
        finally:
            connection.close()
        return

    source_path = next((path for path in LEGACY_DB_FILES if path.exists() or path.is_symlink()), None)
    if source_path is None:
        return
    if source_path.is_symlink() or not source_path.is_file():
        raise RuntimeError("Legacy MTProto database is not a regular file")

    temp_path = DATA_DIR / f".mtproto.db.migrate.{os.getpid()}.{secrets.token_hex(4)}"
    source = destination = None
    try:
        source = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True, timeout=5)
        source.execute("PRAGMA busy_timeout=5000")
        destination = sqlite3.connect(temp_path, timeout=5)
        source.backup(destination)
        result = destination.execute("PRAGMA quick_check").fetchone()
        if not result or result[0] != "ok":
            raise RuntimeError("Migrated MTProto database failed quick_check")
        destination.close()
        destination = None
        source.close()
        source = None
        os.chmod(temp_path, 0o600)
        _unlink_sqlite_sidecars(DB_FILE)
        os.replace(temp_path, DB_FILE)
    finally:
        if destination is not None:
            destination.close()
        if source is not None:
            source.close()
        temp_path.unlink(missing_ok=True)
        _unlink_sqlite_sidecars(temp_path)

def finalize_database_layout():
    """Check and secure the new database; the updater retires old copies later."""
    if not DB_FILE.exists():
        raise RuntimeError("Canonical MTProto database was not created")
    check = sqlite3.connect(DB_FILE, timeout=5)
    try:
        result = check.execute("PRAGMA quick_check").fetchone()
        if not result or result[0] != "ok":
            raise RuntimeError("Canonical MTProto database failed quick_check")
    finally:
        check.close()
    if not os.getenv("MTPROTO_PANEL_CONTAINER") and not os.getenv("MTPROTO_CONTROLLER") and not (DATA_DIR.stat().st_mode & 0o1000):
        os.chmod(DATA_DIR, 0o700)
    os.chmod(DB_FILE, 0o600)

@contextmanager
def db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not os.getenv("MTPROTO_PANEL_CONTAINER") and not os.getenv("MTPROTO_CONTROLLER") and not (DATA_DIR.stat().st_mode & 0o1000):
        os.chmod(DATA_DIR, 0o700)
    conn = sqlite3.connect(DB_FILE, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def checkpoint_db():
    """Fold committed WAL pages into telemt/mtproto.db after an explicit flush."""
    if not DB_FILE.exists():
        return True
    conn = None
    try:
        conn = sqlite3.connect(DB_FILE, timeout=5)
        conn.execute("PRAGMA busy_timeout=5000")
        row = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        return not row or safe_int(row[0], 1) == 0
    except sqlite3.Error:
        return False
    finally:
        if conn is not None:
            conn.close()

DB_INIT_LOCK = threading.Lock()

DB_INITIALIZED = False

def read_users(include_disabled=True):
    with db() as conn:
        if include_disabled:
            rows = conn.execute(
                "SELECT username, secret, note, enabled, access_mode, created_at, updated_at, key_id, limits_json FROM mt_users ORDER BY created_at, username"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT username, secret, note, enabled, access_mode, created_at, updated_at, key_id, limits_json FROM mt_users WHERE enabled=1 ORDER BY created_at, username"
            ).fetchall()
    return [dict(row) for row in rows]

def primary_username():
    users = read_users(include_disabled=False) or read_users(include_disabled=True)
    if not users:
        return ""
    names = {user["username"] for user in users}
    stored = stat_get("primary_user", "")
    if stored in names:
        return stored
    username = users[0]["username"]
    stat_set("primary_user", username)
    return username

def primary_user():
    username = primary_username()
    users = read_users(include_disabled=False) or read_users(include_disabled=True)
    for user in users:
        if user["username"] == username:
            return user
    return users[0] if users else {"username": "proxy", "secret": secrets.token_hex(16), "note": "", "enabled": 1}

def _init_db_schema():
    with db() as conn:
        existing = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stats'").fetchone()
        conn.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS seen_ips (
                ip TEXT PRIMARY KEY,
                geo TEXT DEFAULT '',
                geo_lat REAL DEFAULT NULL,
                geo_lon REAL DEFAULT NULL,
                geo_ts INTEGER DEFAULT 0,
                provider TEXT DEFAULT '',
                provider_ts INTEGER DEFAULT 0,
                favorite INTEGER DEFAULT 0,
                first_seen INTEGER DEFAULT (strftime('%s','now')),
                last_seen INTEGER DEFAULT (strftime('%s','now'))
            );
            CREATE TABLE IF NOT EXISTS blocked (
                entry TEXT,
                mode TEXT DEFAULT 'block',
                blocked_at INTEGER DEFAULT (strftime('%s','now')),
                note TEXT DEFAULT '',
                PRIMARY KEY (entry, mode)
            );
            CREATE TABLE IF NOT EXISTS stats (
                key TEXT PRIMARY KEY,
                value TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS connect_visitors (
                visitor_id TEXT PRIMARY KEY,
                first_seen INTEGER DEFAULT (strftime('%s','now')),
                last_seen INTEGER DEFAULT (strftime('%s','now')),
                visits INTEGER DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS connection_profile_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id INTEGER DEFAULT 0,
                profile_name TEXT DEFAULT '',
                started_at INTEGER DEFAULT (strftime('%s','now')),
                ended_at INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS connection_profile_visitors (
                run_id INTEGER NOT NULL,
                visitor_id TEXT NOT NULL,
                first_seen INTEGER DEFAULT (strftime('%s','now')),
                last_seen INTEGER DEFAULT (strftime('%s','now')),
                visits INTEGER DEFAULT 1,
                PRIMARY KEY (run_id, visitor_id)
            );
            CREATE INDEX IF NOT EXISTS idx_connect_visitors_last_seen
                ON connect_visitors(last_seen);
            CREATE INDEX IF NOT EXISTS idx_connection_profile_visitors_last_seen
                ON connection_profile_visitors(last_seen);
            CREATE INDEX IF NOT EXISTS idx_connection_profile_runs_active
                ON connection_profile_runs(ended_at, id);
            CREATE INDEX IF NOT EXISTS idx_connection_profile_visitors_run
                ON connection_profile_visitors(run_id);
            CREATE TABLE IF NOT EXISTS panel_admin (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at INTEGER DEFAULT (strftime('%s','now'))
            );
            CREATE TABLE IF NOT EXISTS panel_sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at INTEGER DEFAULT (strftime('%s','now')),
                expires_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS mt_users (
                username TEXT PRIMARY KEY,
                secret TEXT NOT NULL,
                note TEXT DEFAULT '',
                enabled INTEGER DEFAULT 1,
                access_mode TEXT NOT NULL DEFAULT 'block',
                created_at INTEGER DEFAULT (strftime('%s','now')),
                updated_at INTEGER DEFAULT (strftime('%s','now'))
            );
            CREATE TABLE IF NOT EXISTS proxy_allowed (
                proxy TEXT NOT NULL,
                entry TEXT NOT NULL,
                note TEXT DEFAULT '',
                allowed_at INTEGER DEFAULT (strftime('%s','now')),
                PRIMARY KEY (proxy, entry)
            );
            CREATE TABLE IF NOT EXISTS proxy_clients (
                proxy TEXT NOT NULL,
                ip TEXT NOT NULL,
                first_seen INTEGER DEFAULT (strftime('%s','now')),
                last_seen INTEGER DEFAULT (strftime('%s','now')),
                total_seconds INTEGER DEFAULT 0,
                active_since INTEGER DEFAULT 0,
                favorite INTEGER DEFAULT 0,
                traffic_bytes INTEGER DEFAULT 0,
                zero_since INTEGER DEFAULT 0,
                traffic_day_bytes INTEGER DEFAULT 0,
                traffic_week_bytes INTEGER DEFAULT 0,
                traffic_month_bytes INTEGER DEFAULT 0,
                traffic_day_stamp TEXT DEFAULT '',
                traffic_week_stamp TEXT DEFAULT '',
                traffic_month_stamp TEXT DEFAULT '',
                PRIMARY KEY (proxy, ip)
            );
            CREATE TABLE IF NOT EXISTS proxy_client_traffic_daily (
                proxy TEXT NOT NULL,
                ip TEXT NOT NULL,
                day TEXT NOT NULL,
                bytes INTEGER DEFAULT 0,
                PRIMARY KEY (proxy, ip, day)
            );
            CREATE TABLE IF NOT EXISTS proxy_client_online_daily (
                proxy TEXT NOT NULL,
                ip TEXT NOT NULL,
                day TEXT NOT NULL,
                seconds INTEGER DEFAULT 0,
                PRIMARY KEY (proxy, ip, day)
            );
            CREATE TABLE IF NOT EXISTS report_minutes (
                minute INTEGER PRIMARY KEY,
                traffic INTEGER CHECK(traffic>=0),
                online INTEGER CHECK(online>=0)
            );
            CREATE INDEX IF NOT EXISTS idx_history_recent ON proxy_clients(last_seen DESC,proxy,ip);
            CREATE INDEX IF NOT EXISTS idx_history_proxy_recent ON proxy_clients(proxy,last_seen DESC,ip);
            CREATE TABLE IF NOT EXISTS ignored_clients (
                proxy TEXT NOT NULL,
                ip TEXT NOT NULL,
                ignored_at INTEGER DEFAULT (strftime('%s','now')),
                PRIMARY KEY (proxy, ip)
            );
            CREATE TABLE IF NOT EXISTS connection_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                payload TEXT NOT NULL,
                built_in INTEGER DEFAULT 0,
                created_at INTEGER DEFAULT (strftime('%s','now')),
                updated_at INTEGER DEFAULT (strftime('%s','now'))
            );
            CREATE TABLE IF NOT EXISTS connection_profile_schedule (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                profile_id INTEGER NOT NULL,
                profile_name TEXT NOT NULL,
                previous_payload TEXT NOT NULL,
                started_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL
            );
            """
        )
        from auth import prepare_sessions
        prepare_sessions(conn)
        try:
            conn.execute("SELECT note FROM blocked LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE blocked ADD COLUMN note TEXT DEFAULT ''")
        try:
            conn.execute("SELECT access_mode FROM mt_users LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE mt_users ADD COLUMN access_mode TEXT NOT NULL DEFAULT 'block'")
        try:
            conn.execute("SELECT geo_lat FROM seen_ips LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE seen_ips ADD COLUMN geo_lat REAL DEFAULT NULL")
        try:
            conn.execute("SELECT geo_lon FROM seen_ips LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE seen_ips ADD COLUMN geo_lon REAL DEFAULT NULL")
        try:
            conn.execute("SELECT provider FROM seen_ips LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE seen_ips ADD COLUMN provider TEXT DEFAULT ''")
        try:
            conn.execute("SELECT provider_ts FROM seen_ips LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE seen_ips ADD COLUMN provider_ts INTEGER DEFAULT 0")
        try:
            conn.execute("SELECT favorite FROM seen_ips LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE seen_ips ADD COLUMN favorite INTEGER DEFAULT 0")
        try:
            conn.execute("SELECT traffic_bytes FROM proxy_clients LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE proxy_clients ADD COLUMN traffic_bytes INTEGER DEFAULT 0")
        for column_sql in (
            "zero_since INTEGER DEFAULT 0",
            "traffic_day_bytes INTEGER DEFAULT 0",
            "traffic_week_bytes INTEGER DEFAULT 0",
            "traffic_month_bytes INTEGER DEFAULT 0",
            "traffic_day_stamp TEXT DEFAULT ''",
            "traffic_week_stamp TEXT DEFAULT ''",
            "traffic_month_stamp TEXT DEFAULT ''",
        ):
            column_name = column_sql.split()[0]
            try:
                conn.execute(f"SELECT {column_name} FROM proxy_clients LIMIT 1")
            except sqlite3.OperationalError:
                conn.execute(f"ALTER TABLE proxy_clients ADD COLUMN {column_sql}")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS proxy_client_traffic_daily (
                proxy TEXT NOT NULL,
                ip TEXT NOT NULL,
                day TEXT NOT NULL,
                bytes INTEGER DEFAULT 0,
                PRIMARY KEY (proxy, ip, day)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS proxy_client_online_daily (
                proxy TEXT NOT NULL,
                ip TEXT NOT NULL,
                day TEXT NOT NULL,
                seconds INTEGER DEFAULT 0,
                PRIMARY KEY (proxy, ip, day)
            )
            """
        )
        conn.execute("""CREATE TABLE IF NOT EXISTS proxy_key_traffic_daily (
            proxy TEXT NOT NULL, day TEXT NOT NULL, bytes INTEGER NOT NULL,
            PRIMARY KEY(proxy,day))""")
        if not conn.execute("SELECT 1 FROM stats WHERE key='key_traffic_migrated'").fetchone():
            conn.execute("""INSERT OR IGNORE INTO proxy_key_traffic_daily
                SELECT proxy,day,SUM(bytes) FROM proxy_client_traffic_daily GROUP BY proxy,day""")
            conn.execute("""INSERT OR IGNORE INTO proxy_key_traffic_daily
                SELECT proxy,'',MAX(0,SUM(traffic_bytes)-COALESCE(
                  (SELECT SUM(bytes) FROM proxy_key_traffic_daily t WHERE t.proxy=c.proxy),0))
                FROM proxy_clients c GROUP BY proxy""")
            conn.execute("INSERT INTO stats VALUES('key_traffic_migrated','1')")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(mt_users)")}
        if "key_id" not in columns:
            conn.execute("ALTER TABLE mt_users ADD COLUMN key_id TEXT")
        if "limits_json" not in columns:
            conn.execute("ALTER TABLE mt_users ADD COLUMN limits_json TEXT NOT NULL DEFAULT '{}'")
        conn.execute("UPDATE mt_users SET key_id=lower(hex(randomblob(16))) WHERE key_id IS NULL")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_mt_key_id ON mt_users(key_id)")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS assign_key_id AFTER INSERT ON mt_users
            WHEN NEW.key_id IS NULL BEGIN
                UPDATE mt_users SET key_id=lower(hex(randomblob(16))) WHERE username=NEW.username;
            END""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS immutable_key_id BEFORE UPDATE OF key_id ON mt_users
            WHEN OLD.key_id IS NOT NULL AND NEW.key_id IS NOT OLD.key_id BEGIN
                SELECT RAISE(ABORT, 'key_id is immutable');
            END""")
        row = conn.execute("SELECT COUNT(*) value FROM mt_users").fetchone()
        if not row or int(row["value"] or 0) == 0:
            env = load_env()
            conn.execute(
                "INSERT INTO mt_users(username,secret,note,enabled) VALUES(?,?,?,1)",
                ("proxy", raw_secret_from_env(env), "Основной прокси"),
            )
            conn.execute("INSERT OR REPLACE INTO stats(key,value) VALUES('primary_user','proxy')")
        access_migration = conn.execute(
            "SELECT value FROM stats WHERE key='proxy_access_v1'"
        ).fetchone()
        if not access_migration:
            legacy_mode_row = conn.execute(
                "SELECT value FROM stats WHERE key='access_mode'"
            ).fetchone()
            legacy_mode = legacy_mode_row["value"] if legacy_mode_row and legacy_mode_row["value"] in ("block", "allow") else "block"
            conn.execute("UPDATE mt_users SET access_mode=?", (legacy_mode,))
            legacy_allowed = conn.execute(
                "SELECT entry, COALESCE(note,'') note, blocked_at FROM blocked WHERE mode='allow'"
            ).fetchall()
            proxy_names = [row["username"] for row in conn.execute("SELECT username FROM mt_users").fetchall()]
            for proxy_name in proxy_names:
                for allowed in legacy_allowed:
                    conn.execute(
                        "INSERT OR IGNORE INTO proxy_allowed(proxy,entry,note,allowed_at) VALUES(?,?,?,?)",
                        (proxy_name, allowed["entry"], allowed["note"], allowed["blocked_at"]),
                    )
            conn.execute("DELETE FROM blocked WHERE mode='allow'")
            conn.execute("INSERT OR REPLACE INTO stats(key,value) VALUES('proxy_access_v1','1')")
        # Prior releases opted existing databases in unless explicitly disabled.
        for key in ("connect_analytics_enabled", "connect_geo_lookup_enabled"):
            conn.execute("INSERT OR IGNORE INTO stats(key,value) VALUES(?,?)", (key, "1" if existing else "0"))
        provider = conn.execute("SELECT value FROM stats WHERE key='geo_provider'").fetchone()
        if not provider or provider["value"] != "ipinfo_plain_v2":
            conn.execute("UPDATE seen_ips SET geo='', geo_lat=NULL, geo_lon=NULL, geo_ts=0")
            conn.execute("INSERT OR REPLACE INTO stats(key,value) VALUES('geo_provider','ipinfo_plain_v2')")
        cleanup_migration = conn.execute(
            "SELECT value FROM stats WHERE key='bot_cleanup_initialized_v1'"
        ).fetchone()
        if not cleanup_migration:
            conn.execute("INSERT OR REPLACE INTO stats(key,value) VALUES('bot_cleanup_enabled','0')")
            conn.execute(
                "INSERT OR REPLACE INTO stats(key,value) VALUES('bot_cleanup_minutes',?)",
                (str(BOT_CLEANUP_DEFAULT_MINUTES),),
            )
            conn.execute("INSERT OR REPLACE INTO stats(key,value) VALUES('bot_cleanup_initialized_v1','1')")
            conn.execute("DELETE FROM ignored_clients")
            conn.execute("UPDATE proxy_clients SET zero_since=0 WHERE COALESCE(traffic_bytes,0)=0")
        else:
            conn.execute("INSERT OR IGNORE INTO stats(key,value) VALUES('bot_cleanup_enabled','0')")
            conn.execute(
                "INSERT OR IGNORE INTO stats(key,value) VALUES('bot_cleanup_minutes',?)",
                (str(BOT_CLEANUP_DEFAULT_MINUTES),),
            )
        conn.execute("UPDATE blocked SET note='' WHERE note IN ('MTProto Panel','MT Proto Panel')")
        conn.execute(
            "UPDATE stats SET value='Стандарт' "
            "WHERE key='connection_profile_active_name' AND value='Текущие настройки'"
        )
        conn.execute(
            "UPDATE connection_profile_runs SET profile_name='Стандарт' "
            "WHERE profile_name='Текущие настройки'"
        )
        conn.execute(
            "UPDATE connection_profile_schedule SET profile_name='Стандарт' "
            "WHERE profile_name='Текущие настройки'"
        )
        conn.execute(
            "UPDATE stats SET value=(SELECT CAST(id AS TEXT) FROM connection_profiles "
            "WHERE built_in=1 ORDER BY id LIMIT 1) "
            "WHERE key='connection_profile_active_id' AND CAST(value AS INTEGER)=0 "
            "AND EXISTS(SELECT 1 FROM connection_profiles WHERE built_in=1)"
        )
        conn.execute(
            "UPDATE connection_profile_schedule SET profile_id=(SELECT id FROM connection_profiles "
            "WHERE built_in=1 ORDER BY id LIMIT 1) "
            "WHERE profile_id=0 AND profile_name='Стандарт' "
            "AND EXISTS(SELECT 1 FROM connection_profiles WHERE built_in=1)"
        )

def init_db():
    global DB_INITIALIZED
    if DB_INITIALIZED:
        return
    with DB_INIT_LOCK:
        if DB_INITIALIZED:
            return
        prepare_database_layout()
        _init_db_schema()
        finalize_database_layout()
        DB_INITIALIZED = True

def stat_get(key, default=""):
    with db() as conn:
        row = conn.execute("SELECT value FROM stats WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

def stat_set(key, value):
    with db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO stats(key,value) VALUES(?,?)",
            (key, str(value)),
        )

def connect_analytics_settings():
    analytics_enabled = str(stat_get("connect_analytics_enabled", "0") or "0").lower() in ("1", "true", "yes", "on")
    geo_enabled = str(stat_get("connect_geo_lookup_enabled", "0") or "0").lower() in ("1", "true", "yes", "on")
    retention_days = safe_int(stat_get("connect_visitor_retention_days", "0"), 0)
    if retention_days not in (0, 90, 180, 365):
        retention_days = 0
    return {"connectAnalyticsEnabled": analytics_enabled, "geoLookupEnabled": geo_enabled, "visitorRetentionDays": retention_days}

def save_connect_analytics_settings(analytics_enabled, geo_enabled, retention_days):
    if retention_days not in (0, 90, 180, 365):
        return False
    stat_set("connect_analytics_enabled", "1" if analytics_enabled else "0")
    stat_set("connect_geo_lookup_enabled", "1" if geo_enabled else "0")
    stat_set("connect_visitor_retention_days", retention_days)
    return True

def cleanup_connect_analytics(now=None):
    now = safe_int(now, int(time.time()))
    retention_days = connect_analytics_settings()["visitorRetentionDays"]
    if retention_days <= 0:
        return 0
    last_cleanup = safe_int(stat_get("connect_analytics_cleanup_at", "0"), 0)
    if now - last_cleanup < 86400:
        return 0
    cutoff = now - retention_days * 86400
    with db() as conn:
        removed = conn.execute("DELETE FROM connect_visitors WHERE last_seen<?", (cutoff,)).rowcount
        conn.execute("DELETE FROM connection_profile_visitors WHERE last_seen<?", (cutoff,))
    stat_set("connect_analytics_cleanup_at", now)
    return max(0, safe_int(removed, 0))

def record_connect_visit(visitor_id):
    if not connect_analytics_settings()["connectAnalyticsEnabled"]:
        return
    now = int(time.time())
    cleanup_connect_analytics(now)
    with db() as conn:
        conn.execute(
            """
            INSERT INTO connect_visitors(visitor_id,first_seen,last_seen,visits)
            VALUES(?,?,?,1)
            ON CONFLICT(visitor_id) DO UPDATE SET
                last_seen=excluded.last_seen,
                visits=connect_visitors.visits+1
            """,
            (visitor_id, now, now),
        )
        run = ensure_connection_profile_run(conn, now=now)
        conn.execute(
            """
            INSERT INTO connection_profile_visitors(run_id,visitor_id,first_seen,last_seen,visits)
            VALUES(?,?,?,?,1)
            ON CONFLICT(run_id,visitor_id) DO UPDATE SET
                last_seen=excluded.last_seen,
                visits=connection_profile_visitors.visits+1
            """,
            (run["id"], visitor_id, now, now),
        )

def connect_unique_visitors():
    with db() as conn:
        row = conn.execute("SELECT COUNT(*) value FROM connect_visitors").fetchone()
    return safe_int(row["value"] if row else 0, 0)

def connection_profile_identity(conn):
    active = conn.execute(
        "SELECT value FROM stats WHERE key='connection_profile_active_id'"
    ).fetchone()
    profile_id = safe_int(active["value"] if active else 0, 0)
    profile = conn.execute(
        "SELECT name FROM connection_profiles WHERE id=?",
        (profile_id,),
    ).fetchone() if profile_id else None
    stored_name = conn.execute(
        "SELECT value FROM stats WHERE key='connection_profile_active_name'"
    ).fetchone()
    fallback_name = connection_profile_name(stored_name["value"] if stored_name else "") or "Стандарт"
    return profile_id, (profile["name"] if profile else fallback_name)

def ensure_connection_profile_run(conn, now=None, profile_id=None, profile_name=None, force=False):
    now = safe_int(now, int(time.time()))
    if profile_id is None or profile_name is None:
        current_id, current_name = connection_profile_identity(conn)
        profile_id = current_id if profile_id is None else safe_int(profile_id, 0)
        profile_name = current_name if profile_name is None else str(profile_name or current_name)
    else:
        profile_id = safe_int(profile_id, 0)
        profile_name = str(profile_name or "Стандарт")
    run = conn.execute(
        "SELECT id,profile_id,profile_name,started_at FROM connection_profile_runs "
        "WHERE ended_at=0 ORDER BY id DESC LIMIT 1"
    ).fetchone()
    matches = run and safe_int(run["profile_id"], 0) == profile_id and str(run["profile_name"] or "") == profile_name
    if matches and not force:
        return run
    if run:
        conn.execute(
            "UPDATE connection_profile_runs SET ended_at=? WHERE id=?",
            (now, run["id"]),
        )
    cursor = conn.execute(
        "INSERT INTO connection_profile_runs(profile_id,profile_name,started_at,ended_at) VALUES(?,?,?,0)",
        (profile_id, profile_name, now),
    )
    return conn.execute(
        "SELECT id,profile_id,profile_name,started_at FROM connection_profile_runs WHERE id=?",
        (cursor.lastrowid,),
    ).fetchone()

def start_connection_profile_run(profile_id=None, profile_name=None):
    now = int(time.time())
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        ensure_connection_profile_run(
            conn,
            now=now,
            profile_id=profile_id,
            profile_name=profile_name,
            force=True,
        )

def connection_profile_run_filter(profile_id, profile_name, alias="r"):
    profile_id = safe_int(profile_id, 0)
    profile_name = connection_profile_name(profile_name) or "Стандарт"
    if profile_id:
        return (
            f"({alias}.profile_id=? OR ({alias}.profile_id=0 AND {alias}.profile_name=?))",
            (profile_id, profile_name),
        )
    return f"{alias}.profile_name=?", (profile_name,)

def connection_profile_view_totals(conn, profile_id, profile_name):
    where, params = connection_profile_run_filter(profile_id, profile_name)
    return conn.execute(
        "SELECT COUNT(DISTINCT v.visitor_id) unique_visitors,"
        "COALESCE(SUM(v.visits),0) total_views,MIN(v.first_seen) started_at "
        "FROM connection_profile_runs r "
        "LEFT JOIN connection_profile_visitors v ON v.run_id=r.id "
        f"WHERE {where}",
        params,
    ).fetchone()

def reset_connection_profile_views(profile_id, profile_name):
    where, params = connection_profile_run_filter(profile_id, profile_name)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "DELETE FROM connection_profile_visitors WHERE run_id IN ("
            "SELECT r.id FROM connection_profile_runs r "
            f"WHERE {where})",
            params,
        )

def bot_cleanup_settings():
    with db() as conn:
        rows = conn.execute(
            "SELECT key,value FROM stats WHERE key IN ('bot_cleanup_enabled','bot_cleanup_minutes')"
        ).fetchall()
    values = {row["key"]: row["value"] for row in rows}
    enabled = str(values.get("bot_cleanup_enabled") or "0").lower() in ("1", "true", "yes", "on")
    minutes = safe_int(values.get("bot_cleanup_minutes"), BOT_CLEANUP_DEFAULT_MINUTES)
    minutes = max(BOT_CLEANUP_MIN_MINUTES, min(BOT_CLEANUP_MAX_MINUTES, minutes))
    return enabled, minutes

def connection_profile_name(value):
    value = re.sub(r"\s+", " ", str(value or "").strip())
    if value.casefold() == "текущие настройки":
        return "Стандарт"
    if not value or len(value) > 48 or not re.fullmatch(r"[\w .а-яА-ЯёЁ()-]+", value, re.UNICODE):
        return ""
    return value
