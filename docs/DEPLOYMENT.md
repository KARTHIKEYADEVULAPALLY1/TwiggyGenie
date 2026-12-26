# Deployment & Operations Guide — Twiggy Genie

**Sources of Truth:** [ARCHITECTURE.md](file:///c:/Users/karth/Documents/TwiggyGenie/ARCHITECTURE.md), [DATABASE.md](file:///c:/Users/karth/Documents/TwiggyGenie/DATABASE.md), [API.md](file:///c:/Users/karth/Documents/TwiggyGenie/API.md).

---

## 1. Mandatory Single-Worker MVP Constraint (`--workers 1`)

The Twiggy Genie backend **must run with exactly one Uvicorn worker (`--workers 1`)**:

- `OrderEventBus` (backing `GET /api/orders/events` SSE) is an in-process pub/sub bus partitioned by `user_id`.
- `GenieTokenStore` holds protected preview and renewed confirmation tokens per `(user_id, session_id)` inside process memory.
- `ProcessLocalRateLimiter` stores per-IP sliding-window counters inside process memory.

> [!IMPORTANT]
> Running `--workers > 1` is **unsupported** for this MVP because in-memory SSE streams, `GenieTokenStore`, and process-local rate limits do not synchronize across OS worker processes. Multi-worker scaling would require shared external infrastructure (such as Redis Pub/Sub and Redis state stores).

---

## 2. Environment Setup

1. Copy `.env.example` to `.env` at the repository root (never commit `.env` or hardcode secrets):
   - Set a strong `POSTGRES_PASSWORD`
   - Set a long random `JWT_SECRET_KEY` (at least 32 random bytes)
   - Set `CORS_ORIGINS` to match the exact frontend origin(s), e.g., `http://localhost:5173,http://127.0.0.1:5173`
   - Leave `LLM_PROVIDER=offline` for zero-cost offline evaluation/operation, or configure `LLM_PROVIDER` (`openai` | `gemini` | `anthropic`), `LLM_API_KEY`, and `LLM_MODEL` from environment variables.

---

## 3. Docker Compose Full-Stack Deployment (PostgreSQL 16 + Single-Worker Backend + Frontend)

```bash
docker compose up --build -d
```

What this starts:
1. **`postgres` (`postgres:16-alpine`)**: Exposes `5432` with `pg_isready` health check and persistent `pgdata` volume.
2. **`backend` ([backend/Dockerfile](file:///c:/Users/karth/Documents/TwiggyGenie/backend/Dockerfile))**:
   - Mounts `./data:/app/data:ro` read-only.
   - [backend/entrypoint.sh](file:///c:/Users/karth/Documents/TwiggyGenie/backend/entrypoint.sh) runs:
     - `python -m alembic upgrade head` (migrations `0001` through `0004`)
     - `python -m app.db.seed` (validates parity & counts and seeds `R001`–`R120` + `D0001`–`D3000` idempotently)
     - `exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1`
   - Exposes `GET /health` (`200 OK` when PostgreSQL is reachable; `503` otherwise) and Streamable HTTP `/mcp`.
3. **`frontend` ([frontend/Dockerfile](file:///c:/Users/karth/Documents/TwiggyGenie/frontend/Dockerfile))**:
   - Builds the Vite production bundle with `VITE_API_URL` and serves it on port `5173` via Nginx ([frontend/nginx.conf](file:///c:/Users/karth/Documents/TwiggyGenie/frontend/nginx.conf)) with `proxy_buffering off;` for SSE and `/mcp`.

---

## 4. Local Manual Run (Without Docker Backend/Frontend Containers)

1. Start PostgreSQL 16 (`docker compose up -d postgres`).
2. Run migrations & idempotent seeding from `backend/`:
   ```bash
   python -m alembic upgrade head
   python -m app.db.seed
   ```
3. Start the single-worker FastAPI + `/mcp` backend:
   ```bash
   uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
   ```
4. Start the React/Vite frontend from `frontend/`:
   ```bash
   npm run dev
   ```
5. Verify live PostgreSQL integration & MCP tests (with `DATABASE_URL` set):
   ```bash
   python -m pytest tests/integration/ tests/mcp/ -v
   ```
