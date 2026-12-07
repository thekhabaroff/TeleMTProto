"""Panel and Telemt release metadata and update operations."""
import hashlib
import json
import re
import threading
import time
import mtproto_control
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from config import BASE_DIR, load_env, run_cmd, safe_int
from database import stat_get, stat_set

PANEL_CHANGELOG = json.loads(
    Path(__file__).with_name("changelog.json").read_text(encoding="utf-8")
)

def read_project_version(base_dir=None):
    roots = [Path(base_dir)] if base_dir is not None else [BASE_DIR, Path(__file__).resolve().parents[1]]
    for root in roots:
        version_file = root / "version"
        if version_file.is_file():
            version = version_file.read_text(encoding="utf-8").strip()
            if version:
                return version
    return "unknown"


PANEL_VERSION = read_project_version()

TELEMT_UPDATE_LOCK = threading.Lock()

TELEMT_UPDATE_STATUS = {"running": False, "error": "", "updated_at": 0}

UPDATE_SERVER_UNAVAILABLE_MESSAGE = (
    "Не удалось получить сведения об обновлении. Проверьте подключение и повторите попытку."
)

def public_update_error(value):
    text = str(value or "").strip()
    if not text:
        return ""
    lowered = text.lower()
    technical_markers = (
        "http://",
        "https://",
        "urlopen",
        "http error",
        "connection refused",
        "connection reset",
        "network is unreachable",
        "name or service not known",
        "temporary failure in name resolution",
        "timed out",
        "timeout",
        "remote end closed",
        "ssl:",
    )
    if any(marker in lowered for marker in technical_markers):
        return UPDATE_SERVER_UNAVAILABLE_MESSAGE
    return text

def version_key(value):
    parts = [int(item) for item in re.findall(r"\d+", str(value or ""))[:4]]
    return tuple(parts + [0] * (4 - len(parts)))

def release_payload(version, changelog=None):
    version = str(version or "")
    changelog = changelog or PANEL_CHANGELOG
    item = changelog.get(version) or {}
    return {
        "version": version,
        "added": item.get("added") or [],
        "changed": item.get("changed") or [],
        "fixed": item.get("fixed") or [],
    }

def release_history(current, latest="", changelog=None):
    changelog = changelog or PANEL_CHANGELOG
    versions = set(changelog.keys())
    if current:
        versions.add(str(current))
    if latest:
        versions.add(str(latest))
    ordered = sorted(versions, key=version_key, reverse=True)
    history = []
    for version in ordered:
        item = release_payload(version, changelog)
        if latest and version_key(version) > version_key(current):
            item["status"] = "available"
        elif version_key(version) == version_key(current):
            item["status"] = "current"
        else:
            item["status"] = ""
        history.append(item)
    return history

def short_digest(value):
    value = str(value or "").strip()
    if "@sha256:" in value:
        return value.split("@sha256:", 1)[1][:12]
    if "sha256:" in value and not value.startswith("sha256:"):
        return value.split("sha256:", 1)[1][:12]
    if value.startswith("sha256:"):
        return value.split(":", 1)[1][:12]
    if len(value) > 18:
        return value[:12]
    return value

OCI_ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])

def parse_image_ref(image_ref):
    ref = str(image_ref or "").strip()
    if "://" in ref:
        ref = ref.split("://", 1)[1]
    if "/" not in ref:
        return "", "", ""
    registry, rest = ref.split("/", 1)
    if "@" in rest:
        rest = rest.split("@", 1)[0]
    tag = "latest"
    last = rest.rsplit("/", 1)[-1]
    if ":" in last:
        repo, tag = rest.rsplit(":", 1)
    else:
        repo = rest
    return registry, repo, tag

