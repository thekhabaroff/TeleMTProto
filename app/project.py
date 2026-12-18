#!/usr/bin/env python3
"""Fetch and safely unpack an immutable Telemtproto GitHub commit archive."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tarfile
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

OWNER = "thekhabaroff"
REPO = "Telemtproto"
API_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/commits/master"
USER_AGENT = "Telemtproto-installer/1"
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_EXPANDED_BYTES = 512 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 100_000
SOURCE_ONLY_DIRS = {"docs", "tests"}


class FetchError(RuntimeError):
    pass


def request(url: str):
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    return urlopen(req, timeout=45)


def latest_sha() -> str:
    try:
        with request(API_URL) as response:
            payload = json.load(response)
    except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise FetchError(f"Не удалось получить публичную ветку master на GitHub: {exc}") from exc
    sha = payload.get("sha", "") if isinstance(payload, dict) else ""
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", sha):
        raise FetchError("GitHub вернул некорректный SHA ветки master.")
    return sha


def download_archive(sha: str, destination: Path) -> None:
    url = f"https://codeload.github.com/{OWNER}/{REPO}/tar.gz/{sha}"
    try:
        with request(url) as response:
            length = response.headers.get("Content-Length")
            if length and int(length) > MAX_ARCHIVE_BYTES:
                raise FetchError("Архив проекта превышает допустимый размер 100 MiB.")
            total = 0
            with destination.open("xb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_ARCHIVE_BYTES:
                        raise FetchError("Архив проекта превысил допустимый размер 100 MiB.")
                    output.write(chunk)
    except FetchError:
        raise
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        raise FetchError(f"Не удалось скачать архив commit {sha}: {exc}") from exc


def safe_extract(archive: Path, output: Path, sha: str) -> None:
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    root = output.resolve()
    try:
        with tarfile.open(archive, mode="r:gz") as bundle:
            members = bundle.getmembers()
            if not members:
                raise FetchError("GitHub вернул пустой архив.")
            if len(members) > MAX_ARCHIVE_MEMBERS:
                raise FetchError("В архиве слишком много файловых записей.")
            roots = set()
            expanded = 0
            for member in members:
                name = PurePosixPath(member.name)
                if name.is_absolute() or not name.parts or any(part in ("", ".", "..") for part in name.parts):
                    raise FetchError("В архиве обнаружен небезопасный путь.")
                roots.add(name.parts[0])
                if not (member.isdir() or member.isfile()):
                    raise FetchError("В архиве есть ссылки или специальные файлы; распаковка остановлена.")
                if member.isfile():
                    if member.size < 0:
                        raise FetchError("В архиве обнаружен некорректный размер файла.")
                    expanded += member.size
                    if expanded > MAX_EXPANDED_BYTES:
                        raise FetchError("Распакованный проект превышает допустимый размер 512 MiB.")
            if len(roots) != 1:
                raise FetchError("В архиве неожиданная структура корневых каталогов.")
            prefix = next(iter(roots))
            for member in members:
                parts = PurePosixPath(member.name).parts[1:]
                if not parts:
                    continue
                if parts[0] in SOURCE_ONLY_DIRS:
                    continue
                target = output.joinpath(*parts)
                if not target.resolve(strict=False).is_relative_to(root):
                    raise FetchError("Путь архива выходит за каталог распаковки.")
                if member.isdir():
                    target.mkdir(mode=0o755, parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
                mode = member.mode & 0o755
                if not mode:
                    mode = 0o644
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                if hasattr(os, "O_NOFOLLOW"):
                    flags |= os.O_NOFOLLOW
                fd = os.open(target, flags, mode)
                source = bundle.extractfile(member)
                if source is None:
                    os.close(fd)
                    raise FetchError(f"Не удалось прочитать файл {member.name} из архива.")
                with source, os.fdopen(fd, "wb") as destination:
                    shutil.copyfileobj(source, destination)
                os.chmod(target, mode)
    except (tarfile.TarError, OSError) as exc:
        raise FetchError(f"Не удалось безопасно распаковать архив: {exc}") from exc

    required = tuple(output / rel for rel in (
        ".dockerignore", ".env", ".gitignore", "compose.yaml", "Dockerfile",
        "install.sh", "version",
        "backups/.gitkeep", "data/.gitkeep", "app/Caddyfile",
        "app/setup.sh", "app/update.sh", "app/mtproto.sh", "app/caddy.sh",
        "app/proxy.py", "app/project.py", "app/policy.py",
        "app/filter/Dockerfile", "app/filter/entrypoint.sh",
        "app/filter/prepare.sh", "app/filter/profile.lua", "app/filter/handshake.lua",
        "web/connect.sh", "web/page.sh", "app/backup.py", "app/controller.py", "web/charts.js",
        "web/connect.js", "web/client.py", "web/diagnostics.py",
        "web/history.py", "web/policy.py", "web/limits.py",
        "web/marketing.js", "web/notifications.py", "web/panel.css",
        "web/navigation.css", "web/statistics.css", "web/tables.css", "web/access.css",
        "web/marketing.css", "web/settings.css", "web/dialogs.css", "web/responsive.css",
        "web/panel.js", "web/preferences.js", "web/series.py",
        "web/tables.js",
        "web/server.py", "web/control.py",
        "web/config.py", "web/database.py", "web/auth.py", "web/telemt.py",
        "web/stats.py", "web/settings.py", "web/routes.py", "web/metrics.py", "web/updates.py",
        "web/changelog.json", "web/index.html", "web/cover.html", "telemt/config.toml",
    ))
    missing = [str(path.relative_to(output)) for path in required if not path.is_file()]
    if missing:
        raise FetchError("В архиве отсутствуют обязательные файлы: " + ", ".join(missing))
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="Пустой каталог для распаковки проекта")
    parser.add_argument("--sha", help="40- или 64-символьный commit SHA; по умолчанию берётся master")
    args = parser.parse_args()

    sha = args.sha or latest_sha()
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", sha):
        raise FetchError("SHA должен содержать ровно 40 шестнадцатеричных символов.")
    output = Path(args.output)
    if output.exists() or output.is_symlink():
        raise FetchError("Каталог распаковки уже существует; используйте новый временный путь.")
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, archive_name = tempfile.mkstemp(prefix="telemtproto-", suffix=".tar.gz", dir=output.parent)
    os.close(fd)
    archive = Path(archive_name)
    archive.unlink()
    try:
        download_archive(sha, archive)
        safe_extract(archive, output, sha)
    except Exception:
        shutil.rmtree(output, ignore_errors=True)
        raise
    finally:
        archive.unlink(missing_ok=True)
    print(sha)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except FetchError as exc:
        print(f"Ошибка загрузки Telemtproto: {exc}", file=sys.stderr)
        raise SystemExit(1)
