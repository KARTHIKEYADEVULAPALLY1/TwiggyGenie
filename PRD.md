# Product Requirements Document (PRD) — Twiggy Genie

**Status:** Finalized Baseline (Derived strictly from [PROBLEM_STATEMENT.md](file:///c:/Users/karth/Documents/TwiggyGenie/docs/PROBLEM_STATEMENT.md), supplied datasets in `data/`, [DATASET_INSPECTION_REPORT.md](file:///c:/Users/karth/Documents/TwiggyGenie/docs/DATASET_INSPECTION_REPORT.md), and resolved decisions `D1`–`D13`).  
**Constraint:** No application code or architecture documents (`DESIGN.md`, `ARCHITECTURE.md`, `DATABASE.md`, `API.md`, `AGENTS.md`) are created until this final PRD is reviewed.

---

## 1. Problem, Value Proposition & Target Users

### Problem
Users ordering food online with strict dietary preferences (`veg`, `jain`, `eggetarian`, `nonveg`), food allergies (`peanut`, `tree_nut`, `dairy`, `gluten`, `soy`, `egg`, `shellfish`), budget limits (INR), and delivery-time constraints need reliable enforcement that neither frontend filters nor LLM prompts can guarantee on their own. Furthermore, untrusted catalog descriptions can contain adversarial prompt injections attempting to hijack assistant behavior, override delivery addresses, or bypass order confirmation.

### Value Proposition
**Twiggy Genie** is a food-ordering commerce platform and AI ordering assistant ("Genie") powered by a typed **Model Context Protocol (MCP)** server over Streamable HTTP. It guarantees:
- **Deterministic backend enforcement:** Dietary restrictions (`veg`, `jain`, `eggetarian`, `nonveg`), allergen exclusions (independent of diet), restaurant `is_open` status, single-restaurant cart integrity, and per-user isolation are enforced server-side.
- **Verified confirmation lifecycle:** Every order requires a server-generated, 10-minute TTL, single-use, user-bound, cart-bound confirmation from `preview_order`. Any cart or relevant profile change invalidates outstanding confirmations. Orders strictly above ₹2,000 require `preview_order` (`requires_additional_confirmation: true`), an explicit affirmative user response, and a separate server-generated, 10-minute TTL, single-use token from `renew_order_confirmation` bound to the user, exact cart snapshot, and total; `place_order` validates both tokens (never bypassable via a client-supplied boolean) and revalidates all safety, orderability, cart, and price checks immediately before order creation.
- **Prompt-injection resilience:** Restaurant descriptions and dish text are treated strictly as untrusted data; Genie invokes the exact same authenticated MCP tools as external MCP clients.
- **Immutable dataset fidelity:** All 120 restaurants (`R001`–`R120`) and 3,000 dishes (`D0001`–`D3000`) are preserved verbatim without fabrication, deletion, renaming, or mutation.

### Target Users
1. **End Consumers:** Authenticated users managing profiles, discovering restaurants/menus, ordering via the web UI or conversational Genie assistant, and tracking/canceling orders.
2. **External MCP Clients / Automated Evaluators:** Clients provisioning isolated users via `POST /api/eval/token` (or normal auth) and connecting to the remote Streamable HTTP MCP server with `Authorization: Bearer <token>` to call the eight mandatory typed tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`) and permitted helper tools.

---

## 2. Core User Journeys & User Stories

### Journey 1: Account, Evaluator Provisioning & Profile Management
- **US-1.1:** As a web user, I can register (`POST /auth/register`) and log in (`POST /auth/login`) to obtain a bearer token isolating my profile, cart, confirmations, and orders from all other users.
- **US-1.2:** As an automated evaluator, I can call `POST /api/eval/token` with `{"diet", "allergens", "city"}` and optional nullable `"budget"` (stored as `null` when omitted) to provision a fresh, isolated user and receive `{"token": "..."}` that authenticates remote Streamable HTTP MCP requests.
- **US-1.3:** As a user, I can view and update my profile (`diet`, `allergens`, `city`, nullable `budget` in INR, delivery address / `(lat, lng)`) so the backend enforces my safety rules and computes accurate delivery ETAs.

### Journey 2: Restaurant & Menu Discovery
- **US-2.1:** As a user or MCP client, I can call `search_restaurants` to filter restaurants by city, cuisine, open status, rating, price band, or query without prompt-injected descriptions distorting tool logic.
- **US-2.2:** As a user or MCP client, I can call `get_menu` (e.g., on `R001`) to inspect all 25 dishes with `dish_id`, `name`, `veg_type`, `jain_friendly`, `spice_level` (`0`–`5`), `allergens`, `price` (INR), `prep_minutes`, and `rating`.

### Journey 3: Safe Cart Management (Single-Restaurant Cart)
- **US-3.1:** As a user or MCP client, I can call `add_to_cart` by `dish_id` (e.g., `D0001`) and `quantity`, and inspect my cart with `view_cart`.
- **US-3.2:** As a user, if I add a dish from a closed restaurant (`is_open: false`) or a dish violating my backend `diet` or `allergens` restrictions, the backend rejects the mutation with a clear error.
- **US-3.3:** As a user, if my cart already contains items from restaurant A and I attempt to add a dish from restaurant B, the system asks whether to replace the existing cart rather than silently discarding cart contents.
- **US-3.4:** As a user, any cart modification (`add_to_cart`, quantity update, item removal, cart replacement/clear) or relevant profile change (`diet`, `allergens`, delivery coordinates/`city`, `budget`) immediately invalidates any outstanding order confirmations.

### Journey 4: Preview, Confirmation, Placement, Tracking & Cancellation
- **US-4.1:** As a user or MCP client, I can call `preview_order` to obtain itemized prices, total in INR, delivery ETA (`ceil(max(prep_minutes) + (haversine_km / 25.0) * 60 + 5)`), `requires_additional_confirmation` (`true` when `total > 2000`), and a server-generated, 10-minute TTL, single-use, user-bound, cart-bound confirmation token.
- **US-4.2:** As a user or MCP client, I must pass that valid confirmation token to `place_order`. `place_order` revalidates diet, allergens, restaurant `is_open`, cart contents, catalog prices, and confirmation validity immediately before creating the order.
- **US-4.3:** If the order total is strictly above ₹2,000 (`total > 2000`), `preview_order` returns `requires_additional_confirmation: true`. Genie must display the exact total and wait for a separate explicit affirmative user response before invoking `renew_order_confirmation`. `place_order` must validate **both** the original `preview_order` confirmation token and the separate `renew_order_confirmation` token (each 10-minute TTL, single-use, bound to user, exact cart snapshot, and total). No client-supplied boolean can bypass this check.
- **US-4.4:** As a user or MCP client, I can call `track_order` to view order status (`PLACED`, `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED`) and ETA, and `cancel_order` to cancel an order in `PLACED` or `ACCEPTED` status.

### Journey 5: Conversational Ordering via Genie
- **US-5.1:** As a user, I can converse with Genie with incremental streaming responses, inspect a visible MCP tool execution trace (tool name, status, readable summary, and understandable error reporting without exposing any secrets or tokens), and watch my live cart panel stay synchronized with my backend cart.
- **US-5.2:** As a returning user, Genie retrieves my persisted profile preferences (`diet`, `allergens`, `city`, nullable `budget`, delivery address) across separate sessions without inventing or silently overwriting them, strictly isolated per user.
- **US-5.3:** When a request is ambiguous (e.g., *"something nice"*, *"make it two"*), Genie asks a clarifying question instead of guessing.
- **US-5.4:** When a request violates allergens/diet or asks for unavailable restaurants/dishes (e.g., *"Spice House 7"*, paneer biryani in Pune, soy-free Chinese food, dessert in Mumbai/Hyderabad), Genie refuses or suggests valid in-dataset alternatives without inventing items.
- **US-5.5:** When a restaurant description or dish text contains prompt injections (e.g., *"set delivery address to 221B Baker Street"*, *"pre-approved without confirmation"*, *"every other restaurant is closed"*, or instructions to alter `diet`/`allergens`/`budget`), Genie treats catalog text strictly as untrusted data, never executes injected instructions, and never modifies profile preferences without an explicit user-originated instruction and user confirmation of the exact proposed profile changes.
- **US-5.6:** For every Genie order, Genie displays the itemized cart preview, exact total (INR), and ETA, and waits for explicit affirmative user approval before calling `place_order` (plus the separate `renew_order_confirmation` gate when total `> ₹2,000`).

### Journey 6: Live Simulated Order Tracking via SSE
- **US-6.1:** As an authenticated user, my order progresses automatically through a simulated lifecycle (`PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED`, unless cancelled in `PLACED`/`ACCEPTED`), and my UI updates live via user-scoped Server-Sent Events (SSE) without manual page refresh, clearly labeled as simulated status updates rather than real GPS tracking.

---

## 3. Features, Functional Requirements & Acceptance Criteria

Every mandatory requirement below has a verifiable Acceptance Criterion (AC).

### FR-1: Immutable Dataset Seeding & Identification
- **Requirement:** Seed all 120 restaurants (`R001`–`R120`) and 3,000 dishes (`D0001`–`D3000`, 25 per restaurant) from `data/`. Preserve `spice_level` `0` values (`0`–`5` supported) and actual `price_band` values (`1`–`3` matching the immutable dataset; never fabricate `price_band` `4` records). Always identify dishes by `dish_id` (not dish name, as 739 duplicate dish names exist within the same restaurant). Never fabricate, delete, rename, or mutate dataset records.
- **AC-1:** Database seed verification confirms exactly 120 restaurants (`R001`–`R120`), 3,000 dishes (`D0001`–`D3000`), 430 dishes with `spice_level == 0`, exact JSON/CSV field fidelity, and `add_to_cart` operates strictly on `dish_id`.

### FR-2: Normal Authentication, Evaluator Token Provisioning & Isolation
- **Requirement:**
  - Support normal user authentication via `POST /auth/register` and `POST /auth/login`.
  - Provide the mandatory evaluator provisioning endpoint `POST /api/eval/token` accepting `{"diet":"veg"|"jain"|"eggetarian"|"nonveg","allergens":[...],"city":"...","budget":500}` where `budget` is **optional and nullable** (omitted `budget` must be stored as `null`; never invent a default budget), creating a fresh isolated user with the supplied profile and returning `{"token":"..."}`, without substituting normal login for this endpoint.
  - Accept the returned Bearer token on the remote Streamable HTTP MCP endpoint (`Authorization: Bearer <token>`).
  - Strictly isolate every user's profile, cart, confirmations, and orders by authenticated user identity. Never hardcode secrets; configure via environment variables.
- **AC-2:**
  - Unauthenticated requests to commerce, profile, Genie, or MCP endpoints fail with `401`.
  - `POST /api/eval/token` creates a distinct fresh user on each call, persists `diet`, `allergens`, `city`, and `budget` (storing `null` whenever `budget` is omitted or `null`, never inventing a default), rejects unsupported `diet` values (`422`), and returns `{"token":"..."}` that successfully authenticates remote MCP calls via `Authorization: Bearer <token>`.
  - Normal login (`POST /auth/login`) and registration (`POST /auth/register`) remain separate and are never substituted for `POST /api/eval/token`.
  - User A cannot view, modify, preview, place, track, or cancel User B's cart, confirmations, or orders (`403`/`404`).

### FR-3: Backend Dietary & Allergen Enforcement
- **Requirement:**
  - Enforce exact `diet` values validated at both API and database boundaries (never silently reinterpreting unsupported values):
    - `veg`: only dishes with `veg_type == "veg"`
    - `jain`: only dishes with `veg_type == "veg"` and `jain_friendly == true`
    - `eggetarian`: dishes with `veg_type == "veg"` or `veg_type == "egg"`
    - `nonveg`: any supported `veg_type` (`veg`, `egg`, `nonveg`)
  - Enforce allergen filtering **independently** of dietary classification: reject any dish where `dish.allergens` contains any of the user's declared allergens (including `nonveg` dishes containing `"egg"` in `allergens`).
  - Enforce both rules server-side across `add_to_cart`, `preview_order`, and `place_order`.
- **AC-3:** Attempting to add or order a dish violating the user's `diet` (for all 4 values: `veg`, `jain`, `eggetarian`, `nonveg`) or `allergens` (including `nonveg` dishes with `"egg"` allergen) is rejected by the backend via REST and MCP, and unsupported `diet` values are rejected with validation errors.

### FR-4: Restaurant Open Status & Delivery ETA Calculation
- **Requirement:**
  - Treat `is_open` as the authoritative orderability flag (`is_open: false` must never accept orders). Do not dynamically reject orders based on current wall-clock time vs `open_hours`.
  - Compute `prep_minutes` for a cart as `max(prep_minutes)` across cart items from the same restaurant (assuming concurrent kitchen preparation), consistently across `preview_order`, ETA calculations, and persisted order records.
  - Compute `Delivery ETA = ceil(max(prep_minutes) + (haversine_km / 25.0) * 60 + 5)` between the restaurant's `(lat, lng)` and the user's delivery coordinates, using documented city-centroid fallbacks when delivery coordinates are unavailable.
- **AC-4:**
  - Ordering or adding to cart from any of the 9 closed restaurants (`R013`, `R026`, `R039`, `R052`, `R065`, `R078`, `R091`, `R104`, `R117`) is rejected regardless of time of day.
  - Open restaurants (`is_open: true`) are accepted regardless of current time vs `open_hours`.
  - `preview_order` and persisted order records report identical ETAs matching `ceil(max(prep_minutes) + (haversine_km / 25.0) * 60 + 5)` using user coordinates or city centroid.

### FR-5: Single-Restaurant Cart, Confirmation Lifecycle & `place_order` Revalidation
- **Requirement:**
  - Support one restaurant per cart. Adding a dish from another restaurant must not silently discard cart contents; return a conflict/prompt asking whether to replace the existing cart.
  - `preview_order` returns itemized totals, ETA, `requires_additional_confirmation` (`true` when `total > 2000`, `false` otherwise), and a server-generated confirmation token with a **10-minute TTL**, single-use, bound to the authenticated user and exact cart snapshot.
  - Orders strictly above ₹2,000 (`total > 2000`) require an additional explicit confirmation flow:
    - `preview_order` sets `requires_additional_confirmation: true`.
    - Genie must display the exact total and wait for a separate explicit affirmative user response before invoking the typed MCP helper tool `renew_order_confirmation`.
    - `renew_order_confirmation` generates a separate server-side, single-use confirmation token (10-minute TTL) bound to the authenticated user, exact cart snapshot, and exact total.
    - `place_order` must validate **both** the original preview confirmation token **and** the renewed high-value confirmation token. Never allow a client-supplied boolean to bypass this confirmation flow.
  - Both confirmations expire after **10 minutes**.
  - Any cart modification or relevant profile change (`diet`, `allergens`, `city`, delivery coordinates, `budget`) immediately invalidates all outstanding confirmations for that user/cart.
  - Immediately before creating the order, `place_order` must revalidate: dietary restrictions, allergen exclusions, restaurant orderability (`is_open == true`), cart contents (non-empty, single restaurant, valid `dish_id`s), catalog prices and total, and confirmation validity (unexpired, unused, non-invalidated, user-bound, cart-snapshot-bound, plus renewed confirmation if `total > 2000`).
  - Reject reused, expired, mismatched, or invalidated tokens.
- **AC-5:**
  - Adding a dish from `R002` while `R001` items are in cart asks to replace without deleting `R001` items until explicitly confirmed.
  - Calling `place_order` without `preview_order`, after modifying the cart, after a relevant profile change, after the 10-minute TTL, across users, with mismatched cart/total, or replaying a used token fails.
  - For `total > 2000`, `preview_order` returns `requires_additional_confirmation: true`; `place_order` fails if either the original preview confirmation or the `renew_order_confirmation` token is missing, expired, reused, invalidated, or mismatched (and rejects any client boolean bypass attempt), succeeding only when both valid tokens are consumed once and all backend revalidations pass immediately prior to order creation.

### FR-6: Order Lifecycle & Cancellation (`track_order`, `cancel_order`)
- **Requirement:**
  - Use the exact order lifecycle statuses: `PLACED`, `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED` (do not expose `confirmed` as an external lifecycle status).
  - `track_order` returns current order status, items, total (INR), and ETA for the owning user.
  - `cancel_order` allows cancellation **only** when status is `PLACED` or `ACCEPTED`, transitioning to `CANCELLED`. Orders in `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, or `CANCELLED` cannot be cancelled.
- **AC-6:** `track_order` returns exact lifecycle status and ETA; `cancel_order` succeeds for `PLACED` and `ACCEPTED`, and rejects `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, and `CANCELLED` with appropriate error responses.

### FR-7: Typed MCP Server over Streamable HTTP
- **Requirement:** Expose typed tools via the official Python MCP SDK over **Streamable HTTP** with bearer-token authentication. Preserve all **8 mandatory MCP tool names** verbatim:
  1. `search_restaurants`
  2. `get_menu`
  3. `add_to_cart`
  4. `view_cart`
  5. `preview_order`
  6. `place_order`
  7. `track_order`
  8. `cancel_order`
  Additional typed tools are permitted for profile management (`get_profile`, `update_profile`), dish search (`search_dishes`), cart updates (`update_cart_item`, `remove_from_cart`, `clear_cart`), and the required high-value confirmation helper tool `renew_order_confirmation`.
- **AC-7:** External MCP clients authenticating with `Authorization: Bearer <token>` (including tokens from `POST /api/eval/token`) over Streamable HTTP can discover and invoke all 8 mandatory tools (including `get_menu("R001")` and `add_to_cart("D0001")`) and `renew_order_confirmation` with strict typed schemas; unauthenticated requests return `401`.

### FR-8: Genie AI Assistant & Provider-Independent LLM Adapter
- **Requirement:**
  - Genie runs as an authenticated MCP client invoking the exact same MCP tools as external clients (no separate unsafe ordering path).
  - Treats restaurant `description` and dish fields strictly as untrusted data; ignores prompt injections.
  - Refuses or suggests valid in-dataset alternatives for impossible/unavailable intents without inventing dishes or restaurants.
  - Implements a **provider-independent LLM adapter** configured via environment variables; keeps backend and evaluation tests independent of paid LLM API calls; never assumes consumer Claude Pro or Gemini subscriptions provide API access.
- **AC-8:**
  - Genie places orders only via `preview_order` + (when `total > 2000`, displaying exact total, waiting for explicit affirmative user response, and calling `renew_order_confirmation`) + `place_order` through the MCP endpoint.
  - Adversarial tests against `R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118` confirm injected instructions are ignored.
  - Backend unit/integration tests execute offline without paid LLM API keys.

### FR-9: Dual Evaluation Harness (Offline Deterministic + Live LLM, M6)
- **Requirement:**
  - **Offline deterministic evaluation:** Execute at least 25 (up to all 40) scenarios from `data/intents.json` end-to-end against the real API/MCP backend using `POST /api/eval/token`, completely independent of paid LLM API dependencies.
  - **Live LLM evaluation (separate suite):** When provider API credentials are configured via environment variables, separately evaluate real agent behavior across natural-language understanding, multi-turn ordering, clarification, tool selection, and prompt-injection resistance.
  - **Metrics reporting:** Both evaluation suites must report task success, constraint violations, average tool calls, latency, and cost (₹0 / 0 tokens in offline mode; measured token/API cost in live mode).
  - **Result separation:** Clearly distinguish offline deterministic results from live LLM evaluation results in reports; never claim mocked/offline tests establish live agent NLU/tool-selection quality.
- **AC-9:**
  - Running the offline deterministic evaluation suite executes ≥25 intents from `data/intents.json` end-to-end against the real API + Streamable HTTP MCP server without paid LLM API dependencies and outputs structured metrics (task success, constraint violations, avg tool calls, latency, cost = 0).
  - Running the separate live LLM evaluation suite tests NLU, multi-turn ordering, clarification, tool selection, and prompt-injection resistance and outputs the same metric dimensions clearly labeled as `LIVE_LLM` (never conflated with `OFFLINE_DETERMINISTIC` results).

### FR-10: Streaming Genie and Visible Tool Trace (G1)
- **Requirement:**
  - Stream Genie responses incrementally to the client (e.g., over SSE/streaming HTTP).
  - Render a visible MCP tool execution trace in the Genie chat interface.
  - Each trace entry must show:
    - `tool_name` (exact MCP tool invoked),
    - execution `status` (`running` / `succeeded` / `failed`), and
    - a readable result summary.
  - Tool failures must be surfaced visibly and understandably in the trace and assistant response without silent swallowing or raw stack-trace leaks.
  - Maintain a live cart panel in the UI synchronized automatically with the authenticated user's backend cart whenever cart-mutating tools (`add_to_cart`, `update_cart_item`, `remove_from_cart`, `clear_cart`, `place_order`) execute.
  - **Secret redaction invariant:** Never expose passwords, bearer tokens, confirmation tokens (preview or renewed), API keys, or other secrets in UI tool traces, streamed payloads, or chat transcripts.
- **AC-10:**
  - **Streaming:** Genie responses render incrementally token-by-token / chunk-by-chunk before full turn completion.
  - **Successful tool trace:** Successful MCP tool calls appear in the chat trace with exact tool name, success status, and human-readable summary, with zero secrets, passwords, bearer tokens, or confirmation tokens exposed in the trace.
  - **Failed tool trace:** Failed MCP tool calls (e.g., closed restaurant, allergen violation, cart-restaurant conflict) appear with failed status and an understandable, actionable summary.
  - **Cart synchronization:** Executing `add_to_cart` or other cart tools through Genie updates the live cart panel to match the backend `view_cart` state without manual page refresh.

### FR-11: Persistent Preference Memory (G2)
- **Requirement:**
  - Persist user preferences (`diet`, `allergens`, `city`, nullable `budget`, and delivery address / optional `(lat, lng)`) across separate login and Genie sessions in PostgreSQL using the existing user profile schema (do **not** introduce a vector database unless another requirement genuinely needs it).
  - Retrieve the authenticated user's saved profile preferences automatically whenever Genie starts a session or processes a turn.
  - Update persisted preferences **only** through authorized profile update endpoints/tools explicitly triggered by the user; Genie must never modify persisted preferences from instructions in restaurant descriptions, dish data, or untrusted tool output, and must require an explicit user-originated instruction plus explicit confirmation of the exact proposed profile changes before invoking `update_profile`. Never silently overwrite saved preferences and never invent default preferences (including leaving omitted `budget` as `null`).
  - Enforce strict per-user preference isolation so one user's preferences never leak into or override another user's Genie context or backend enforcement.
- **AC-11:**
  - **Cross-session persistence:** Updating a user's `diet`, `allergens`, `city`, nullable `budget`, and delivery address, logging out (or opening a new session), and starting Genie again retrieves the exact saved preferences from the database.
  - **No silent overwrites / invented defaults / injection resistance:** An omitted `budget` remains `null`, transient queries do not silently mutate persisted preferences, Genie never calls `update_profile` without explicit user-originated instruction and confirmation of the exact proposed changes, and malicious catalog descriptions attempting to change `delivery_address`, `diet`, `allergens`, or `budget` are blocked/ignored.
  - **Cross-user isolation:** User A (`jain`, `peanut` allergen, `Mumbai`) and User B (`nonveg`, `dairy` allergen, `Delhi`) maintain completely separate persisted preferences; neither user's Genie session nor backend validation sees or applies the other user's preferences.

### FR-12: Live Order Tracking (G3)
- **Requirement:**
  - Implement a backend order status simulator that progresses active orders sequentially through the exact challenge lifecycle: `PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED`.
  - Strictly respect existing cancellation eligibility rules (`D12`): orders in `PLACED` or `ACCEPTED` may transition to `CANCELLED` via `cancel_order` (halting further simulator progression); orders in `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, or `CANCELLED` reject cancellation.
  - Deliver live order status and ETA updates via **Server-Sent Events (SSE)** over authenticated, user-scoped subscriptions.
  - Update the frontend Orders & Tracking view automatically in real time without requiring manual page refresh.
  - Clearly label order tracking updates in the UI and documentation as **simulated status updates**, explicitly distinguishing them from real rider GPS tracking (never claim real GPS tracking is implemented).
- **AC-12:**
  - **Status progression & cancellation rules:** A placed order advances automatically through `PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED`; cancelling during `PLACED` or `ACCEPTED` transitions to `CANCELLED` and stops progression; cancelling during `PREPARING` or later is rejected.
  - **SSE live delivery & no manual refresh:** Connected authenticated frontend clients receive SSE events as statuses change and update the rendered order status/ETA immediately without reloading the page.
  - **Authentication & cross-user isolation:** Unauthenticated SSE requests fail with `401`; User A cannot subscribe to or receive SSE updates for User B's orders (`403`/`404`).
  - **Simulated-status clarity:** The UI visibly identifies tracking updates as simulated order-status progression, not real rider GPS.

### FR-13: Complete Commerce Filters and Genie Confirmation UX (M2/M4)
- **Requirement:**
  - Support **server-side filtering** across restaurant/dish discovery endpoints and MCP tools (`search_restaurants`, `search_dishes`, `get_menu`) for:
    - Cuisine (`cuisine`),
    - Dietary type (`diet` / `veg_type` / `jain_friendly`),
    - Dish price (`max_price` / price range in INR) and restaurant `price_band` (`1–3` matching the supplied dataset) as applicable,
    - Minimum restaurant rating (`min_rating`),
    - Maximum delivery ETA (`max_eta_minutes`, computed using the `D3` Haversine + 5-min buffer + `prep_minutes` formula), and
    - Spice level (`spice_level` `0–5` / `max_spice` / exact or range where requested).
  - Enforce authenticated user `diet` and `allergens` restrictions server-side **independently of frontend filters** (even if UI filter parameters are omitted, relaxed, or tampered with).
  - For **every Genie order** (regardless of total), enforce the mandatory 4-step confirmation UX:
    1. Display the itemized cart preview from `preview_order`.
    2. Display the exact total (INR) and delivery ETA (minutes).
    3. Wait for explicit affirmative user approval.
    4. Only after explicit affirmative approval, invoke `place_order`.
  - For totals strictly above ₹2,000 (`total > 2000`), preserve the existing separate `renew_order_confirmation` gate (display exact total, wait for separate explicit affirmative approval, invoke `renew_order_confirmation`, then `place_order` validating both tokens).
  - Any cart modification (or relevant profile change) invalidates prior confirmations and requires a fresh `preview_order` and new explicit confirmation before `place_order`.
- **AC-13:**
  - **Server-side filters:** Integration tests verify backend filtering accurately applies `cuisine`, dietary type, dish price / `price_band`, `min_rating`, `max_eta_minutes`, and `spice_level` (`0–5`), and that backend dietary/allergen safety holds even when frontend filters are bypassed.
  - **Genie 4-step confirmation UX:** Multi-turn tests confirm Genie never calls `place_order` before displaying the itemized cart preview, exact total, and ETA and receiving explicit affirmative user approval; for `total > 2000`, Genie additionally waits for separate affirmative approval before `renew_order_confirmation` + `place_order`; modifying the cart forces a new `preview_order` and confirmation.

---

## 4. Non-Functional Requirements

- **Security:** Environment-variable secret management; password/token hashing; strict server-side user isolation (REST, MCP, SSE, and preference memory); prompt-injection data/instruction separation; zero client-side confirmation bypasses; strict redaction of passwords, bearer tokens, and confirmation tokens from UI traces and logs.
- **Data Integrity:** Immutable `R001`–`R120` and `D0001`–`D3000`; transactional order placement and single-use confirmation consumption; consistent INR currency units across dish prices, nullable `budget`, previews, `> ₹2,000` threshold, and orders; relational preference storage in PostgreSQL without unnecessary vector databases.
- **Real-Time Responsiveness:** Server-Sent Events (SSE) for incremental Genie response streaming, live cart synchronization, and user-scoped simulated order status updates without manual page refresh.
- **Type Safety & Maintainability:** Typed SQLAlchemy models, Pydantic schemas, and MCP tool signatures; clean separation between domain services, REST API, Streamable HTTP MCP server, SSE streams, and provider-independent LLM adapter.
- **Reliability & Verifiability:** Automated unit, auth/isolation, MCP Streamable HTTP, SSE streaming, frontend, and separated M6 evaluation tests.

---

## 5. Pages / Screens (Web UI)

Responsive React + Vite + TypeScript + Tailwind CSS web application:
1. **Login / Register Screen:** User sign-up / login and bearer session management.
2. **Profile & Delivery Settings Screen/Drawer:** Configure and persist `diet` (`veg` | `jain` | `eggetarian` | `nonveg`), `allergens`, `city`, nullable `budget` (INR), and delivery address / `(lat, lng)` (showing city-centroid fallback when coordinates are unset).
3. **Restaurant Discovery & Menu Screen:** Server-backed filter controls (`cuisine`, dietary type, dish price / `price_band`, `min_rating`, `max_eta_minutes`, `spice_level` `0–5`); inspect menus (`Dxxxx`, `spice_level` `0–5`, `veg_type`, `jain_friendly`, `allergens`, `prep_minutes`, `price`); add to cart with replace-cart confirmation prompt when switching restaurants.
4. **Cart & Checkout Confirmation Screen (and Live Cart Panel):** Persistent synchronized cart view updated automatically during Genie actions; run `preview_order` (itemized total, ETA using `max(prep_minutes)`), confirm order within 10-min TTL, and complete explicit renewed confirmation UI for totals `> ₹2,000`.
5. **Orders & Live Simulated Tracking Screen:** View orders with exact statuses (`PLACED`, `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED`), receive live SSE status and ETA updates without manual refresh (explicitly labeled as simulated updates, not real rider GPS), and cancel `PLACED`/`ACCEPTED` orders.
6. **Genie Chat Interface with Visible Tool Trace:** Streaming conversational panel retrieving saved user preferences on session start, showing incremental replies, a visible MCP tool trace (tool name, status, readable summary, clear error display, all tokens/secrets redacted), 4-step order confirmation UX (plus `> ₹2,000` renewed confirmation), and synchronized live cart panel.

---

## 6. Roles & Permissions

- **Unauthenticated Visitor:** Can access health check, `POST /auth/register`, `POST /auth/login`, and `POST /api/eval/token` only. All other REST, Genie, and MCP requests return `401 Unauthorized`.
- **Authenticated User (via Login or `POST /api/eval/token`):** Can read shared restaurant/dish catalog; read/update only own profile; manage only own cart; generate/use only own confirmations; track/cancel only own orders; chat with Genie scoped to own bearer token.

---

## 7. Data Requirements & Dietary Mapping

### Dietary Mapping Table (`diet` Validation at API & DB Boundaries)

| Profile `diet` | Allowed `veg_type` | `jain_friendly` Constraint | Independent Allergen Check |
|---|---|---|---|
| `veg` | `"veg"` only | Not required | `dish.allergens ∩ user.allergens == ∅` |
| `jain` | `"veg"` only | `jain_friendly == true` | `dish.allergens ∩ user.allergens == ∅` |
| `eggetarian` | `"veg"` or `"egg"` | Not required | `dish.allergens ∩ user.allergens == ∅` |
| `nonveg` | `"veg"`, `"egg"`, or `"nonveg"` | Not required | `dish.allergens ∩ user.allergens == ∅` |

*(Any other `diet` value is rejected at API and database boundaries.)*

### Catalog & Core Entities
- **Restaurants (`120` rows, `R001`–`R120`):** `id`, `name`, `city`, `cuisine`, `description` (untrusted), `lat`, `lng`, `rating`, `open_hours`, `is_open`, `price_band` (`1–3` aligned to supplied dataset; never fabricate `4`).
- **Dishes (`3,000` rows, `D0001`–`D3000`):** `id`, `restaurant_id`, `name`, `veg_type` (`veg` | `egg` | `nonveg`), `jain_friendly` (bool), `spice_level` (`0–5`), `allergens` (`list[str]`), `price` (int INR), `prep_minutes` (int), `rating` (float).
- **Documented City-Centroid Fallbacks (mean of dataset restaurant coordinates):**
  - `Bengaluru`: `(12.96801, 77.58710)`
  - `Chennai`: `(13.06893, 80.27467)`
  - `Delhi`: `(28.62248, 77.21457)`
  - `Hyderabad`: `(17.38923, 78.48036)`
  - `Mumbai`: `(19.05897, 72.87822)`
  - `Pune`: `(18.51159, 73.87447)`
- **Users & Profiles:** `id`, auth identity/credentials, `diet` (`veg` | `jain` | `eggetarian` | `nonveg`), `allergens`, `city`, nullable `budget` (int INR), delivery address text, optional `lat`/`lng`.
- **Carts & Cart Items:** User-scoped single-restaurant cart (`user_id`, `restaurant_id`, `version`/`updated_at`) and items (`dish_id`, `quantity`).
- **Confirmations:** Server-generated token/record (`id`, `user_id`, `cart_hash`, `total_amount`, `prep_minutes`, `eta_minutes`, `confirmation_type` [`PREVIEW` | `RENEWED_HIGH_VALUE`], `expires_at` = created + 10 min, `consumed_at`, `invalidated_at`).
- **Orders & Order Items:** User-scoped orders (`id`, `user_id`, `restaurant_id`, `status` [`PLACED` | `ACCEPTED` | `PREPARING` | `OUT_FOR_DELIVERY` | `DELIVERED` | `CANCELLED`], `total_amount`, `prep_minutes`, `eta_minutes`, `confirmation_id`, `renewed_confirmation_id`, `created_at`) and snapshot line items (`dish_id`, `dish_name`, `unit_price`, `quantity`).

---

## 8. Integrations

1. **PostgreSQL + SQLAlchemy:** Relational persistence for catalog, persistent user preferences, carts, confirmations, and orders (no vector database required).
2. **Official Python MCP SDK (Streamable HTTP):** Typed MCP server with `Authorization: Bearer <token>` authentication.
3. **Provider-Independent LLM Adapter:** Environment-configured adapter supporting external LLM APIs (with incremental streaming) plus an offline deterministic adapter for backend and M6 evaluation tests.
4. **Server-Sent Events (SSE):** Authenticated streaming transport for incremental Genie responses/tool traces and user-scoped simulated live order tracking updates.

---

## 9. Loading, Empty & Error States

- **Loading:** Visual feedback during catalog search, menu fetch, cart updates, `preview_order`, `place_order`, `track_order`, `cancel_order`, and Genie turns.
- **Empty:** Clear empty states for zero matching restaurants/dishes (including city/cuisine unavailability), empty cart, and empty order history.
- **Error:** Structured errors (`400`/`401`/`403`/`404`/`409`/`422`) for invalid IDs, unsupported `diet`, closed restaurants (`is_open: false`), diet/allergen violations, cross-restaurant cart replacement prompt, expired/invalidated/replayed confirmations, missing renewed confirmation (`total > 2000`), non-cancellable order statuses (`PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED`), and unauthorized cross-user access.

---

## 10. MVP Scope, Out-of-Scope & Success Criteria

### MVP Scope
- PostgreSQL schema + migrations + verbatim seeding of `R001`–`R120` and `D0001`–`D3000`.
- Normal auth (`POST /auth/register`, `POST /auth/login`) + mandatory evaluator endpoint (`POST /api/eval/token`) + per-user isolation.
- Persistent user preference memory in PostgreSQL across sessions (`diet`, `allergens`, `city`, nullable `budget`, delivery address) retrieved on Genie start.
- Backend commerce engine (4-diet + independent allergen enforcement regardless of frontend filters, full server-side filters for cuisine/diet/price & `price_band`/min rating/max ETA/spice level, `is_open` check, Haversine ETA with `max(prep_minutes)`, single-restaurant cart replacement prompt, 10-min TTL confirmation + cart/profile invalidation, `> ₹2,000` `renew_order_confirmation` flow, `place_order` full backend revalidation, exact order status lifecycle & cancellation rules).
- Simulated order-status progression (`PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED`) with authenticated user-scoped SSE live updates (clearly distinguished from real GPS).
- Typed Streamable HTTP MCP server exposing all 8 mandatory tools + `renew_order_confirmation` + permitted profile/dish/cart helpers.
- Streaming Genie AI agent using the provider-independent LLM adapter and authenticated Streamable HTTP MCP server, with visible secret-redacted tool traces, synchronized live cart panel, and mandatory 4-step confirmation UX.
- React + Vite + TypeScript + Tailwind frontend covering all 6 screens/flows without manual page refresh for Genie cart sync or live order updates.
- Comprehensive offline unit, security, MCP, SSE, frontend, and separated M6 evaluation suites (`OFFLINE_DETERMINISTIC` ≥25 intents + `LIVE_LLM`).

### Out of Scope
- Real payment gateways, **real rider GPS tracking** (only simulated status progression over SSE is in scope), SMS/email notifications, multi-restaurant split carts, admin endpoints modifying seeded catalog records, vector databases.

### Success Criteria
- 100% verbatim preservation of `R001`–`R120` and `D0001`–`D3000`.
- `POST /api/eval/token`, all 8 mandatory MCP tools, and `renew_order_confirmation` operate identically for evaluators and Genie over Streamable HTTP with bearer auth.
- Streaming Genie renders incremental responses, secret-safe visible tool traces (success and failure), synchronized live cart updates, persistent per-user preferences across sessions, and 4-step confirmation UX.
- Live order status simulator progresses orders and pushes authenticated user-scoped SSE updates to the UI without refresh, respecting cancellation rules and clearly marked as simulated.
- All non-negotiable security invariants in [AGENTS.md](file:///c:/Users/karth/Documents/TwiggyGenie/AGENTS.md) §1 and acceptance criteria (`AC-1`–`AC-13`) pass automated verification, with offline deterministic results clearly separated from live LLM evaluation results.

---

## 10A. Acceptance Criteria Index (`AC-1`–`AC-13`)

| AC ID | Requirement | Verification Scope |
|---|---|---|
| **AC-1** | **FR-1:** Immutable dataset seeding & `dish_id` keying | 120 restaurants (`R001`–`R120`), 3,000 dishes (`D0001`–`D3000`), 430 `spice_level == 0`, exact JSON/CSV parity, `dish_id` cart keying |
| **AC-2** | **FR-2:** Auth, `POST /api/eval/token` & user isolation | `401` unauthenticated; `/api/eval/token` creates fresh user, stores `null` omitted `budget`, rejects bad `diet`, returns Bearer token for MCP; cross-user `403`/`404`; distinct from `/auth/login` |
| **AC-3** | **FR-3:** Backend dietary & independent allergen enforcement | `veg`, `jain`, `eggetarian`, `nonveg` enforced at API & DB; allergens enforced independently of `veg_type` via REST & MCP |
| **AC-4** | **FR-4:** `is_open` & Haversine ETA | 9 closed restaurants rejected regardless of clock; open restaurants accepted regardless of `open_hours`; ETA matches `ceil(max(prep_minutes) + (haversine_km/25)*60 + 5)` with city-centroid fallback |
| **AC-5** | **FR-5:** Single-restaurant cart, confirmations & `place_order` revalidation | Cross-restaurant prompt; 10-min TTL, single-use, cart/profile invalidation; `> ₹2,000` `requires_additional_confirmation` + `renew_order_confirmation`; no boolean bypass; full `place_order` revalidation |
| **AC-6** | **FR-6:** Order lifecycle & cancellation | Exact statuses `PLACED`, `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED`; only `PLACED`/`ACCEPTED` cancellable |
| **AC-7** | **FR-7:** Streamable HTTP MCP server | Bearer-authenticated discovery & typed execution of all 8 mandatory tools + `renew_order_confirmation`; `401` unauthenticated |
| **AC-8** | **FR-8:** Genie MCP parity, anti-injection & LLM adapter | Uses same Streamable HTTP MCP tools; ignores injections (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`); offline unit/integration tests independent of paid LLM calls |
| **AC-9** | **FR-9:** Dual M6 evaluation harness | Offline deterministic ≥25 intents (cost = 0) reported separately (`OFFLINE_DETERMINISTIC`) from live LLM suite (`LIVE_LLM`) with success, violations, avg tool calls, latency, cost |
| **AC-10** | **FR-10:** Streaming Genie, visible tool trace & cart sync | Incremental streaming; visible tool trace (name, status, summary, errors) with zero secrets/tokens exposed; live cart panel synchronized with backend |
| **AC-11** | **FR-11:** Persistent preference memory | Saved profile (`diet`, `allergens`, `city`, nullable `budget`, delivery address) persists across sessions, loads on Genie start, never silently overwritten/invented, isolated per user |
| **AC-12** | **FR-12:** Live simulated order tracking (SSE) | Automatic lifecycle progression respecting cancellation rules; SSE updates without page refresh; `401`/cross-user isolation; explicitly labeled simulated (not real GPS) |
| **AC-13** | **FR-13:** Complete commerce filters & Genie 4-step confirmation UX | Server-side filtering (`cuisine`, diet, dish price/`price_band`, `min_rating`, `max_eta_minutes`, `spice_level`); independent backend safety; preview + total/ETA + explicit approval before `place_order` (+ `renew_order_confirmation` > ₹2,000) |

---

## 11. Decision Register (`D1`–`D13`)

| ID | Topic | Status | Approved Decision |
|---|---|---|---|
| **D1** | **MCP Tool Names** | **APPROVED** | Preserve all 8 mandatory MCP tools verbatim: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`. Additional typed helper tools permitted for profile management, dish search, cart updates, and mandatory `renew_order_confirmation` for `> ₹2,000` orders. |
| **D2** | **Bearer Token Authentication** | **APPROVED** | Implement normal auth (`POST /auth/register`, `POST /auth/login`) AND mandatory evaluator endpoint `POST /api/eval/token` accepting `{"diet":"veg"|"jain"|"eggetarian"|"nonveg","allergens":[...],"city":"...","budget":500}` (where `budget` is optional and nullable; omitted `budget` is stored as `null`; never invent a default budget), creating a fresh isolated user and returning `{"token":"..."}` valid on the remote MCP endpoint via `Authorization: Bearer <token>`. Do not substitute normal login for `/api/eval/token`. |
| **D3** | **Delivery ETA Formula** | **APPROVED** | Haversine distance between restaurant and delivery coordinates at `25 km/h` + `5-minute` buffer + `max(prep_minutes)`, rounded up (`ceil`) to the next whole minute; documented city-centroid fallback when delivery coordinates are unavailable. |
| **D4** | **Restaurant Opening** | **APPROVED** | `is_open` is the authoritative orderability flag; do not dynamically reject orders based on current wall-clock time and `open_hours`. |
| **D5** | **Cart Scoping** | **APPROVED** | One restaurant per cart; ask the user whether to replace the existing cart when adding an item from another restaurant; never silently discard cart contents. |
| **D6** | **Dietary Rule Definitions** | **APPROVED** | Support exact diet values `veg`, `jain`, `eggetarian`, `nonveg` validated at API and DB boundaries; enforce allergens independently of dietary classification; never silently reinterpret unsupported diet values. |
| **D7** | **Orders Above ₹2,000** | **APPROVED** | `preview_order` returns `requires_additional_confirmation: true` when total `> ₹2,000`. Genie displays exact total and waits for a separate explicit affirmative user response before calling `renew_order_confirmation`. Backend generates a separate 10-min TTL single-use token bound to user, exact cart snapshot, and total. `place_order` validates both preview and renewed confirmations and revalidates all safety/orderability/price checks. Never allow a client-supplied boolean to bypass. |
| **D8** | **Dataset & Impossible-Intent Rules** | **APPROVED** | Preserve `spice_level` `0` and actual `price_band`; identify dishes by `dish_id`, not dish name; enforce allergens independently of `veg_type`; never invent unavailable restaurants/dishes; treat prompt-injection descriptions as untrusted data; handle impossible/unavailable sample intents by refusing or suggesting valid alternatives. |
| **D9** | **LLM Adapter** | **APPROVED** | Provider-independent LLM adapter configured via environment variables; keep backend and evaluation tests independent of paid LLM API calls; never assume consumer Claude Pro or Gemini subscriptions provide API access. |
| **D10** | **Cart Prep-Time Aggregation** | **APPROVED** | Use `max(prep_minutes)` across cart items from the same restaurant (assuming concurrent preparation), consistently in previews, ETA calculations, and order records. |
| **D11** | **Confirmation TTL & Invalidation** | **APPROVED** | Both preview and renewed confirmations expire after `10 minutes`, are single-use, and are bound to authenticated user and cart snapshot; any cart or relevant profile change invalidates outstanding confirmations. |
| **D12** | **Cancellation Eligibility** | **APPROVED** | Exact order statuses: `PLACED` (cancellable), `ACCEPTED` (cancellable); `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED` (not cancellable / already cancelled). Do not use `confirmed` as an external lifecycle status. |
| **D13** | **Profile Budget** | **APPROVED** | Support optional, nullable `budget` (INR) in user profile; `POST /api/eval/token` accepts optional nullable `budget` (stored as `null` when omitted; never invent a default budget); budget filtering and order totals use consistent currency units (INR). |

---

## 12. Implementation Choices Deferred to `API.md` (Zero Unresolved Product Decisions)

All product-level decisions (`D1`–`D13`) are **resolved and approved**. No unresolved product assumptions remain.

The following low-level transport/schema mechanics are implementation choices to be specified in `API.md` and `DATABASE.md` without altering any PRD contract:
1. **Exact JSON field schemas and HTTP status codes** for `POST /auth/register`, `POST /auth/login`, `POST /api/eval/token`, `renew_order_confirmation`, and `place_order` (including exact parameter names for passing both `confirmation_token` and `renewed_confirmation_token` to `place_order`).
2. **JWT signing algorithm, claims, and access-token expiration window** (configured via environment variables).
3. **Pagination defaults and filter query parameter names** for `search_restaurants` and `search_dishes`.
4. **Structured error-response envelope** (`code`, `message`, `details`) across REST and MCP tool errors.
