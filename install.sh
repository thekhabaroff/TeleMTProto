#!/usr/bin/env bash
set -Eeuo pipefail

OWNER="thekhabaroff"
REPO="Telemtproto"
BRANCH="master"

if [[ ${EUID} -ne 0 ]]; then
    echo "Запустите команду с sudo: curl -fsSL https://raw.githubusercontent.com/${OWNER}/${REPO}/${BRANCH}/install.sh | sudo bash" >&2
    exit 1
fi
command -v curl >/dev/null 2>&1 || { echo "Не найден curl. Установите его и повторите команду." >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "Не найден Python 3. Установите пакет python3 и повторите команду." >&2; exit 1; }

TMP_DIR="$(mktemp -d /tmp/telemtproto-bootstrap.XXXXXX)"
chmod 0700 "$TMP_DIR"
cleanup() {
    local result=$?
    trap - EXIT
    rm -rf -- "$TMP_DIR"
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

META_FILE="$TMP_DIR/commit.json"
curl -fsSL --retry 2 \
    -H 'Accept: application/vnd.github+json' \
    -H 'X-GitHub-Api-Version: 2022-11-28' \
    "https://api.github.com/repos/${OWNER}/${REPO}/commits/${BRANCH}" \
    -o "$META_FILE"
COMMIT="$(python3 - "$META_FILE" <<'PY'
import json
import re
import sys

with open(sys.argv[1], encoding="utf-8") as source:
    payload = json.load(source)
sha = payload.get("sha", "") if isinstance(payload, dict) else ""
if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", sha):
    raise SystemExit("GitHub вернул некорректный SHA ветки master.")
print(sha)
PY
)"

FETCHER="$TMP_DIR/project.py"
curl -fsSL --retry 2 \
    "https://raw.githubusercontent.com/${OWNER}/${REPO}/${COMMIT}/app/project.py" \
    -o "$FETCHER"
SOURCE_DIR="$TMP_DIR/source"
python3 "$FETCHER" --sha "$COMMIT" --output "$SOURCE_DIR"
if [[ -e /opt/mtproto || -L /opt/mtproto ]]; then
    if [[ ! -d /opt/mtproto || -L /opt/mtproto || ! -f /opt/mtproto/.env || -L /opt/mtproto/.env ]]; then
        echo "Найдена существующая папка /opt/mtproto без безопасного .env. Проверьте установку вручную; файлы не изменены." >&2
        exit 1
    fi
    echo "Найдена существующая установка. Выполняю обновление с резервной копией и проверками."
    bash "$SOURCE_DIR/app/update.sh" "$SOURCE_DIR" "$COMMIT"
else
    TELEMPROTO_COMMIT="$COMMIT" bash "$SOURCE_DIR/app/setup.sh"
fi
