FROM debian:stable-slim

LABEL org.opencontainers.image.title="TeleMTProto filter"

ARG TARGETARCH
ARG ZAPRET2_VERSION=v1.0.7
ARG ZAPRET2_SHA256=547a5dce3f4820721a425680ea3f7f3971b7e9c772b8c795dd2d623148da0928

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl nftables netcat-openbsd; \
    rm -rf /var/lib/apt/lists/*; \
    case "$TARGETARCH" in \
      amd64) zapret_arch=linux-x86_64 ;; \
      arm64) zapret_arch=linux-arm64 ;; \
      *) echo "Unsupported TARGETARCH: $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    archive="/tmp/zapret2-${ZAPRET2_VERSION}.tar.gz"; \
    curl -fsSL --retry 3 "https://github.com/bol-van/zapret2/releases/download/${ZAPRET2_VERSION}/zapret2-${ZAPRET2_VERSION}.tar.gz" -o "$archive"; \
    echo "${ZAPRET2_SHA256}  ${archive}" | sha256sum -c -; \
    mkdir -p /tmp/zapret2 /usr/local/lib/zapret2 /usr/local/share/telemtproto/filter /usr/share/licenses/zapret2 /usr/share/licenses/telemtproto/filter /usr/local/sbin; \
    tar -xzf "$archive" -C /tmp/zapret2; \
    root="/tmp/zapret2/zapret2-${ZAPRET2_VERSION}"; \
    install -m 0755 "$root/binaries/$zapret_arch/nfqws2" /usr/local/bin/nfqws2; \
    install -m 0644 "$root/lua/zapret-lib.lua" /usr/local/lib/zapret2/zapret-lib.lua; \
    install -m 0644 "$root/docs/LICENSE.txt" /usr/share/licenses/zapret2/LICENSE.txt; \
    rm -rf /tmp/zapret2 "$archive"

COPY entrypoint.sh /usr/local/sbin/filter-entrypoint
COPY profile.lua /usr/local/share/telemtproto/filter/profile.lua
COPY licenses/ /usr/share/licenses/telemtproto/filter/
RUN chmod 0755 /usr/local/sbin/filter-entrypoint

ENTRYPOINT ["/usr/local/sbin/filter-entrypoint"]
