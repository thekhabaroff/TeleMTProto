"""HTTP checks shared by the panel's write endpoints."""
import collections
import hashlib
import hmac
import json
import secrets
import threading
import time

_KEY = secrets.token_bytes(32)


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def csrf_token(session):
    return hmac.new(_KEY, session.encode(), hashlib.sha256).hexdigest()


def check_browser(headers, domain, session):
    origin = headers.get("Origin", "")
    supplied = headers.get("X-CSRF-Token", "")
    if (not domain or origin.lower() != "https://" + domain.lower()
            or not supplied.isascii() or not hmac.compare_digest(supplied, csrf_token(session))):
        raise RequestError(403, "Обновите страницу и повторите запрос")


def _reject_constant(_):
    raise ValueError


def read_json(handler, limit):
    headers = handler.headers
    sizes = headers.get_all("Content-Length", [])
    if (len(sizes) != 1 or not sizes[0].isascii() or not sizes[0].isdigit()
            or len(sizes[0]) > 12 or "Transfer-Encoding" in headers):
        raise RequestError(400, "Некорректный размер запроса")
    length = int(sizes[0])
    if length > limit:
        raise RequestError(413, "Слишком большой запрос")
    if headers.get_content_type() != "application/json":
        raise RequestError(415, "Ожидается JSON")
    try:
        raw = handler.rfile.read(length)
        if len(raw) != length:
            raise ValueError
        data = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (ValueError, RecursionError):
        raise RequestError(400, "Ожидается корректный объект JSON") from None
    except TimeoutError:
        raise RequestError(408, "Истекло время чтения запроса") from None


class Throttle:
    """One local administrator. Count attempts before expensive password hashing."""
    def __init__(self, limit, window):
        self.limit, self.window = limit, window
        self.lock = threading.Lock()
        self.times = collections.deque(maxlen=limit + 6)

    def attempt(self, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            while self.times and self.times[0] <= now - self.window:
                self.times.popleft()
            if len(self.times) >= self.limit:
                delay = min(60, 2 ** (len(self.times) - self.limit + 1))
                if self.times[-1] + delay > now:
                    raise RequestError(429, "Слишком много попыток. Попробуйте позже")
            self.times.append(now)

    def reset(self):
        with self.lock:
            self.times.clear()


login_gate = Throttle(5, 600)
visit_gate = Throttle(120, 1)
