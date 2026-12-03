#!/usr/bin/env bash
# Self-contained static connection-page renderer for the standalone MTProto panel.
set -eo pipefail

BASE_DIR="${BASE_DIR:-/opt/mtproto}"
ENV_FILE="${MT_PROTO_ENV_FILE:-$BASE_DIR/.env}"
MT_CONNECT_HTML_PATH="${MT_CONNECT_HTML_PATH:-/var/www/html/mtproto-connect.html}"
if [[ ! -f "$ENV_FILE" || -L "$ENV_FILE" ]]; then
    echo "Не найден безопасный файл настроек MTProto: $ENV_FILE" >&2
    exit 1
fi
# The project writes this file with shell-escaped values and owner-only permissions.
# shellcheck disable=SC1090
source "$ENV_FILE"
_MT_CONNECT_HTML_PATH="$MT_CONNECT_HTML_PATH"
source "$BASE_DIR/scripts/connect-page-functions.sh"
mtproto_write_proxy_page "${SERVER_IP:-}" "${PROXY_SECRET:-}" "${PROXY_PORT:-}" "${PROXY_NAME:-}"
