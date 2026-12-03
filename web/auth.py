"""Panel password, session, and cookie authentication."""
import hashlib
import hmac
import http.cookies
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from config import load_env
from database import db

SESSION_COOKIE = "mtproto_panel_session"

CONNECT_VISITOR_COOKIE = "mtproto_connect_visitor"

SESSION_TTL = 60 * 60 * 24 * 30

SESSION_TOUCH_INTERVAL = 60 * 60

def panel_cookie_token(length=16):
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))

def panel_access_url(env):
    domain = (env.get("PANEL_DOMAIN") or env.get("SERVER_IP") or "").strip()
    name = (env.get("PANEL_COOKIE_NAME") or "").strip()
    value = (env.get("PANEL_COOKIE_VALUE") or "").strip()
    if not domain or not name or not value:
        return ""
    query = urllib.parse.urlencode({name: value})
    return f"https://{domain}/auth/login?{query}"

def panel_access_cookie_header(env):
    name = (env.get("PANEL_COOKIE_NAME") or "").strip()
    value = (env.get("PANEL_COOKIE_VALUE") or "").strip()
    if not name or not value:
        return ""
    return f"{name}={value}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=2147483647"

def connect_visitor_id(headers, client_address):
    cookie_value = read_cookie(headers.get("Cookie", ""), CONNECT_VISITOR_COOKIE)
    if re.fullmatch(r"[A-Za-z0-9_-]{20,80}", cookie_value or ""):
        return cookie_value
    forwarded = (headers.get("X-Real-IP") or headers.get("X-Forwarded-For") or "").split(",", 1)[0].strip()
    remote_ip = forwarded or (client_address[0] if client_address else "")
    fingerprint = "\n".join((
        remote_ip,
        (headers.get("User-Agent") or "")[:512],
        (headers.get("Accept-Language") or "")[:128],
    ))
    env = load_env()
    salt = (env.get("PANEL_COOKIE_VALUE") or env.get("TELEMT_SECRET") or "mtproto-panel-connect").encode("utf-8")
    return hmac.new(salt, fingerprint.encode("utf-8"), hashlib.sha256).hexdigest()[:40]

def has_admin():
    with db() as conn:
        row = conn.execute("SELECT 1 FROM panel_admin WHERE id=1").fetchone()
        return bool(row)

def hash_password(password):
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 240000)
    return "pbkdf2_sha256${}${}".format(salt.hex(), digest.hex())

def verify_password(stored, password):
    try:
        algo, salt_hex, digest_hex = stored.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), 240000)
        return hmac.compare_digest(digest.hex(), digest_hex)
    except Exception:
        return False

def create_session(user_id=1):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with db() as conn:
        conn.execute(
            "INSERT INTO panel_sessions(token,user_id,created_at,expires_at) VALUES(?,?,?,?)",
            (token, user_id, now, now + SESSION_TTL),
        )
    return token

def read_cookie(header, name):
    if not header:
        return ""
    cookie = http.cookies.SimpleCookie()
    try:
        cookie.load(header)
    except Exception:
        return ""
    morsel = cookie.get(name)
    return morsel.value if morsel else ""

def valid_session(token):
    if not token:
        return False
    now = int(time.time())
    with db() as conn:
        row = conn.execute(
            "SELECT user_id, expires_at FROM panel_sessions WHERE token=? AND expires_at>?",
            (token, now),
        ).fetchone()
        if not row:
            return False
        if int(row["expires_at"] or 0) < now + SESSION_TTL - SESSION_TOUCH_INTERVAL:
            conn.execute("UPDATE panel_sessions SET expires_at=? WHERE token=?", (now + SESSION_TTL, token))
        return True

def delete_session(token):
    if not token:
        return
    with db() as conn:
        conn.execute("DELETE FROM panel_sessions WHERE token=?", (token,))

def active_session_count():
    now = int(time.time())
    with db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) value FROM panel_sessions WHERE expires_at>?",
            (now,),
        ).fetchone()
        return int(row["value"] or 0) if row else 0

def reset_panel_sessions(user_id=1):
    with db() as conn:
        conn.execute("DELETE FROM panel_sessions")
    return create_session(user_id)
