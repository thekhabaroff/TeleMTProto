"""Environment configuration and managed file helpers."""
import os
import re
import secrets
import shlex
import subprocess
import tempfile
from pathlib import Path

BASE_DIR = Path("/opt/mtproto")

ENV_FILE = BASE_DIR / ".env"

DATA_DIR = BASE_DIR / "data"

LEGACY_DB_FILE = BASE_DIR / "mtproto.db"

DB_FILE = DATA_DIR / "mtproto.db"

def _decode_env_value(raw):
    raw = raw.strip()
    if not raw:
        return ""
    if len(raw) >= 2 and raw[0] == "'" and raw[-1] == "'":
        return raw[1:-1].replace("'\"'\"'", "'")
    if len(raw) < 4096:
        try:
            parsed = shlex.split(f"VALUE={raw}", comments=False, posix=True)
            if parsed and parsed[0].startswith("VALUE="):
                return parsed[0].split("=", 1)[1]
        except Exception:
            pass
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        return raw[1:-1]
    return raw

def load_env():
    data = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            data[key.strip()] = _decode_env_value(value)
    return data

def valid_raw_secret(value):
    value = (value or "").strip().lower()
    return len(value) == 32 and all(ch in "0123456789abcdef" for ch in value)

def raw_secret_from_env(env):
    raw = (env.get("TELEMT_SECRET") or "").strip().lower()
    if valid_raw_secret(raw):
        return raw
    fake = (env.get("PROXY_SECRET") or "").strip().lower()
    if fake.startswith("ee") and len(fake) >= 34 and valid_raw_secret(fake[2:34]):
        return fake[2:34]
    if valid_raw_secret(fake):
        return fake
    return secrets.token_hex(16)

def run_cmd(cmd, timeout=5):
    try:
        return subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    except Exception as exc:
        class Result:
            returncode = 1
            stdout = ""
            stderr = str(exc)
        return Result()

