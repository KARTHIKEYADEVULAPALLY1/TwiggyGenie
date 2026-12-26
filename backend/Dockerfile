FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app/backend

COPY backend/pyproject.toml ./pyproject.toml
COPY backend/app ./app
COPY backend/alembic ./alembic
COPY backend/alembic.ini ./alembic.ini
COPY backend/eval ./eval
COPY backend/entrypoint.sh ./entrypoint.sh
COPY data /app/data

RUN pip install --upgrade pip && \
    pip install . && \
    chmod +x /app/backend/entrypoint.sh && \
    adduser --disabled-password --gecos "" twiggy && \
    chown -R twiggy:twiggy /app/backend

USER twiggy

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=5 \
  CMD python -c "import urllib.request, sys; r = urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3); sys.exit(0 if r.status == 200 else 1)"

ENTRYPOINT ["/app/backend/entrypoint.sh"]
