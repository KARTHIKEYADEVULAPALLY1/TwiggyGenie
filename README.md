# Twiggy Genie

An authenticated food-ordering platform with a remote Streamable HTTP MCP server (`/mcp`) and a security-hardened Genie AI assistant. Built with FastAPI, PostgreSQL 16, SQLAlchemy 2.x, the official Python MCP SDK, and React + Vite + TypeScript + Tailwind CSS.

## Live Links

| Service | URL |
|---|---|
| GitHub | https://github.com/KARTHIKEYADEVULAPALLY1/TwiggyGenie |
| Frontend | https://twiggygenie-frontend.vercel.app |
| Backend API | https://twiggygenieapi.onrender.com |
| Remote MCP Endpoint | https://twiggygenieapi.onrender.com/mcp |

## Problem Statement Requirement Checklist

| Requirement | Status | Implementation |
|---|---|---|
| Commerce Backend | Done | FastAPI REST API + PostgreSQL 16 (`routes_auth.py`, `routes_profile.py`, `routes_catalog.py`, `routes_cart.py`, `routes_orders.py`, `routes_genie.py`) |
| `POST /api/eval/token` | Done | Accepts both nested `{"profile": {...}}` and flat `{diet, allergens, city, budget}` payloads; strict `extra="forbid"`; nullable `budget` (`NULL` when omitted); returns Bearer JWT |
| 8 Mandatory MCP Tools | Done | `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order` over Streamable HTTP (`/mcp`), plus `renew_order_confirmation` and 7 helper tools (`get_profile`, `update_profile`, `search_dishes`, `update_cart_item`, `remove_from_cart`, `clear_cart`, `list_orders`) |
| Genie Agent | Done | `GenieOrchestrator` calls `/mcp` using the active user's Bearer token with streaming SSE (`POST /api/genie/chat/stream`), visible redacted tool traces, live cart sync, and provider-independent `LLMAdapter` |
| Guardrails | Done | Backend-enforced `diet` (`veg`, `jain`, `eggetarian`, `nonveg`), independent `allergens`, `budget > 0` or `NULL`, 10-min single-use confirmation tokens, `> ₹2,000` renewed confirmation gate, single-restaurant cart conflict prompt, and prompt-injection defenses |
| Immutable Dataset | Done | `120` restaurants (`R001`–`R120`), `3,000` dishes (`D0001`–`D3000`), `40` evaluation intents (`data/intents.json`); `spice_level = 0` and `price_band` `1–3` preserved; dishes keyed strictly by `dish_id` |

## Key Architecture & Security Highlights

- **Server-Side Confirmation IDs:** Raw preview and renewed confirmation tokens remain exclusively in `GenieTokenStore` keyed by `(user_id, session_id)` with per-session `asyncio.Lock` serialization. Raw tokens are never sent to the LLM, browser SSE stream, chat history, or logs (external `/mcp` clients still receive raw tokens directly).
- **Remote Streamable HTTP `/mcp`:** Authenticated via `MCPBearerAuthMiddleware` (`Authorization: Bearer <token>`); Genie and external evaluators share the exact same `/mcp` tool surface and domain services.
- **Untrusted Catalog Tag Stripping:** Restaurant descriptions and dish names are wrapped in `<untrusted_catalog_data>` delimiters for LLM prompts, escaped in the UI, and stripped cleanly by `stripCatalogTags` (while preserving SSE streaming chunk spaces) so prompt injections never alter profile state or rendered text.
- **Strict `search_dishes` Token Filtering:** Tokenizes queries, strips filler stopwords (e.g., `"best"`), ranks exact-phrase and all-token matches above partial matches, enforces dietary/allergen safety, and never falls back to unrelated dishes.
- **Ask-vs-Act Logic:** Genie confirms before replacing a single-restaurant cart, before calling `update_profile`, before calling `place_order`, and separately before `renew_order_confirmation` for totals `> ₹2,000`. Multi-turn affirmative replies (e.g., `"paneer"` with dairy allergen → `"yes"`) route directly to `search_restaurants` for the user's city.

## Tech Stack & Local Setup