def docker_image_local_digest(image_ref):
    image_ref = str(image_ref or "").strip()
    if not image_ref:
        return "", ""
    inspect = run_cmd(["docker", "image", "inspect", image_ref, "--format", "{{json .RepoDigests}}|{{.Id}}"], timeout=5)
    if inspect.returncode != 0 or not inspect.stdout.strip():
        return "", ""
    repo_digests_raw, _, image_id = inspect.stdout.strip().partition("|")
    repo_digest = ""
    try:
        repo_digests = json.loads(repo_digests_raw or "[]")
        repo_digest = next((d for d in repo_digests if "@sha256:" in d), "")
    except Exception:
        repo_digest = ""
    return repo_digest, image_id.strip()

def clean_telemt_version(value):
    text = str(value or "").strip()
    match = re.search(r"\btelemt\s+v?([0-9][0-9A-Za-z.+_-]*)", text, re.I)
    if not match:
        match = re.search(r"\bv?([0-9]+\.[0-9]+(?:\.[0-9]+)?[0-9A-Za-z.+_-]*)\b", text)
    return match.group(1) if match else ""

def telemt_binary_version(image_ref, image_id="", force=False):
    image_ref = str(image_ref or "").strip()
    if not image_ref:
        return "", ""
    cache_key = "telemt_binary_version_" + (short_digest(image_id) or re.sub(r"[^A-Za-z0-9_.-]+", "_", image_ref)[-80:])
    cached = stat_get(cache_key)
    if cached and not force:
        return cached, ""
    result = run_cmd(["docker", "run", "--rm", "--entrypoint", "/app/telemt", image_ref, "--version"], timeout=25)
    output = (result.stdout or result.stderr or "").strip()
    version = clean_telemt_version(output)
    if result.returncode == 0 and version:
        stat_set(cache_key, version)
        return version, ""
    return "", output or "Не удалось получить версию telemt"

def registry_bearer_token(auth_header, timeout=7):
    match = re.search(r"Bearer\s+(.+)", auth_header or "", re.I)
    if not match:
        return ""
    params = dict(re.findall(r'(\w+)="([^"]*)"', match.group(1)))
    realm = params.get("realm")
    if not realm:
        return ""
    query = {}
    if params.get("service"):
        query["service"] = params["service"]
    if params.get("scope"):
        query["scope"] = params["scope"]
    url = realm + ("?" + urllib.parse.urlencode(query) if query else "")
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
            return payload.get("token") or payload.get("access_token") or ""
    except Exception:
        return ""

