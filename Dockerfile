FROM docker:cli AS docker_cli

FROM python:latest

RUN apt-get update \
    && apt-get install -y --no-install-recommends bash ca-certificates iproute2 openssl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=docker_cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker_cli /usr/local/libexec/docker/cli-plugins /usr/local/libexec/docker/cli-plugins
RUN docker --version && docker compose version && python3 --version && openssl version

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY server.py /app/server.py
COPY mtproto_control.py /app/mtproto_control.py
COPY updates.py /app/updates.py
COPY changelog.json /app/changelog.json
COPY index.html /app/index.html
COPY config.py /app/config.py
COPY database.py /app/database.py
COPY auth.py /app/auth.py
COPY telemt.py /app/telemt.py
COPY stats.py /app/stats.py
COPY settings.py /app/settings.py
COPY routes.py /app/routes.py

CMD ["python3", "/app/server.py"]
