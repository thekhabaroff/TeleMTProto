#!/usr/bin/env bash
set -Eeuo pipefail

if [[ ${EUID} -ne 0 ]]; then
    echo "Подготовка ядра фильтра MTProto должна выполняться от root." >&2
    exit 1
fi
BASE_DIR="/opt/mtproto"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
MODULES_FILE="/etc/modules-load.d/telemtproto_filter.conf"
SYSCTL_FILE="/etc/sysctl.d/90-telemtproto_filter.conf"
MODULES_CONTENT=$'nf_conntrack\nnf_conntrack_netlink\nnfnetlink_queue\n'
SYSCTL_CONTENT=$'net.netfilter.nf_conntrack_acct=1\n'

backup_if_different() {
    local path="$1" content="$2"
    if [[ -e "$path" ]]; then
        [[ -f "$path" && ! -L "$path" ]] || { echo "Небезопасный системный файл: $path" >&2; exit 1; }
        if [[ "$(cat "$path")" != "${content%$'\n'}" ]]; then
            local backup_dir="$BASE_DIR/backups/host-config/$STAMP"
            install -d -m 0700 "$backup_dir"
            cp -p -- "$path" "$backup_dir/$(basename "$path").before-filter"
            echo "Существующий $path сохранён в $backup_dir."
        fi
    fi
    install -d -m 0755 "$(dirname "$path")"
    printf '%s' "$content" > "$path"
    chmod 0644 "$path"
}

backup_if_different "$MODULES_FILE" "$MODULES_CONTENT"
backup_if_different "$SYSCTL_FILE" "$SYSCTL_CONTENT"
modprobe nf_conntrack
modprobe nf_conntrack_netlink
modprobe nfnetlink_queue
sysctl -p "$SYSCTL_FILE" >/dev/null
[[ "$(sysctl -n net.netfilter.nf_conntrack_acct)" == 1 ]] || {
    echo "Не удалось включить net.netfilter.nf_conntrack_acct=1." >&2
    exit 1
}

if awk '$1 == 201 { found=1 } END { exit found ? 0 : 1 }' /proc/net/netfilter/nfnetlink_queue 2>/dev/null; then
    echo "NFQUEUE 201 занята другим процессом; Фильтр MTProto не запущен." >&2
    exit 1
fi

echo "Ядро подготовлено для фильтра MTProto: conntrack packet accounting включён; модули будут загружаться при старте."
