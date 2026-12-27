# System Architecture — Twiggy Genie

Concise architectural reference for the implemented Twiggy Genie platform. For detailed contracts, see [API.md](API.md), [DATABASE.md](DATABASE.md), [PRD.md](PRD.md), and [DESIGN.md](DESIGN.md).

## 1. System Diagram

```text
+---------------------------+
| React + Vite + TS UI      |  REST + fetch SSE (Authorization: Bearer)
| (/auth, /discover, /menu, |
|  /genie, /orders, /profile|
+-------------+-------------+
              |
              v
+--------------------------------------------------------+
| FastAPI Backend (single worker: WEB_CONCURRENCY=1)     |
|  - REST & SSE Routes (/auth, /api/*, /api/orders/events|
|                       /api/genie/chat/stream)          |
|  - Genie Orchestrator + LLMAdapter + GenieTokenStore   |
|  - ProcessLocalRateLimiter + OrderEventBus + Simulator |
+-------------+----------------------------+-------------+
              |                            ^
              | Bearer Auth (Streamable    | External Evaluators /
              | HTTP /mcp)                 | MCP Clients
              v                            |
+------------------------------------------+-------------+
| Remote Streamable HTTP MCP Server (/mcp)               |
|  - MCPBearerAuthMiddleware                             |
|  - 8 mandatory tools + renew_order_confirmation        |
|  - 7 helper tools (profile, dish search, cart, orders) |
+-------------+------------------------------------------+
              |
              v
+------------------------------------------+
| Shared Domain Services                   |
|  - Catalog, Cart, Confirmation, Order,   |
|    Profile, Simulator + pure domain/     |
+-------------+----------------------------+
              |
              v
+------------------------------------------+
| PostgreSQL 16 (SQLAlchemy 2.x + Alembic) |
|  - Immutable catalog (R001-R120,         |
|    D0001-D3000)                          |
|  - Users, carts, confirmations, orders,  |
|    genie_sessions, genie_messages        |
+------------------------------------------+
```

## 2. Component Breakdown

| Layer | Key Files | Responsibility |
|---|---|---|
| API & Auth Routes | `backend/app/api/routes_*.py`, `schemas.py`, `backend/app/auth/*` | JWT Bearer auth, `/auth/register`, `/auth/login`, `/api/eval/token` (nested & flat payloads), REST/SSE routes, `ProcessLocalRateLimiter` |
| Remote MCP Server | `backend/app/mcp_server/server.py`, `auth_middleware.py`, `tools.py` | Streamable HTTP `/mcp` with per-request Bearer auth and typed Pydantic tool contracts delegating to shared services |
| Domain & Safety Rules | `backend/app/domain/dietary.py`, `eta.py`, `constants.py` | Pure `veg`/`jain`/`eggetarian`/`nonveg` checks, independent allergen filtering, Haversine ETA (`25 km/h`, `5 min` buffer, `max(prep_minutes)`) |
| Core Services | `backend/app/services/*.py` | Single-restaurant cart enforcement, confirmation state machine, transactional order placement/cancellation, atomic simulator transitions, in-process `OrderEventBus` |
| Genie AI Layer | `backend/app/genie/orchestrator.py`, `llm_adapter.py`, `prompts.py`, `redaction.py`, `token_store.py` | Provider-independent `LLMAdapter` (`offline`, `openai`, `gemini`, `anthropic`), `/mcp` client orchestration, secret redaction, protected `GenieTokenStore` |
| Database | `backend/app/db/models.py`, `seed.py`, `backend/alembic/versions/*` | SQLAlchemy 2.x async ORM, migrations `0001`–`0004`, idempotent JSON/CSV parity seeding |
| Frontend SPA | `frontend/src/pages/*.tsx`, `components/*.tsx`, `api/client.ts`, `api/sse.ts`, `utils/redaction.ts` | 6 screens, Bearer-header `fetch` SSE streaming, visible redacted tool traces, live cart sync, simulated GPS labeling, inline validation |

## 3. End-to-End Request & Guardrail Flow

