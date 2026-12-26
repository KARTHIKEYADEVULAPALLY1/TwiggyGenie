#!/bin/sh
set -eu

# Run PostgreSQL migrations (0001-0004) and idempotent catalog seeding when DATABASE_URL is set.
if [ -n "${DATABASE_URL:-}" ]; then
  echo "Running Alembic migrations..."
  python -m alembic upgrade head
  echo "Running idempotent catalog verification & seed..."
  python -m app.db.seed
fi

# Single-worker MVP enforcement: OrderEventBus, GenieTokenStore, and ProcessLocalRateLimiter
# require --workers 1. Multi-worker deployment is unsupported without external shared state.
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
