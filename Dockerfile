FROM docker:cli AS docker_cli

FROM python:latest

LABEL org.opencontainers.image.title="TeleMTProto panel"

RUN apt-get update \
    && apt-get install -y --no-install-recommends bash ca-certificates iproute2 openssl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=docker_cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker_cli /usr/local/libexec/docker/cli-plugins /usr/local/libexec/docker/cli-plugins
RUN docker --version && docker compose version && python3 --version && openssl version

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY web/ /app/
RUN cp /app/control.py /app/mtproto_control.py

CMD ["python3", "/app/server.py"]