def request_manifest_digest(url, token="", method="HEAD", timeout=7):
    headers = {"Accept": OCI_ACCEPT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        digest = response.headers.get("Docker-Content-Digest", "")
        if not digest and method != "HEAD":
            digest = "sha256:" + hashlib.sha256(response.read()).hexdigest()
        return digest

def remote_image_digest(image_ref):
    registry, repo, tag = parse_image_ref(image_ref)
    if not registry or not repo or not tag:
        return "", "Некорректная ссылка на образ telemt"
    url = f"https://{registry}/v2/{repo}/manifests/{tag}"
    token = ""
    try:
        return request_manifest_digest(url), ""
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            token = registry_bearer_token(exc.headers.get("WWW-Authenticate", ""))
            if not token:
                return "", "Реестр запросил авторизацию, но токен получить не удалось"
        elif exc.code in (405, 501):
            try:
                return request_manifest_digest(url, method="GET"), ""
            except Exception as get_exc:
                return "", str(get_exc)
        else:
            return "", str(exc)
    except Exception as exc:
        return "", str(exc)
    try:
        return request_manifest_digest(url, token=token), ""
    except urllib.error.HTTPError as exc:
        if exc.code in (405, 501):
            try:
                return request_manifest_digest(url, token=token, method="GET"), ""
            except Exception as get_exc:
                return "", str(get_exc)
        return "", str(exc)
    except Exception as exc:
        return "", str(exc)

def github_latest_release(repo, cache_prefix, force=False):
    now = int(time.time())
    cached_version = stat_get(f"{cache_prefix}_version")
    cached_body = stat_get(f"{cache_prefix}_body")
    cached_ts = safe_int(stat_get(f"{cache_prefix}_ts", "0"), 0)
    if cached_version and not force and now - cached_ts < 3600:
        return {"version": cached_version, "body": cached_body}, ""
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "MTProto-Panel",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(req, timeout=8) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
        version = clean_telemt_version(payload.get("tag_name") or payload.get("name") or "")
        body = str(payload.get("body") or "").strip()
        if version:
            stat_set(f"{cache_prefix}_version", version)
            stat_set(f"{cache_prefix}_body", body[:12000])
            stat_set(f"{cache_prefix}_ts", str(now))
            return {"version": version, "body": body}, ""
        return {"version": cached_version, "body": cached_body}, "Не удалось прочитать версию релиза"
    except Exception as exc:
        return {"version": cached_version, "body": cached_body}, str(exc)

def release_notes_from_text(text, fallback):
    notes = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        line = re.sub(r"^#{1,6}\s*", "", line)
        line = re.sub(r"^[-*•]\s*", "", line)
        line = re.sub(r"^\d+[.)]\s*", "", line)
        line = line.strip("` ")
        if line and len(line) <= 220 and not line.lower().startswith(("http://", "https://")):
            notes.append(line)
        if len(notes) >= 8:
            break
    return notes or list(fallback or [])

def telemt_current_metadata():
    env = load_env()
    tag = env.get("TELEMT_IMAGE_TAG") or "latest"
    image_ref = f"ghcr.io/telemt/telemt:{tag}"
    inspect = run_cmd(["docker", "container", "inspect", "telemt", "--format", "{{.Config.Image}}|{{.Image}}|{{.State.Running}}|{{.State.StartedAt}}"], timeout=5)
    image = image_ref
    image_id = ""
    running = False
    started_at = ""
    if inspect.returncode == 0 and inspect.stdout.strip():
        parts = inspect.stdout.strip().split("|")
        image = parts[0] if len(parts) > 0 and parts[0] else image_ref
        image_id = parts[1] if len(parts) > 1 else ""
        running = (parts[2].lower() == "true") if len(parts) > 2 else False
        started_at = parts[3] if len(parts) > 3 else ""
    repo_digest, local_image_id = docker_image_local_digest(image)
    image_id = repo_digest or image_id or local_image_id
    binary_version, version_error = telemt_binary_version(image, image_id)
    version = binary_version or tag
    digest_version = f"{tag} @ {short_digest(image_id)}" if image_id else tag
    return {
        "version": version,
        "binaryVersion": binary_version,
        "versionError": version_error,
        "digestVersion": digest_version,
        "tag": tag,
        "image": image,
        "imageId": image_id,
        "repoDigest": repo_digest,
        "shortImage": short_digest(image_id),
        "running": running,
        "startedAt": started_at,
    }

def telemt_remote_metadata(current, force=False):
    now = int(time.time())
    cached_digest = stat_get("telemt_latest_digest")
    cached_ts = int(stat_get("telemt_latest_ts", "0") or 0)
    if cached_digest and not force and now - cached_ts < 3600:
        return cached_digest, ""
    digest, error = remote_image_digest(current.get("image") or f"ghcr.io/telemt/telemt:{current.get('tag') or 'latest'}")
    if digest:
        stat_set("telemt_latest_digest", digest)
        stat_set("telemt_latest_ts", str(now))
        return digest, ""
    return cached_digest, error

def telemt_payload(force=False):
    current = telemt_current_metadata()
    latest_digest, remote_error = telemt_remote_metadata(current, force=force)
    latest_release, release_error = github_latest_release("telemt/telemt", "telemt_latest_release", force=force)
    latest_version = latest_release.get("version") or current.get("version") or current["tag"]
    local_digest = current.get("repoDigest") or current.get("imageId") or ""
    update_available = bool(latest_digest and local_digest and short_digest(latest_digest) != short_digest(local_digest))
    if not update_available and latest_version and current.get("binaryVersion"):
        update_available = version_key(latest_version) > version_key(current["binaryVersion"])
    error = TELEMT_UPDATE_STATUS.get("error") or current.get("versionError") or remote_error or release_error or ""
    current_notes = [
        "telemt отвечает за MTProto backend, секреты пользователей, FakeTLS и статистику подключений.",
        "Версия получена напрямую из бинарника telemt внутри Docker-образа."
    ]
    latest_notes = release_notes_from_text(latest_release.get("body"), [
        "При обновлении панель скачает свежий образ telemt и перезапустит только backend telemt.",
        "Настройки прокси, пользователи и секреты сохраняются в /opt/mtproto."
    ])
    releases = []
    if update_available:
        releases.append({
            "version": latest_version,
            "status": "available",
            "added": [],
            "changed": latest_notes,
            "fixed": [],
        })
    releases.append({
        "version": current["version"],
        "status": "current",
        "added": [],
        "changed": current_notes,
        "fixed": [],
    })
    return {
        **current,
        "latestVersion": latest_version,
        "latestDigest": latest_digest,
        "updateAvailable": update_available,
        "updating": bool(TELEMT_UPDATE_STATUS.get("running")),
        "error": error,
        "currentRelease": {
            "version": current["version"],
            "added": [],
            "changed": current_notes,
            "fixed": [],
        },
        "latestRelease": {
            "version": latest_version,
            "added": [],
            "changed": latest_notes,
            "fixed": [],
        },
        "releases": releases,
    }

def public_mtproto_version():
    current = telemt_current_metadata()
    return current.get("binaryVersion") or clean_telemt_version(current.get("version")) or "—"

def version_payload(force=False):
    runtime = telemt_payload(force=force)
    panel_notes = ["Обновления панели устанавливаются вручную из пакета проекта."]
    panel_release = {
        "version": PANEL_VERSION,
        "added": [],
        "changed": panel_notes,
        "fixed": [],
    }
    panel = {
        "version": PANEL_VERSION,
        "currentVersion": PANEL_VERSION,
        "latestVersion": PANEL_VERSION,
        "updateAvailable": False,
        "updating": False,
        "manualUpdate": True,
        "updateCommand": "sudo /opt/mtproto/app/update.sh <каталог-пакета>",
        "error": "",
        "currentRelease": {**panel_release, "status": "current"},
        "latestRelease": {**panel_release, "status": "current"},
        "releases": [{**panel_release, "status": "current"}],
    }
    return {**runtime, "panel": panel, "telemt": runtime}

def update_service():
    return False, (
        "Автоматическое обновление панели отключено. "
        "Обновите её локальным пакетом командой: "
        "sudo /opt/mtproto/app/update.sh <каталог-пакета>"
    )

def update_telemt_worker():
    try:
        mtproto_control.backup_state("telemt-update")
        result = mtproto_control.update_telemt()
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "Не удалось обновить Telemt").strip()
            raise RuntimeError(detail[-1200:])
        stat_set("telemt_latest_ts", "0")
        stat_set("telemt_latest_release_ts", "0")
        TELEMT_UPDATE_STATUS.update({"running": False, "error": "", "updated_at": int(time.time())})
    except Exception as exc:
        TELEMT_UPDATE_STATUS.update({"running": False, "error": str(exc), "updated_at": int(time.time())})

def update_telemt_service():
    with TELEMT_UPDATE_LOCK:
        if TELEMT_UPDATE_STATUS.get("running"):
            return True, "Обновление Telemt уже выполняется"
        TELEMT_UPDATE_STATUS.update({"running": True, "error": "", "updated_at": int(time.time())})
        threading.Thread(target=update_telemt_worker, daemon=True).start()
    return True, ""
