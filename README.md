# Twiggy Genie

**Twiggy Genie** is an authenticated food-ordering platform, Streamable HTTP **Model Context Protocol (MCP)** server (`/mcp`), and security-hardened **Genie AI assistant** built with **FastAPI**, **PostgreSQL 16**, **SQLAlchemy 2.x**, the **official Python MCP SDK (`mcp==2.4.1`)**, and a **React + Vite + TypeScript + Tailwind CSS** web application.

---

## Key Capabilities & Architecture

```text
React + Vite SPA ──(REST + fetch SSE + Bearer)──▶ FastAPI Backend (--workers 1)
                                                    ├── /auth/register, /auth/login, /api/eval/token
                                                    ├── /api/profile, /api/restaurants, /api/dishes
                                                    ├── /api/cart/*, /api/orders/*, /api/orders/events (SSE)
                                                    ├── /api/genie/chat/stream (SSE), /api/genie/history
                                                    └── /mcp (Streamable HTTP MCP w/ Bearer auth)
                                                          ▲
External MCP Evaluators / Clients ────────────────────────┤ (shared /mcp endpoint)
Genie Orchestrator + GenieTokenStore + LLMAdapter ────────┘
                                                    │
                                                    ▼
                                          Domain Services + PostgreSQL 16
```

- **Immutable Catalog Preservation:** Seeds exact dataset records (`R001`–`R120` restaurants, `D0001`–`D3000` dishes, `430` `spice_level = 0` rows, `price_band` `1–3`) with JSON/CSV parity validation and `dish_id`-keyed cart/order operations. See [DATABASE.md](file:///c:/Users/karth/Documents/TwiggyGenie/DATABASE.md).
- **Backend-Only Safety & Dietary Enforcement:** Enforces `veg`, `jain`, `eggetarian`, and `nonveg` diets, independent `allergens` filtering (including `nonveg` dishes containing `"egg"` and rejecting missing allergen metadata), `is_open == true`, and single-restaurant cart constraints inside domain services regardless of frontend filters.
- **Confirmation State Machine:**
  - `preview_order` generates a 10-minute TTL, single-use, user- and snapshot-bound `PREVIEW` token (`profile_hash` includes normalized `delivery_address`).
  - Cart mutations or relevant profile/address updates atomically invalidate outstanding confirmations.
  - Orders strictly above ₹2,000 (`requires_additional_confirmation: true`) require a separate explicit user confirmation, `renew_order_confirmation` (enforced via DB composite FK + `SELECT ... FOR UPDATE`), and `place_order` validating both tokens (rejecting client-supplied booleans).
- **Protected `GenieTokenStore` & Guardrails:**
  - Raw preview and renewed tokens stay strictly inside the process-wide `GenieTokenStore` keyed by `(user_id, session_id)` with per-session `asyncio.Lock` serialization and automatic cleanup on 10-min expiry or restart (no guessing/reconstruction).
  - Untrusted restaurant descriptions and dish fields are wrapped in `<untrusted_catalog_data>` delimiters; passwords, JWTs, API keys, and confirmation tokens are scrubbed from LLM context, SSE streams, UI tool traces, persisted chat history, and logs.
  - Genie never runs `update_profile` from catalog descriptions (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`, etc.) and requires an explicit user-originated request plus confirmation before updating persisted preferences.
- **Live Simulated Order Tracking:** `OrderSimulatorService` advances orders sequentially (`PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED`) via atomic conditional SQL, respects cancellation rules (`PLACED`/`ACCEPTED` only, emitting post-commit `CANCELLED` SSE events), and clearly labels tracking in the UI as simulated status updates (not real rider GPS).

---

## Remote MCP Server (`/mcp`) Client Configuration

Provision a Bearer token via the evaluator endpoint (or normal login):

```bash
curl -s -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Connect **Cursor**, **Claude Desktop**, or **MCP Inspector** to the remote Streamable HTTP server:

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "type": "streamable-http",
      "url": "http://localhost:8000/mcp",
      "headers": {
        "Authorization": "Bearer <TOKEN_FROM_EVAL_OR_LOGIN>"
      }
    }
  }
}
```

### Exposed MCP Tools
- **8 Mandatory Challenge Tools:** `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`
- **Mandatory High-Value Helper:** `renew_order_confirmation`
- **Permitted Helpers:** `get_profile`, `update_profile`, `search_dishes`, `update_cart_item`, `remove_from_cart`, `clear_cart`, `list_orders`

---

## Setup & Single-Worker (`--workers 1`) Deployment

> **MVP Runtime Constraint:** Run the backend with **`--workers 1`** only. The in-process `OrderEventBus`, `GenieTokenStore`, and `ProcessLocalRateLimiter` do not share state across multiple OS worker processes.

### Docker Compose (Recommended)
```bash
cp .env.example .env
# Edit .env and set strong POSTGRES_PASSWORD and JWT_SECRET_KEY
docker compose up --build -d
```

See [docs/DEPLOYMENT.md](file:///c:/Users/karth/Documents/TwiggyGenie/docs/DEPLOYMENT.md) for manual local setup, Alembic `0001`–`0004` migrations, idempotent `python -m app.db.seed`, Nginx SSE proxy config, and environment variable reference.

---

## M6 Evaluation Results

Evaluation suites remain strictly separated between deterministic offline checks and opt-in live LLM runs.

### `OFFLINE_DETERMINISTIC` Run (Observed in [offline_deterministic_report.json](file:///c:/Users/karth/Documents/TwiggyGenie/backend/eval/reports/offline_deterministic_report.json))
Command executed: `.\.venv\Scripts\python.exe -m eval.run_offline_eval --limit 40`

| Metric | Observed Value |
|---|---|
| `suite_mode` | `OFFLINE_DETERMINISTIC` |
| `db_backend` | `in_memory_relational` (`DATABASE_URL` unset in sandbox) |
| `llm_provider` / `llm_model` | `offline` / `deterministic-offline-v1` |
| `total_intents` | `40` |
| `passed_intents` | `39 / 40` (`97.5%`) — Intent #5 refused unavailable `"paneer biryani"` in Pune rather than fabricating a dish |
| `constraint_violations` | `0` |
| `avg_tool_calls` | `1.2` |
| `avg_latency_ms` | `302.27 ms` |
| `cost_inr` | `₹0.0` |

> **Important:** `OFFLINE_DETERMINISTIC` metrics verify deterministic API/MCP/backend enforcement at ₹0 cost and **do not** establish live LLM NLU or tool-selection quality.

### `LIVE_LLM` Run
- **Status:** Not yet executed (no live `LLM_API_KEY` configured).
- Run opt-in via [run_live_llm_eval.py](file:///c:/Users/karth/Documents/TwiggyGenie/backend/eval/run_live_llm_eval.py) once `LLM_PROVIDER` (`openai` | `gemini` | `anthropic`) and `LLM_API_KEY` are configured in `.env`.

---

## Project Documentation
- [PRD.md](file:///c:/Users/karth/Documents/TwiggyGenie/PRD.md)
- [ARCHITECTURE.md](file:///c:/Users/karth/Documents/TwiggyGenie/ARCHITECTURE.md)
- [DATABASE.md](file:///c:/Users/karth/Documents/TwiggyGenie/DATABASE.md)
- [API.md](file:///c:/Users/karth/Documents/TwiggyGenie/API.md)
- [DESIGN.md](file:///c:/Users/karth/Documents/TwiggyGenie/DESIGN.md)
- [AGENTS.md](file:///c:/Users/karth/Documents/TwiggyGenie/AGENTS.md)
- [docs/DEPLOYMENT.md](file:///c:/Users/karth/Documents/TwiggyGenie/docs/DEPLOYMENT.md)
- [docs/FINAL_AUDIT.md](file:///c:/Users/karth/Documents/TwiggyGenie/docs/FINAL_AUDIT.md)