def atomic_write_file(path, content, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        info = path.lstat()
        if path.is_symlink() or not path.is_file() or info.st_nlink != 1:
            raise RuntimeError(f"unsafe managed file: {path}")
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        fd = -1
        os.replace(temp_name, path)
        os.chmod(path, mode)
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass

def assert_managed_file(path):
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        return
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise RuntimeError(f"unsafe managed file: {path}")

def assert_existing_compose(path):
    path = Path(path)
    assert_managed_file(path)
    if not path.exists():
        return
    text = path.read_text(encoding="utf-8")
    required = ("container_name: telemt", "ghcr.io/telemt/telemt:")
    if any(item not in text for item in required):
        raise RuntimeError("foreign Compose file at the MTProto project path")
    volume_match = re.search(
        r"(?m)^[ ]+name:\s*(\$\{TELEMT_DATA_VOLUME:-mtproto-telemt-data\}|mtproto-telemt-data|dfc-mtproto-telemt-data)\s*$",
        text,
    )
    if not volume_match:
        raise RuntimeError("unexpected Telemt data volume in the MTProto Compose file")
    services = []
    in_services = False
    for line in text.splitlines():
        if line.strip() == "services:" and not line.startswith(" "):
            in_services = True
            continue
        if in_services and line and not line.startswith((" ", "#")):
            in_services = False
        if in_services and re.fullmatch(r"  [A-Za-z0-9_.-]+:\s*", line):
            services.append(line.strip()[:-1])
    if (
        services.count("telemt") != 1
        or services.count("panel") != 1
        or any(item not in {"telemt", "panel", "mtproto-mask"} for item in services)
    ):
        raise RuntimeError("unexpected service in the MTProto Compose file")

def write_env(env):
    if env.get("WEB_PROXY_MODE") == "dfc":
        env["WEB_PROXY_MODE"] = "native"
    ordered = [
        "PROXY_PORT",
        "MTPROTO_LISTEN_PORT",
        "PROXY_SECRET",
        "TELEMT_SECRET",
        "SERVER_IP",
        "PANEL_DOMAIN",
        "CONNECT_DOMAIN",
        "CONNECT_PUBLIC_URL",
        "FAKE_DOMAIN",
        "TELEMT_IMAGE_TAG",
        "TELEMT_DATA_VOLUME",
        "PROXY_NAME",
        "PROXY_DESCRIPTION",
        "PROXY_LOGO_URL",
        "PROXY_COMMENT_LOGO",
        "PROXY_HIDE_TITLE",
        "PROXY_HIDE_LOGO",
        "PROXY_SHOW_AD_LABEL",
        "PROXY_HIDE_CONNECT_BUTTON",
        "PROXY_HIDE_LOADER",
        "PROXY_CONNECT_ANIMATION",
        "PROXY_CONNECT_LABEL",
        "PROXY_CONNECT_ANIMATION_STYLE",
        "PROXY_CONNECT_ANIMATION_POSITION",
        "PROXY_SHOW_TELEGRAM_LOGO",
        "PROXY_SHOW_SERVICE_LOGO",
        "PROXY_BACKGROUND_ENABLED",
        "PROXY_BACKGROUND_URL",
        "PROXY_BACKGROUND_MODE",
        "PROXY_APPLY_THEME",
        "PROXY_THEME",
        "PROXY_SHOW_DISCORD_LINK",
        "PROXY_DISCORD_URL",
        "PROXY_SHOW_TELEGRAM_LINK",
        "PROXY_TELEGRAM_URL",
        "PROXY_PAGE_LAYOUT",
        "ACME_EMAIL",
        "CADDY_ACME_CA",
        "CADDY_DATA_VOLUME",
        "CADDY_CONFIG_VOLUME",
        "WEB_PROXY_MODE",
        "MTPROTO_MASK_HOST",
        "MTPROTO_MASK_PORT",
        "PANEL_PORT",
        "PANEL_BIND_ADDRESS",
        "PANEL_COOKIE_NAME",
        "PANEL_COOKIE_VALUE",
    ]
    lines = []
    for key in ordered:
        value = str(env.get(key, "") or "")
        lines.append(f"{key}={shlex.quote(value)}")
    assert_managed_file(ENV_FILE)
    atomic_write_file(ENV_FILE, "\n".join(lines) + "\n", 0o600)

def mask_caddy_config(env, mask_port):
    domain = (env.get("FAKE_DOMAIN") or env.get("SERVER_IP") or "").strip()
    email = (env.get("ACME_EMAIL") or "").strip()
    cookie_name = (env.get("PANEL_COOKIE_NAME") or "").strip()
    cookie_value = (env.get("PANEL_COOKIE_VALUE") or "").strip()
    panel_port = int(env.get("PANEL_PORT") or "9088")
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", domain):
        raise ValueError("Некорректный домен Caddy")
    if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise ValueError("Некорректный ACME_EMAIL для Caddy")
    if not 1 <= panel_port <= 65535:
        raise ValueError("Некорректный порт панели")
    if bool(cookie_name) != bool(cookie_value):
        raise ValueError("Для веб-доступа панели нужны имя и значение входной cookie")
    if cookie_name and not re.fullmatch(r"[A-Za-z0-9_]{1,128}", cookie_name):
        raise ValueError("Некорректное имя входной cookie панели")
    if cookie_value and not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", cookie_value):
        raise ValueError("Некорректное значение входной cookie панели")

    routes = ""
    if cookie_name:
        routes = f'''        @public_panel path /connect /api/public/connect-view /healthz
        @valid_login {{
            path /auth/login
            query {cookie_name}={cookie_value}
        }}
        @login path /auth/login
        @authorized header_regexp Cookie "(?:^|;[[:space:]]*){cookie_name}={cookie_value}(?:;|$)"

        handle @public_panel {{
            reverse_proxy 127.0.0.1:{{$PANEL_PORT}} {{
                header_up X-Real-IP {{remote_host}}
            }}
        }}
        handle @valid_login {{
            header Set-Cookie "{cookie_name}={cookie_value}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=2147483647"
            header Cache-Control "no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0"
            header X-Robots-Tag "noindex, nofollow, noarchive, nosnippet, noimageindex"
            redir / 302
        }}
        handle @login {{
            header Content-Type "text/html; charset=utf-8"
            respond "<!doctype html><html><head><title>Welcome</title></head><body></body></html>" 200
        }}
        handle @authorized {{
            reverse_proxy 127.0.0.1:{{$PANEL_PORT}} {{
                header_up X-Real-IP {{remote_host}}
            }}
        }}
'''
    email_line = "    email {$ACME_EMAIL}\n" if email else ""
    return f'''{{
    admin off
{email_line}    https_port {mask_port}
    auto_https disable_redirects
}}

{{$FAKE_DOMAIN}}:{mask_port} {{
    bind 127.0.0.1
    tls {{
        issuer acme {{
            dir {{$CADDY_ACME_CA}}
            disable_http_challenge
            alt_tlsalpn_port {mask_port}
        }}
    }}
    header X-Robots-Tag "noindex, nofollow, noarchive, nosnippet, noimageindex"
    route {{
{routes}        handle {{
            header Content-Type "text/html; charset=utf-8"
            respond "<!doctype html><html><head><title>Welcome</title></head><body></body></html>" 200
        }}
    }}
}}
'''

def safe_int(value, default=0):
    try:
        return int(value)
    except Exception:
        return default

def validate_username(value):
    value = re.sub(r"\s+", " ", (value or "").strip())
    if not value or len(value) > 48:
        return ""
    if not re.fullmatch(r"[\w .а-яА-ЯёЁ-]+", value, re.UNICODE):
        return ""
    return value
