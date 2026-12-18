FROM docker:29.10.2-cli AS docker_cli

FROM python:3.13.18

LABEL org.opencontainers.image.title="TeleMTProto"

RUN pip install --no-cache-dir argon2-cffi==25.1.0 && python3 -c "from argon2 import PasswordHasher"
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
COPY app/controller.py app/backup.py /app/
RUN cp /app/control.py /app/mtproto_control.py

CMD ["python3", "/app/server.py"]
