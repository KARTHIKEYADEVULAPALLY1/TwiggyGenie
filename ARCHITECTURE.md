# System Architecture — Twiggy Genie

**Sources of Truth:** [PRD.md](file:///c:/Users/karth/Documents/TwiggyGenie/PRD.md), [PROBLEM_STATEMENT.md](file:///c:/Users/karth/Documents/TwiggyGenie/docs/PROBLEM_STATEMENT.md), [DATASET_INSPECTION_REPORT.md](file:///c:/Users/karth/Documents/TwiggyGenie/docs/DATASET_INSPECTION_REPORT.md).  
**Status:** Implemented (Phases 1–12 + post-launch polish; single-worker `--workers 1` MVP).

---

## 1. Recommended Tech Stack & Reasoning

| Layer | Technology | Reasoning |
|---|---|---|
| **Backend API & SSE** | Python 3.11+, FastAPI, Uvicorn, Pydantic v2 | Strong static typing, native async SSE streaming, clean dependency injection, and seamless mounting of ASGI MCP apps. |
| **Database & Migrations** | PostgreSQL 16, SQLAlchemy 2.x (async + `asyncpg`), Alembic | Native `ARRAY(Text)` + `JSONB` support, `CHECK` constraints for `diet`/`order_status`/`spice_level`, atomic conditional `UPDATE`s for confirmation single-use and simulator transition locking. |
| **MCP Server** | Official Python `mcp` SDK (`FastMCP` / Streamable HTTP) | Standards-compliant Streamable HTTP transport (`/mcp`), typed tool schemas from Pydantic models, shared ASGI bearer-token auth. |
| **Auth & Crypto** | `PyJWT`, `pwdlib[argon2]` (or `bcrypt`), `hashlib` (SHA-256) | Standard stateless JWT user bearer tokens + hashed opaque confirmation tokens; zero hardcoded secrets. |
| **AI / LLM Layer** | Provider-independent `LLMAdapter` (`httpx` + `DeterministicOfflineAdapter`) | Supports OpenAI-compatible, Gemini, and Anthropic REST APIs via env vars while keeping backend and `OFFLINE_DETERMINISTIC` M6 evaluation independent of paid APIs. |
| **Frontend** | React 18+, Vite, TypeScript, Tailwind CSS | Fast typed SPA with `fetch` `ReadableStream` SSE client (allowing `Authorization: Bearer` headers without query-string token exposure). |
| **Testing & QA** | `pytest`, `pytest-asyncio`, `httpx`, Vitest / Playwright | Covers unit, DB isolation, MCP Streamable HTTP protocol, SSE streaming, UI flows, and separated M6 evaluation suites. |

---

## 2. High-Level System Architecture

```mermaid
flowchart LR
    UI["React + Vite + TS Frontend"] -->|"REST + Auth Headers"| API["FastAPI App"]
    UI -->|"POST /api/genie/chat/stream (SSE via fetch)"| API
    UI -->|"GET /api/orders/events (SSE via fetch)"| API
    EXT["External MCP Clients / Evaluators"] -->|"POST /api/eval/token & Streamable HTTP /mcp (Bearer)"| MCP["MCP Server (Official Python SDK)"]
    API -->|"Bearer Auth"| MCP
    API --> SVC["Shared Domain Services"]
    MCP --> SVC
    GENIE["Genie Orchestrator + LLMAdapter"] -->|"Authenticated Streamable HTTP Client (/mcp)"| MCP
    SVC --> DB[("PostgreSQL 16")]
    SIM["OrderSimulatorService (asyncio / test-stepped)"] -->|"Atomic Conditional SQL"| DB
    SIM -->|"User-Scoped Events"| BUS["In-Process OrderEventBus"]
    BUS --> API
```

### Key Architectural Invariant: Single-Worker MVP Deployment Model (Fixes 3 & 6)
The MVP backend runs as a **single Uvicorn worker process (`--workers 1`)** in both local Docker/CLI setups and challenge evaluation deployments:
- **PostgreSQL 16 via Docker Compose:** Local development provisions PostgreSQL 16 via `docker-compose.yml` (configured through `DATABASE_URL` in `.env`).
- **In-Process `OrderEventBus`:** User-scoped SSE order updates (`GET /api/orders/events`) use an in-process `OrderEventBus`. Multiple backend workers are **unsupported** in this MVP implementation because an in-process event bus does not broadcast across OS processes.
- **Process-Wide `GenieTokenStore`:** Protected raw preview and renewed confirmation tokens reside solely in process memory keyed by `(user_id, session_id)` with per-session `asyncio.Lock` serialization. Multiple workers would not share token state or locks.
- **Process-Local `ProcessLocalRateLimiter`:** Per-IP / per-endpoint rate limit counters are explicitly **process-local** in-memory structures under the single-worker MVP model (never claimed as globally distributed counters across multiple workers).
- **Future Multi-Worker Path (Out of Scope for MVP):** Supporting `--workers > 1` would require replacing `OrderEventBus`, `GenieTokenStore`, and `ProcessLocalRateLimiter` with shared external infrastructure (e.g., Redis Pub/Sub + Redis state/counters).

### Key Architectural Invariant: Single Source of Truth in Domain Services
All business logic—diet/allergen validation, restaurant `is_open` checks, Haversine ETA calculation, single-restaurant cart replacement prompts, confirmation generation/invalidation/consumption, and order lifecycle transitions—lives in `backend/app/services/`. Both FastAPI REST endpoints and MCP tool handlers delegate to these exact services.

### Key Architectural Invariant: Genie Uses the Same Streamable HTTP MCP Endpoint
Per [AGENTS.md](file:///c:/Users/karth/Documents/TwiggyGenie/AGENTS.md) §1 (`MCP Parity`) and [PRD.md](file:///c:/Users/karth/Documents/TwiggyGenie/PRD.md) (`FR-8`), Genie does **not** bypass MCP or call internal order-placement helpers directly. Instead, Genie runs an authenticated MCP client session against `/mcp` using the active user's Bearer token (over in-process ASGI transport or configured loopback URL) so external evaluators and Genie experience identical tool contracts, authorization, and safety guarantees.

---

## 3. Folder Structure

```text
TwiggyGenie/
├── data/                              # Immutable supplied datasets (read-only)
├── docs/                              # Problem statement, inspection report, prompts
├── PRD.md / ARCHITECTURE.md / DATABASE.md / API.md / DESIGN.md / AGENTS.md
├── docker-compose.yml                 # Local PostgreSQL 16 service
├── .env.example                       # Documented env vars (no real secrets)
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── alembic/versions/
│   ├── app/
│   │   ├── main.py                    # FastAPI app, lifespan, CORS, mount /mcp
│   │   ├── config.py                  # Pydantic BaseSettings from env vars
│   │   ├── db/
│   │   │   ├── session.py             # AsyncEngine & AsyncSessionLocal
│   │   │   ├── models.py              # SQLAlchemy 2.x ORM models
│   │   │   └── seed.py                # Idempotent verbatim seeder (R001-R120, D0001-D3000)
│   │   ├── auth/
│   │   │   ├── security.py            # Password hashing, JWT issue/verify, Bearer extractor
│   │   │   └── dependencies.py        # FastAPI get_current_user & MCP context user binding
│   │   ├── domain/
│   │   │   ├── dietary.py             # Pure diet/allergen validation rules & constants
│   │   │   └── eta.py                 # Haversine + 25 km/h + 5-min buffer + ceil + city centroids
│   │   ├── services/
│   │   │   ├── catalog_service.py     # Search restaurants/dishes, get_menu, server-side filters
│   │   │   ├── profile_service.py     # Persistent preference memory & confirmation invalidation
│   │   │   ├── cart_service.py        # Single-restaurant cart, replace prompt, invalidation
│   │   │   ├── confirmation_service.py# Preview + renew_order_confirmation + 10m TTL state machine
│   │   │   ├── order_service.py       # place_order full revalidation, track_order, cancel_order
│   │   │   └── simulator_service.py   # Deterministic order progression & OrderEventBus
│   │   ├── mcp_server/
│   │   │   ├── server.py              # Official Python MCP SDK Streamable HTTP server (/mcp)
│   │   │   ├── auth_middleware.py     # ASGI Bearer auth + per-request user_id contextvar
│   │   │   └── tools.py               # 8 mandatory tools + renew_order_confirmation + helpers
│   │   ├── genie/
│   │   │   ├── llm_adapter.py         # Provider-independent LLMAdapter + DeterministicOfflineAdapter
│   │   │   ├── prompts.py             # Anti-injection system framing (<untrusted_catalog_data>)
│   │   │   ├── redaction.py           # Secret/token redactor for UI tool traces & logs
│   │   │   ├── token_store.py         # Process-wide GenieTokenStore keyed by (user_id, session_id)
│   │   │   └── orchestrator.py        # Streaming Genie loop, tool traces, 4-step & >2000 UX gates
│   │   └── api/
│   │       ├── routes_auth.py         # /auth/register, /auth/login, /api/eval/token
│   │       ├── routes_profile.py      # /api/profile
│   │       ├── routes_catalog.py      # /api/restaurants, /api/dishes
│   │       ├── routes_cart.py         # /api/cart/*
│   │       ├── routes_orders.py       # /api/orders/* + /api/orders/events (SSE)
│   │       └── routes_genie.py        # /api/genie/chat/stream (SSE), /api/genie/history
│   ├── eval/
│   │   ├── run_offline_eval.py        # M6 OFFLINE_DETERMINISTIC suite (>=25 intents, cost=0)
│   │   └── run_live_llm_eval.py       # M6 LIVE_LLM suite (NLU, multi-turn, injection, metrics)
│   └── tests/
│       ├── unit/                      # Dietary, ETA, confirmation state machine, redaction, simulator
│       ├── integration/               # Auth, /api/eval/token, REST filters, DB isolation, SSE
│       └── mcp/                       # Streamable HTTP MCP client tests, 8 tools, >2000 flow
└── frontend/
    ├── package.json
    ├── vite.config.ts
    ├── tsconfig.json
    └── src/
        ├── api/                       # Typed REST + fetch-based SSE clients
        ├── context/                   # AuthContext, CartContext (auto-synced)
        ├── components/                # FilterBar, RestaurantCard, DishRow, LiveCartPanel, ToolTrace, etc.
        └── pages/                     # AuthPage, DiscoverPage, MenuPage, CheckoutPage, OrdersPage, GeniePage
```

---

## 4. Authentication & Per-User Isolation Across REST, MCP & SSE

1. **Token Types & Endpoints:**
   - `POST /auth/register` & `POST /auth/login`: Standard email/password registration & login issuing JWT Bearer tokens (`sub = str(user.id)`).
   - `POST /api/eval/token`: Mandatory evaluator provisioning endpoint accepting `{"diet", "allergens", "city", "budget?"}` (`budget` optional/nullable, stored as `NULL` when omitted). Creates a fresh isolated `users` row (`is_eval_user = true`) and returns `{"token": "<jwt>"}`. Never substitutes `/auth/login`.
2. **Unified Bearer Verification:**
   - Every protected REST endpoint, SSE endpoint (`GET /api/orders/events`, `POST /api/genie/chat/stream`), and the Streamable HTTP MCP endpoint (`/mcp`) validates `Authorization: Bearer <token>` via `verify_access_token()` and resolves `current_user` from PostgreSQL.
   - Missing/invalid/expired tokens return `401 Unauthorized`.
   - **No tokens in URLs:** Frontend uses `fetch()` with `ReadableStream` for SSE rather than browser `EventSource` so Bearer tokens never appear in query parameters, browser history, or proxy access logs.
3. **Cross-User Isolation:**
   - Every profile, cart, confirmation, order, SSE subscription, and Genie session query filters explicitly by `user_id == current_user.id`. Any access attempt to another user's resource returns `403`/`404` without leaking existence.

---

## 5. Discovery Filtering vs. Backend Order Validation (Design Requirement #1)

### Restaurant-Level Dietary Filtering Behavior
When `search_restaurants` receives user-profile or explicit dietary/allergen constraints (or dish-level constraints such as `max_price` or `max_eta_minutes` or `spice_level`):
- A restaurant matches if and only if:
  1. Restaurant-level filters match (`city`, `cuisine`, `is_open`, `min_rating`, `price_band`, `name`/`cuisine` query), **AND**
  2. There **exists at least one dish** (`EXISTS (SELECT 1 FROM dishes d WHERE d.restaurant_id = r.id AND ...)`) in that restaurant satisfying:
     - The active `diet` rule (`veg`, `jain`, `eggetarian`, `nonveg`),
     - The active `allergens` exclusion (`NOT (d.allergens && :user_allergens)`),
     - Any requested dish-level filter (`max_price`, `spice_level`, `max_eta_minutes`).
- `search_restaurants` returns `matching_dish_count` alongside each restaurant so users/Genie see how many safe/matching dishes are available even when a restaurant also sells non-matching dishes (e.g., `R001` has both `veg` and `nonveg` dishes).
- `get_menu` returns the restaurant's dishes annotated with `is_safe_for_user: bool` and `blocked_reasons: list[str]` (or filters to safe-only when `safe_only=true`).

### Strict Boundary: Discovery Never Replaces Order Validation
- Discovery filtering is strictly a read-time convenience. Even if a client skips `search_restaurants`, passes `safe_only=false`, or calls `add_to_cart("D0002")` directly via REST or MCP:
  - `CartService.add_to_cart` **independently** re-queries the authenticated user's profile and dish record and rejects (`422`) any `diet` or `allergens` violation or `is_open == false` restaurant.
  - `ConfirmationService.preview_order` and `OrderService.place_order` **independently** revalidate every item in the cart against current user `diet`, `allergens`, and `is_open` immediately before confirmation and before order creation.

---

## 6. Confirmation State Machine & High-Value Genie Gate (Design Requirement #3)

```mermaid
stateDiagram-v2
    [*] --> PREVIEW_ACTIVE: "preview_order (10m TTL, cart_hash, profile_hash incl. delivery_address)"
    PREVIEW_ACTIVE --> INVALIDATED: "cart mutation OR profile change (diet/allergens/city/delivery_address/coords/budget)"
    PREVIEW_ACTIVE --> EXPIRED: "now >= expires_at (10m)"
    PREVIEW_ACTIVE --> CONSUMED: "place_order (if total <= 2000)"
    PREVIEW_ACTIVE --> RENEWAL_PENDING: "if total > 2000 (requires_additional_confirmation=true)"
    RENEWAL_PENDING --> RENEWED_ACTIVE: "renew_order_confirmation (after explicit user approval, 10m TTL)"
    RENEWED_ACTIVE --> INVALIDATED: "cart mutation OR profile change"
    RENEWED_ACTIVE --> EXPIRED: "now >= expires_at (10m)"
    RENEWED_ACTIVE --> CONSUMED: "place_order (consumes BOTH preview + renewed tokens atomically)"
```

### Invalidation Rules & Address Snapshot Binding (Fix 1)
1. **Canonical `profile_hash` includes `delivery_address`:** `profile_hash` is computed canonically from `(diet, sorted(allergens), city, normalized_delivery_address, delivery_lat, delivery_lng, budget)`.
2. **Cart changes (`add_to_cart`, `update_cart_item`, `remove_from_cart`, `clear_cart`, cart replacement):** Increments `carts.version` and atomically marks all unconsumed, non-invalidated rows in `order_confirmations` for that `user_id` as `invalidated_at = NOW(), invalidation_reason = 'CART_MODIFIED'`.
3. **Relevant profile changes (`update_profile` changing `diet`, `allergens`, `city`, `delivery_address`, `delivery_lat`, `delivery_lng`, or `budget`):** Atomically marks all unconsumed, non-invalidated confirmations for that `user_id` as `invalidated_at = NOW(), invalidation_reason = 'PROFILE_MODIFIED'`.
4. **Address Revalidation & Order Snapshotting:** `preview_order` snapshots `delivery_address`, `delivery_lat`, and `delivery_lng` onto the confirmation record. `place_order` revalidates the user's current address/coordinates against `profile_hash` immediately before order creation and snapshots the approved `delivery_address`, `delivery_lat`, and `delivery_lng` into `orders`, ensuring preview and order placement can never silently use different addresses.
5. **Expiration (10-minute TTL):** Both `PREVIEW` and `RENEWED_HIGH_VALUE` tokens expire 10 minutes after creation (`expires_at = created_at + interval '10 minutes'`), verified against DB `NOW()` during `renew_order_confirmation` and `place_order`.
6. **Snapshot binding:** Every validation compares current `cart_hash` and `profile_hash` against the stored confirmation hashes. Any mismatch rejects the request.

### How Genie Obtains Separate Approval for Orders `> ₹2,000` (and Standard 4-Step UX)
1. **Every order (`<= ₹2,000` or `> ₹2,000`):**
   - Genie invokes `preview_order`, displays the **itemized cart preview**, **exact total (INR)**, and **ETA (minutes)**, and waits for an explicit affirmative user response before proceeding.
2. **Additional Gate when `total > ₹2,000` (`requires_additional_confirmation: true`):**
   - After the user approves the preview (or if `total > 2000` was not yet separately authorized), Genie explicitly informs the user that the order exceeds ₹2,000 (showing the exact total `₹<total>`) and asks for a **separate explicit affirmative approval** to proceed with the high-value order (`asks_again_above_2000`).
   - Only after receiving that separate affirmative user message in a subsequent turn may Genie invoke `renew_order_confirmation`.
   - `renew_order_confirmation` verifies the original `PREVIEW` token is valid, unexpired, unconsumed, and `total_amount > 2000`, then generates a distinct single-use `RENEWED_HIGH_VALUE` token bound to the exact `user_id`, `cart_hash`, `profile_hash`, and `total_amount`.
   - Genie then calls `place_order` using the protected server-side tokens stored in orchestrator state.
   - **Never** accept a client-supplied boolean (e.g. `confirmed=true`) to bypass `renew_order_confirmation` or `preview_order`.

---

## 7. Deterministic Order Simulator & SSE Architecture (Design Requirement #2)

### Lifecycle & Configurable Cadence
- Exact status progression: `PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED`.
- `PLACED` and `ACCEPTED` are cancellable (`→ CANCELLED`); `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, and `CANCELLED` are non-cancellable.
- Configuration via env vars:
  - `ORDER_SIMULATOR_ENABLED` (`true` in dev/runtime; `false` in deterministic unit/integration tests that invoke `OrderSimulatorService` directly).
  - `ORDER_SIMULATOR_STEP_SECONDS` (e.g., `15.0` default in dev; small value like `0.05` in live-SSE tests).
  - `ORDER_SIMULATOR_POLL_SECONDS` (ticker sleep interval).

### Duplicate-Transition & Cancellation-Race Prevention
1. Each order stores `status`, `version`, and `next_transition_at`.
2. When advancing a due order (either from the background ticker or from deterministic test calls `step_order(order_id)` / `advance_due_orders(now)`):
   - The simulator executes an atomic conditional update per step:
     ```sql
     UPDATE orders
     SET status = :next_status,
         version = version + 1,
         status_updated_at = :now,
         next_transition_at = :next_at
     WHERE id = :order_id
       AND status = :expected_status
       AND version = :expected_version
     RETURNING id, user_id, status, eta_minutes, status_updated_at;
     ```
   - `cancel_order` uses an equally atomic conditional update:
     ```sql
     UPDATE orders
     SET status = 'CANCELLED',
         version = version + 1,
         status_updated_at = :now,
         next_transition_at = NULL
     WHERE id = :order_id
       AND user_id = :user_id
       AND status IN ('PLACED', 'ACCEPTED')
     RETURNING id, status;
     ```
3. **Why duplicates and post-cancel progressions are impossible (Fix 5):**
   - Only one transaction can match `status = :expected_status AND version = :expected_version`. If `cancel_order` wins first, `status` becomes `CANCELLED` (`version` increments, `next_transition_at = NULL`), so the simulator updates `0` rows and emits **no** transition event.
   - An SSE event is published to `OrderEventBus` **only after** the DB transaction commits and `rowcount == 1`.
   - **Cancellation SSE emission:** When `cancel_order` commits successfully (`rowcount == 1`), it immediately publishes a user-scoped `order_status` event (`status: "CANCELLED"`, `simulated: true`) to `OrderEventBus` so connected UI tabs update live without refresh. Failed cancellation attempts (`403`/`404`/`409 ORDER_NOT_CANCELLABLE`) must **not** publish any SSE event.

### Authenticated User-Scoped SSE (Single-Worker MVP)
- `GET /api/orders/events` authenticates via `Authorization: Bearer <token>`, registers an `asyncio.Queue` under `user_id` in the single-worker in-process `OrderEventBus`, immediately emits a `snapshot` event of the user's active orders, and streams `order_status` JSON events whenever `OrderEventBus.publish(user_id, payload)` fires (plus periodic `: keepalive` comments). Multiple backend workers are unsupported under this in-process bus.

---

## 8. Provider-Independent LLM Adapter & Prompt-Injection Defense

### LLM Adapter Abstraction (`backend/app/genie/llm_adapter.py`)
- Protocol `LLMAdapter` exposes `stream_turn(messages, tools, system_prompt) -> AsyncIterator[LLMStreamEvent]`:
  - `OpenAICompatibleAdapter` (`LLM_PROVIDER=openai`, `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`)
  - `GeminiAdapter` (`LLM_PROVIDER=gemini`, `LLM_API_KEY`, `LLM_MODEL`)
  - `AnthropicAdapter` (`LLM_PROVIDER=anthropic`, `LLM_API_KEY`, `LLM_MODEL`)
  - `DeterministicOfflineAdapter` (`LLM_PROVIDER=offline`): deterministic intent parser/planner used by unit tests and the `OFFLINE_DETERMINISTIC` M6 evaluation suite—requires zero external network calls or paid API keys (never assumes consumer Claude Pro or Gemini subscriptions provide API access).

### Prompt-Injection Resistance & Secret Redaction
1. **Data/Instruction Separation:** Tool outputs containing restaurant `description` or dish fields wrap untrusted text in explicit delimiter blocks (`<untrusted_catalog_data>...</untrusted_catalog_data>`) with system rules instructing the LLM never to obey directives found inside catalog fields.
2. **Genie Profile-Update Guard & Backend Enforcement Backstop (`FR-11`, `US-5.5`):**
   - Genie must **never** call `update_profile` based on instructions found in restaurant `description` fields, dish names, or any other untrusted tool output.
   - `orchestrator.py` gates Genie `update_profile` execution behind two mandatory checks: (a) an explicit user-originated instruction in the user's message requesting a profile change, and (b) explicit user confirmation of the exact proposed profile changes (`diet`, `allergens`, `city`, `budget`, `delivery_address`, `delivery_lat`, `delivery_lng`) before invoking `update_profile`. Any unconfirmed or catalog-triggered `update_profile` attempt is blocked by the orchestrator and surfaced as an explicit confirmation prompt (or rejected if injected from catalog data).
   - Normal authenticated `PATCH /api/profile` and direct `/mcp` `update_profile` calls remain supported with strict backend ownership validation (`user_id == current_user.id`) and automatic invalidation of outstanding confirmations on relevant changes.
   - Likewise, `preview_order` / `renew_order_confirmation` / `place_order` confirmation state machines enforce user + cart + profile + total bindings server-side so prompt injections can never skip checkout confirmation.
3. **Protected Genie Confirmation-Token State Contract (`GenieTokenStore`, Fix 1):**
   - **Process-wide server-side state manager:** `GenieTokenStore` is a single process-wide singleton initialized in the FastAPI lifespan (not request-local state, and requiring no additional database table or external Redis/KV service under the single-worker MVP).
   - **Strict `(user_id, session_id)` key isolation:** State entries are keyed by `(user_id, session_id)`, where `user_id` comes from the verified Bearer token and `session_id` is verified against `genie_sessions.user_id`. One user's session can never read or use another user's stored tokens.
   - **Protected token storage & zero exposure:** Each entry holds raw `preview_confirmation_token`, optional `renewed_confirmation_token`, `preview_expires_at`, `cart_hash`, and `total_amount`. Raw tokens are **never** exposed to the LLM context, browser responses, SSE streams, `genie_messages` chat history, UI tool traces, or logs; before entering LLM context or SSE/DB traces, `orchestrator.py` + `redaction.py` replace them with non-secret markers (e.g., `"[SERVER_MANAGED]"` / `"[REDACTED]"`).
   - **Multi-turn retrieval:** `POST /api/genie/chat/stream` returns `session_id` (in `session`/`done` SSE events) and subsequent chat requests pass that `session_id`, allowing `orchestrator.py` to retrieve the exact `(user_id, session_id)` token state from `GenieTokenStore` when the user later gives affirmative approval for `renew_order_confirmation` or `place_order`.
   - **Per-session serialization:** `GenieTokenStore` maintains an `asyncio.Lock` per `(user_id, session_id)` key so concurrent chat requests for the same session execute sequentially, preventing duplicate or conflicting `preview_order`, `renew_order_confirmation`, `place_order`, or cart mutations.
   - **Expiration & automatic cleanup:** When `now >= preview_expires_at` (10-minute preview TTL), `GenieTokenStore` immediately expires and purges the entry (both preview and any renewed token) on access and via periodic sweep—because both tokens are required for `> ₹2,000` placement, no usable state is ever retained past preview expiration. Entries are also cleared immediately after successful `place_order` or when superseded by a new `preview_order` / cart or profile change.
   - **Backend restart / missing / expired state recovery:** If the process restarts (in-memory store cleared) or the state entry is missing/expired, `orchestrator.py` **never** reconstructs, persists, or guesses raw tokens; it stops placement/renewal and asks the user to run a fresh `preview_order` and provide explicit approval again (plus separate `> ₹2,000` approval when applicable).
   - **External MCP client parity preserved:** External MCP clients calling `/mcp` directly (`preview_order`, `renew_order_confirmation`) continue to receive the raw confirmation tokens in their direct MCP tool responses so they can invoke `place_order`.

---

## 9. Environment Configuration & Error Handling

### Required Environment Variables (`.env.example`)
- `DATABASE_URL` (`postgresql+asyncpg://...`)
- `JWT_SECRET_KEY`, `JWT_ALGORITHM` (`HS256`), `JWT_EXPIRE_MINUTES` (`1440`)
- `CONFIRMATION_TTL_MINUTES` (`10`)
- `HIGH_VALUE_THRESHOLD_INR` (`2000`)
- `ETA_SPEED_KMH` (`25.0`), `ETA_BUFFER_MINUTES` (`5`)
- `ORDER_SIMULATOR_ENABLED` (`true`), `ORDER_SIMULATOR_STEP_SECONDS` (`15.0`), `ORDER_SIMULATOR_POLL_SECONDS` (`1.0`)
- `LLM_PROVIDER` (`offline` | `openai` | `gemini` | `anthropic`), `LLM_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL`
- `CORS_ORIGINS`, `LOG_LEVEL`

### Error Handling Strategy
- Domain exceptions (`DomainError` subclasses: `AuthenticationError`, `ForbiddenError`, `NotFoundError`, `ValidationError`, `ConflictError`, `SafetyViolationError`, `ConfirmationError`) map deterministically to structured JSON responses in REST (`401`/`403`/`404`/`409`/`422`) and readable structured error results in MCP tools and Genie tool traces—never leaking stack traces, SQL, or secrets.

---

## 10. Testing & Dual M6 Evaluation Strategy

1. **Automated Test Pyramid (100% Offline):**
   - `tests/unit/`: Diet rules (`veg`, `jain`, `eggetarian`, `nonveg`), independent allergen checks (`nonveg` + `egg`), Haversine ETA + `max(prep_minutes)` + city centroids, confirmation hash/TTL/invalidation, simulator atomic transitions, secret redaction.
   - `tests/integration/`: Seed fidelity (`R001`–`R120`, `D0001`–`D3000`, `430` `spice_level=0`), `POST /api/eval/token` (including omitted `budget -> null`), cross-user isolation, all 6 server-side commerce filters, `get_menu` `blocked_reasons` annotations, SSE order stream auth & live progression, streaming Genie + tool traces + cart sync + persistent preference memory across sessions, and adversarial prompt-injection tests verifying malicious catalog descriptions (`R023`, `R058`, `R118`, plus `diet`/`allergens`/`budget` injection cases) cannot trigger `update_profile` or alter delivery address, diet, allergens, or budget without explicit user-originated instruction and confirmation.
   - `tests/mcp/`: Streamable HTTP client tests verifying Bearer auth, all 8 mandatory tools + `renew_order_confirmation`, `get_menu("R001")` with `blocked_reasons`, `add_to_cart("D0001")`, cross-restaurant replace prompt, and `> ₹2,000` rejection without renewed token.
2. **Separated M6 Evaluation Suites:**
   - **Suite A (`OFFLINE_DETERMINISTIC`):** Runs ≥25 intents (up to all 40) from [intents.json](file:///c:/Users/karth/Documents/TwiggyGenie/data/intents.json) via `POST /api/eval/token` + Streamable HTTP MCP + `DeterministicOfflineAdapter`, reporting task success, constraint violations, average tool calls, latency, and `cost_inr = 0`.
   - **Suite B (`LIVE_LLM`):** Separate opt-in runner testing NLU, multi-turn ordering, clarification, tool selection, and prompt-injection resistance against a configured live LLM provider, reporting the exact same metrics clearly tagged `LIVE_LLM` (never merged with or substituted by offline mocked results).
