#!/bin/sh
set -eu

PORT="${MTPROTO_FILTER_PORT:-443}"
QUEUE="${MTPROTO_FILTER_QUEUE:-201}"
TABLE="${MTPROTO_FILTER_TABLE:-telemtproto_filter}"
MODE="${MTPROTO_FILTER_MODE:-paws}"
FW_MARK="0x40000000"
FW_MARK_DEC="1073741824"

case "$PORT" in
    ''|*[!0-9]*) echo "MTPROTO_FILTER_PORT должен быть числом" >&2; exit 2 ;;
esac
case "$QUEUE" in
    ''|*[!0-9]*) echo "MTPROTO_FILTER_QUEUE должен быть числом" >&2; exit 2 ;;
esac
case "$TABLE" in
    ''|[!a-zA-Z_]*|*[!a-zA-Z0-9_]*) echo "Некорректное имя nftables-таблицы" >&2; exit 2 ;;
esac
[ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || { echo "Некорректный MTPROTO_FILTER_PORT" >&2; exit 2; }
[ "$QUEUE" -ge 1 ] && [ "$QUEUE" -le 65535 ] || { echo "Некорректный MTPROTO_FILTER_QUEUE" >&2; exit 2; }

case "$MODE" in
    paws)
        NFT_FAMILY=ip
        PROFILE=/usr/local/share/telemtproto/filter/profile.lua
        ;;
    handshake)
        NFT_FAMILY=inet
        PROFILE=/usr/local/share/telemtproto/filter/handshake.lua
        ;;
    *)
        echo "Неизвестный MTPROTO_FILTER_MODE: $MODE" >&2
        exit 2
        ;;
esac

ready=0
for _ in $(seq 1 120); do
    if nc -z -w 1 127.0.0.1 "$PORT" >/dev/null 2>&1; then
        ready=1
        break
    fi
    sleep 1
done
if [ "$ready" -ne 1 ]; then
    echo "Telemt не начал слушать TCP/$PORT за 120 секунд; Фильтр не устанавливает правила." >&2
    exit 1
fi

if awk -v q="$QUEUE" '$1 == q { found=1 } END { exit found ? 0 : 1 }' /proc/net/netfilter/nfnetlink_queue 2>/dev/null; then
    echo "NFQUEUE $QUEUE уже занята; отказываюсь перехватывать чужую очередь." >&2
    exit 1
fi

nft delete table "$NFT_FAMILY" "$TABLE" 2>/dev/null || true
if [ "$MODE" = "paws" ]; then
    cat > /run/filter.nft <<NFT
add table ip $TABLE
add chain ip $TABLE predefrag { type filter hook output priority -401; policy accept; }
add rule ip $TABLE predefrag meta mark and $FW_MARK != 0x00000000 counter notrack
add chain ip $TABLE postrouting { type filter hook postrouting priority srcnat + 1; policy accept; }
add rule ip $TABLE postrouting tcp flags & (fin | syn | rst) == 0 ct packets > 64 counter accept
add rule ip $TABLE postrouting meta mark and $FW_MARK == 0x00000000 tcp sport $PORT ct direction reply ct reply packets 1-40 counter queue flags bypass to $QUEUE
add chain ip $TABLE prerouting { type filter hook prerouting priority mangle; policy accept; }
add rule ip $TABLE prerouting tcp flags & (fin | syn | rst) == 0 ct packets > 64 counter accept
add rule ip $TABLE prerouting tcp dport $PORT ct state invalid counter drop
add rule ip $TABLE prerouting meta mark and $FW_MARK == 0x00000000 tcp dport $PORT ct direction original ct original packets 1-40 counter queue flags bypass to $QUEUE
NFT
    cat > /run/filter.conf <<CONF
--qnum $QUEUE
--fwmark=$FW_MARK
--server

--lua-init=@/usr/local/lib/zapret2/zapret-lib.lua
--lua-init=@$PROFILE
--filter-tcp=$PORT

--out-range=a
--in-range=a
--payload-disable=all
--lua-desync=paws:mode=ts:hold=500:total=55296:seg=1300:tsback=120000:seqoff=1073741824:sh=92:shlimit=8192:ios=split
--new
CONF
else
    cat > /run/filter.nft <<NFT
add table inet $TABLE
add chain inet $TABLE predefrag { type filter hook output priority -401; policy accept; }
add rule inet $TABLE predefrag meta mark and $FW_MARK != 0x00000000 counter notrack
add chain inet $TABLE postrouting { type filter hook postrouting priority srcnat + 1; policy accept; }
add rule inet $TABLE postrouting meta mark and $FW_MARK == 0x00000000 tcp sport $PORT ct direction reply tcp flags & (fin | syn | rst | ack) == (syn | ack) counter queue flags bypass to $QUEUE
add chain inet $TABLE prerouting { type filter hook prerouting priority mangle; policy accept; }
add rule inet $TABLE prerouting meta mark and $FW_MARK == 0x00000000 tcp dport $PORT ct direction original tcp flags & (fin | syn | rst | ack) == syn counter queue flags bypass to $QUEUE
NFT
    cat > /run/filter.conf <<CONF
--qnum $QUEUE
--fwmark=$FW_MARK
--server

--lua-init=@/usr/local/lib/zapret2/zapret-lib.lua
--lua-init=@$PROFILE
--filter-tcp=$PORT

--out-range=a
--in-range=a
--payload-disable=all
--lua-desync=handshake_probe:port=$PORT:fwmark=$FW_MARK_DEC
--new
CONF
fi
nft -f /run/filter.nft

child=""
cleanup() {
    set +e
    if [ -n "$child" ]; then
        kill -TERM "$child" 2>/dev/null || true
        wait "$child" 2>/dev/null || true
    fi
    nft delete table "$NFT_FAMILY" "$TABLE" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

if [ "$MODE" = "paws" ]; then
    echo "Фильтр MTProto (профиль PAWS) активен: TCP/$PORT, NFQUEUE $QUEUE; MSS-кламп не применяется."
else
    echo "Экспериментальный фильтр рукопожатия активен: TCP/$PORT, NFQUEUE $QUEUE; профиль применяется только к SYN/SYN-ACK."
fi
/usr/local/bin/nfqws2 @/run/filter.conf &
child=$!
wait "$child"