- **Backend:** Python 3.11+, FastAPI, Uvicorn, SQLAlchemy 2.x async (`asyncpg`), Alembic, Pydantic v2, `mcp` SDK (`backend/`)
- **Frontend:** React 18, Vite, TypeScript (`strict: true`), Tailwind CSS, Vitest (`frontend/`)
- **Database:** PostgreSQL 16 (Docker Compose or managed PostgreSQL)

### Backend
```bash
cd backend
python -m venv .venv
.\.venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
python -m app.db.seed
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Required environment variables (set in `.env`; see `.env.example` for names, never commit real secrets):
`DATABASE_URL`, `JWT_SECRET_KEY`, `CORS_ORIGINS`, `LLM_PROVIDER` (`offline` | `openai` | `gemini` | `anthropic`), and optional `LLM_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL`.

### Frontend
```bash
cd frontend
npm install
npm run dev
```

Set `VITE_API_URL` to your backend URL (e.g., `http://localhost:8000`).

### Connecting an MCP Client
```json
{
  "mcpServers": {
    "twiggy-genie": {
      "type": "streamable-http",
      "url": "https://twiggygenieapi.onrender.com/mcp",
      "headers": {
        "Authorization": "Bearer <TOKEN_FROM_EVAL_OR_LOGIN>"
      }
    }
  }
}
```

## Verification & Known Limitations

### Test Results
- **Backend (`ruff check .` & `pytest -v tests`):** `48 passed, 0 failed, 8 skipped` (the 8 skipped tests are live-PostgreSQL integration tests skipped when `DATABASE_URL` / `TEST_DATABASE_URL` are unset).
- **Frontend (`npm run lint`, `npm run typecheck`, `npm run build`, `npm run test`):** `7/7` Vitest tests passed; lint, TypeScript check, and Vite build passed.
- **MCP Inspector CLI:** Not run locally (`@modelcontextprotocol/inspector` is not installed in the sandbox).

### Offline vs. Live LLM Evaluation
- **Offline Deterministic (`OFFLINE_DETERMINISTIC`):** Recorded in `backend/eval/reports/offline_deterministic_report.json` (`39/40` = `97.5%`, `0` constraint violations, `1.2` avg tool calls, `302.27 ms` avg latency, `cost_inr = 0.0`). Intent #5 refused unavailable `"paneer biryani"` in Pune rather than fabricating a dish.
- **Live LLM (`LIVE_LLM`):** Not run (no live `LLM_API_KEY` configured in this environment). Offline deterministic results do **not** establish live LLM NLU or tool-selection quality.

### Single-Worker Constraint (`WEB_CONCURRENCY=1`)
Run the backend with a single worker (`WEB_CONCURRENCY=1` / `uvicorn --workers 1`). The MVP uses three process-local in-memory components that do not share state across OS worker processes:
- `OrderEventBus` (SSE fan-out for `GET /api/orders/events`)
- `GenieTokenStore` (protected confirmation tokens and per-session locks)
- `ProcessLocalRateLimiter` (per-IP sliding-window request limits)

## Demo Flow

1. **Authenticate / Provision:** Sign in via `/auth` or call `POST /api/eval/token` with a dietary/allergen profile (`veg`, `jain`, `eggetarian`, or `nonveg`).
2. **Discover Safe Food:** Browse `/discover` or ask `/genie` (e.g., `"Open biryani places in Hyderabad"` or `"chicken"`). Verify safety badges and `blocked_reasons` on `/restaurants/:id`.
3. **Handle Unavailable / Unsafe Requests:** Ask `"paneer"` with a dairy allergen (or `"paneer biryani"` in Pune). Confirm Genie refuses safely without fabricating dishes, then reply `"yes"` to list open restaurants in your city.
4. **Preview & Confirm Order:** Add dishes to cart, review the pricing breakdown (`Subtotal`, `Delivery: ₹0 (Free)`, `Total`), and approve the 10-minute confirmation preview (orders `> ₹2,000` trigger a second explicit renewal step).
5. **Track & Cancel Live:** Watch simulated order progression on `/orders` via Bearer-authenticated SSE (`PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED`, or cancel while `PLACED`/`ACCEPTED`).
