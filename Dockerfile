FROM python:3.12-alpine@sha256:bc21b0346f531d55bcf3759f1f03df668fa0f0ba6bb1f5fa50f395f9dd680ea7 AS python-base

FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv

FROM ghcr.io/aquasecurity/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36 AS scanner

FROM python-base AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_NO_CACHE=1
WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-default-groups --no-install-project --python /usr/local/bin/python3

COPY ms365_accountcreator/ ./ms365_accountcreator/
RUN /opt/venv/bin/pybabel compile -d ms365_accountcreator/translations

FROM python-base AS runtime
LABEL org.opencontainers.image.source="https://github.com/ISTE-SQA/ms365-accountcreator"
ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    TMPDIR=/tmp \
    SQLALCHEMY_DATABASE_URI=sqlite:////app-mnt/database.sqlite \
    MODE=production \
    CONFIG_FILE=/app-mnt/ms365_accountcreator.conf

RUN addgroup -g 10001 -S app && \
    adduser -S -D -H -u 10001 -G app -h /tmp -s /sbin/nologin app && \
    mkdir /app-mnt && chown 10001:10001 /app-mnt && chmod 0750 /app-mnt
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY --from=build /app/ms365_accountcreator/ ./ms365_accountcreator/
COPY docker/logging_config.json ./logging_config.json

USER 10001:10001
EXPOSE 8080
CMD ["sh", "-ec", "flask --app ms365_accountcreator:APP create_db && exec \"$@\"", "signup", "gunicorn", "--bind=0.0.0.0:8080", "--worker-tmp-dir=/tmp", "--timeout=120", "--threads=4", "--error-logfile=-", "ms365_accountcreator:APP"]
