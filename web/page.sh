#!/usr/bin/env bash
# Self-contained static connection-page renderer for the standalone MTProto panel.
set -eo pipefail

BASE_DIR="${BASE_DIR:-/opt/mtproto}"
ENV_FILE="${MT_PROTO_ENV_FILE:-$BASE_DIR/.env}"
MT_CONNECT_HTML_PATH="${MT_CONNECT_HTML_PATH:-/var/www/html/connect.html}"
if [[ ! -f "$ENV_FILE" || -L "$ENV_FILE" ]]; then
    echo "Не найден безопасный файл настроек MTProto: $ENV_FILE" >&2
    exit 1
fi
# Read only page settings. Values in .env must never be executed by the shell.
while IFS= read -r -d '' key && IFS= read -r -d '' value; do
    printf -v "$key" '%s' "$value"
done < <(python3 - "$ENV_FILE" <<'PYENV'
import re, shlex, sys
from pathlib import Path
for line in Path(sys.argv[1]).read_text().splitlines():
    key, _, raw = line.partition("=")
    if not re.fullmatch(r"PROXY_[A-Z0-9_]+|SERVER_IP|FAKE_DOMAIN|CONNECT_DOMAIN|CONNECT_PUBLIC_URL",key):
        continue
    values = shlex.split(raw)
    print(key, values[0] if values else "", sep="\0", end="\0")
PYENV
)
_MT_CONNECT_HTML_PATH="$MT_CONNECT_HTML_PATH"
_MT_CONNECT_LAYOUT="$(cat "$(dirname "${BASH_SOURCE[0]}")/connect.js")"
source "$BASE_DIR/web/connect.sh"
mtproto_write_proxy_page "${SERVER_IP:-}" "${PROXY_SECRET:-}" "${PROXY_PORT:-}" "${PROXY_NAME:-}"