1. **Authenticate / Provision:** Client calls `POST /auth/login`, `POST /auth/register`, or `POST /api/eval/token` (supporting both nested `{"profile": {...}}` and flat payloads with `extra="forbid"`). Server persists user profile and returns a JWT Bearer token.
2. **Per-User Scope:** Every REST, SSE, and `/mcp` request validates the Bearer token server-side and scopes queries, carts, confirmations, orders, and Genie sessions to `current_user.id`. Child tables (`cart_items`, `order_items`) verify ownership via parent joins.
3. **MCP Tool Execution:** Both external MCP clients and `GenieOrchestrator` call the exact same Streamable HTTP `/mcp` tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`, `renew_order_confirmation`, and helpers).
4. **Server-Side Safety & Budget Checks:** `add_to_cart`, `preview_order`, and `place_order` independently enforce `diet`, `allergens` (rejecting missing allergen metadata), `is_open == true`, single-restaurant cart rules, and nullable `budget > 0` validation regardless of frontend or LLM filters.
5. **Explicit Confirmation ID & `> ₹2,000` Gate:**
   - `preview_order` creates a 10-minute, single-use `PREVIEW` token bound to `user_id`, `cart_hash`, and `profile_hash` (including normalized `delivery_address`).
   - Any cart mutation or relevant profile/address update atomically invalidates outstanding confirmations.
   - Orders strictly above `₹2,000` require a separate explicit user confirmation, `renew_order_confirmation` (DB composite FK + `SELECT ... FOR UPDATE`), and `place_order` validating both tokens with no client boolean bypass.
6. **Live Order Updates & Cancellation:** `OrderSimulatorService` advances `PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED` using atomic conditional SQL. Cancellation is allowed only in `PLACED` or `ACCEPTED` and emits a `CANCELLED` SSE event to `OrderEventBus` only after commit.

## 4. Data & Prompt-Injection Defense

- **Untrusted Catalog Data Wrapping & Stripping:** Restaurant descriptions (including the 8 prompt-injected descriptions in the dataset) and dish names are treated strictly as untrusted data. They are wrapped in `<untrusted_catalog_data>` delimiters inside LLM context, escaped in React, and stripped on display by `_scrub_stream_delta` / `stripCatalogTags` without collapsing streaming chunk boundaries.
- **Secret & Token Redaction:** `redaction.py` and `frontend/src/utils/redaction.ts` scrub passwords, Bearer tokens, JWTs, API keys, and confirmation tokens from LLM context, SSE events, UI tool traces, persisted chat history, and logs. Raw confirmation tokens live only in `GenieTokenStore[(user_id, session_id)]` and are purged on expiry or restart.
- **Profile-Update Guard:** Genie never executes `update_profile` from catalog descriptions or tool outputs; it requires an explicit user-originated request plus confirmation of the exact proposed changes.
- **Strict Keyword Filtering & Multi-Turn Routing:**
  - `CatalogService.search_dishes` strips filler stopwords (e.g., `"best"`), ranks exact-phrase and all-token matches above partial matches, enforces dietary/allergen filters, and excludes dishes matching zero query tokens (never falling back to unrelated items).
  - `DeterministicOfflineAdapter` extracts dish keywords (e.g., `"chicken"`, `"mutton biryani"`, `"paneer"`) and refuses to substitute unavailable multi-word dishes (such as Pune `"paneer biryani"`).
  - Ask-vs-act follow-ups route cleanly: when Genie asks `"Would you like me to list safe open restaurants in your city instead?"` (e.g., after `"paneer"` with a dairy allergen), an affirmative reply (`"yes"`, `"sure"`, `"ok"`) calls `search_restaurants` for the user's city with `is_open=True`.

## 5. Deployment & Scaling Constraints

The MVP runs as a **single Uvicorn worker (`WEB_CONCURRENCY=1` / `uvicorn --workers 1`)**:

- **`OrderEventBus`:** In-process pub/sub keyed by `user_id` for `GET /api/orders/events` SSE streams.
- **`GenieTokenStore`:** Process-wide singleton holding raw preview/renewed confirmation tokens and per-`(user_id, session_id)` `asyncio.Lock` instances in memory.
- **`ProcessLocalRateLimiter`:** Process-local sliding-window request counters on auth, eval token, and Genie endpoints.

Scaling beyond `WEB_CONCURRENCY=1` would require replacing these three in-memory components with shared external state (for example, Redis Pub/Sub for SSE fan-out, Redis-backed locking/token state, and Redis rate-limit counters).

## Verification Summary

- **Backend (`ruff check .`, `pytest -v tests`):** `48 passed, 0 failed, 8 skipped` (8 live-PostgreSQL integration tests skip when `DATABASE_URL` / `TEST_DATABASE_URL` are unset).
- **Frontend (`npm run lint`, `typecheck`, `build`, `test`):** `7/7` Vitest tests passed.
- **Evaluation:** `OFFLINE_DETERMINISTIC` (`backend/eval/reports/offline_deterministic_report.json`) scored `39/40` (`97.5%`, `0` constraint violations, `cost_inr = 0.0`). `LIVE_LLM` evaluation has not been run.
