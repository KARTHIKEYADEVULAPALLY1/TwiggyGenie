# API & MCP Contract Specification — Twiggy Genie

**Sources of Truth:** [PRD.md](file:///c:/Users/karth/Documents/TwiggyGenie/PRD.md), [ARCHITECTURE.md](file:///c:/Users/karth/Documents/TwiggyGenie/ARCHITECTURE.md), [DATABASE.md](file:///c:/Users/karth/Documents/TwiggyGenie/DATABASE.md).  
**Status:** Implemented API & MCP Contract (Phases 1–12 + post-launch polish; single-worker `--workers 1` MVP).

---

## 1. Conventions, Authentication & Error Envelope

### Base URL & Authentication
- **REST & SSE Base:** `/api/...` (plus `/health` and `/auth/...`).
- **Remote MCP Endpoint:** `/mcp` (Streamable HTTP via official Python MCP SDK).
- **Auth Header:** `Authorization: Bearer <token>` required on all protected REST, SSE, and `/mcp` endpoints. Missing, expired, or invalid tokens return `401 Unauthorized`.

### Standard Error Envelope (REST)
```json
{
  "error": {
    "code": "ALLERGEN_VIOLATION",
    "message": "Dish D0003 contains declared allergen(s): gluten.",
    "details": {
      "dish_id": "D0003",
      "blocked_allergens": ["gluten"]
    }
  }
}
```

### Standard HTTP Status Codes
- `200 OK` / `201 Created`: Success.
- `400 Bad Request`: Malformed request.
- `401 Unauthorized`: Missing/invalid/expired bearer token or login credentials.
- `403 Forbidden` / `404 Not Found`: Cross-user access blocked or unknown resource ID.
- `409 Conflict`: Cross-restaurant cart conflict (`CART_RESTAURANT_CONFLICT`), invalid order cancellation state (`ORDER_NOT_CANCELLABLE`), or confirmation invalidated/consumed (`CONFIRMATION_INVALIDATED`, `CONFIRMATION_ALREADY_USED`).
- `422 Unprocessable Entity`: Dietary/allergen violation (`DIETARY_VIOLATION`, `ALLERGEN_VIOLATION`), closed restaurant (`RESTAURANT_CLOSED`), unsupported `diet`, expired/mismatched confirmation (`CONFIRMATION_EXPIRED`, `RENEWED_CONFIRMATION_REQUIRED`), or Pydantic validation failure.

---

## 2. REST & SSE Endpoints

### 2.1 Health & Authentication

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/health` | Public | Liveness & DB readiness check (`{"status":"ok"}`). |
| `POST` | `/auth/register` | Public | Register normal user (`email`, `password`, `diet`, `allergens`, `city`, optional `budget`, `delivery_address`, `delivery_lat`, `delivery_lng`). Returns `{"token","user"}`. |
| `POST` | `/auth/login` | Public | Authenticate normal user (`email`, `password`). Returns `{"token","user"}`. |
| `POST` | `/api/eval/token` | Public | **Mandatory evaluator provisioning endpoint.** Never substituted by `/auth/login`. |

#### `POST /api/eval/token` Exact Contract
- **Request:**
  ```json
  {
    "diet": "veg" | "jain" | "eggetarian" | "nonveg",
    "allergens": ["peanut"],
    "city": "Bengaluru",
    "budget": 500
  }
  ```
  - `budget` is **optional and nullable** (`budget?: int | null = None`). Omitted `budget` or `budget: null` is stored as SQL `NULL` (`null` in JSON). Never invents a default budget.
  - Any provided `budget <= 0` (`0` or negative) is rejected with `422 Unprocessable Entity`.
  - `diet` is validated strictly against `{"veg", "jain", "eggetarian", "nonveg"}`; unsupported values fail with `422`.
- **Response (`201 Created` / `200 OK`):**
  ```json
  {
    "token": "<jwt_bearer_token>"
  }
  ```
  Creates a fresh isolated user (`is_eval_user = true`) whose token authenticates `/mcp` and all `/api/*` endpoints.

### 2.2 Profile (`FR-11` Persistent Preference Memory)
| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/profile` | Bearer | Retrieve authenticated user's saved `diet`, `allergens`, `city`, `budget` (nullable), `delivery_address`, `delivery_lat`, `delivery_lng`, and resolved ETA coordinates (indicating if city-centroid fallback is active). |
| `PATCH` | `/api/profile` | Bearer | Explicitly update saved preferences. Validates `diet` strictly and rejects `budget <= 0` with `422` (`null` accepted). If any of `diet`, `allergens`, `city`, `delivery_address`, `delivery_lat`, `delivery_lng`, or `budget` changes, atomically invalidates outstanding `order_confirmations` (`PROFILE_MODIFIED`). |

### 2.3 Catalog & Server-Side Filters (`FR-13`)
| Method | Path | Auth | Query Parameters |
|---|---|---|---|
| `GET` | `/api/restaurants` | Bearer | `city`, `cuisine`, `is_open`, `min_rating`, `price_band` (`1–3`), `diet`, `exclude_allergens`, `max_price`, `max_spice`, `max_eta_minutes`, `q`, `limit` (default `20`, max `120`), `offset` (`0`). |
| `GET` | `/api/restaurants/{restaurant_id}/menu` | Bearer | `safe_only` (`bool`, default `false` — returns all 25 dishes with `is_safe_for_user` & `blocked_reasons`, or filters to user-safe dishes), `max_price`, `max_spice`. |
| `GET` | `/api/dishes` | Bearer | `restaurant_id`, `city`, `cuisine`, `diet`, `veg_type`, `jain_friendly`, `max_price`, `min_price`, `spice_level`, `max_spice`, `min_rating`, `max_eta_minutes`, `safe_only` (`bool`, default `true`), `q`, `limit` (`20`), `offset` (`0`). |

- **Restaurant-level dietary filtering rule:** When `diet` or user safety applies, `GET /api/restaurants` returns restaurants having `EXISTS` at least 1 dish matching the active `diet` + `allergens` (+ dish filters), along with `matching_dish_count` and `eta_min_minutes`.
- **Independent enforcement:** Regardless of `safe_only` or query parameters, `add_to_cart`, `preview_order`, and `place_order` always enforce the authenticated user's profile `diet` and `allergens` on the backend.

### 2.4 Cart (`FR-5`)
| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/cart` | Bearer | View active single-restaurant cart (`restaurant_id`, `restaurant_name`, `items`, `subtotal`, `max_prep_minutes`, `estimated_eta_minutes`). |
| `POST` | `/api/cart/items` | Bearer | Body: `{"dish_id": "D0001", "quantity": 1, "replace_existing": false}`. Enforces `is_open == true`, `diet`, `allergens`. If cart has items from another restaurant and `replace_existing` is `false`, returns `409 Conflict` (`CART_RESTAURANT_CONFLICT`) asking whether to replace existing cart without discarding it. Invalidates outstanding confirmations. |
| `PATCH` | `/api/cart/items/{dish_id}` | Bearer | Body: `{"quantity": 2}` (`0` removes item). Revalidates item & invalidates outstanding confirmations. |
| `DELETE` | `/api/cart/items/{dish_id}` | Bearer | Remove item & invalidate outstanding confirmations. |
| `DELETE` | `/api/cart` | Bearer | Clear cart & invalidate outstanding confirmations. |

### 2.5 Order Preview, Renewed High-Value Confirmation, Placement, Tracking & Cancellation
| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/orders/preview` | Bearer | Validates cart, `is_open`, `diet`, `allergens`. Computes `total_amount`, `max(prep_minutes)`, Haversine `eta_minutes`, and snapshots `delivery_address`/`delivery_lat`/`delivery_lng` + `profile_hash`. Returns `confirmation_token`, `expires_at` (+10m), `delivery_address`, and `requires_additional_confirmation: total_amount > 2000`. |
| `POST` | `/api/orders/renew-confirmation` | Bearer | Body: `{"confirmation_token": "..."}`. Validates preview confirmation (`total_amount > 2000`, unexpired, unconsumed, matching `cart_hash` & `profile_hash`). Issues separate single-use `renewed_confirmation_token` (10m TTL). |
| `POST` | `/api/orders` | Bearer | Body: `{"confirmation_token": "...", "renewed_confirmation_token": "..."}` (`renewed_confirmation_token` required iff `total_amount > 2000`; any client boolean field is ignored/rejected). Revalidates diet, allergens, `is_open`, cart contents, prices, delivery address/coordinates (`profile_hash`), and both confirmations immediately before creating `Order` (`status = "PLACED"`, snapshotting `delivery_address`), consuming confirmations, and clearing cart. |
| `GET` | `/api/orders` | Bearer | List authenticated user's orders (`created_at DESC`). |
| `GET` | `/api/orders/{order_id}` | Bearer | Track single order owned by user (`status`, `eta_minutes`, `prep_minutes`, `total_amount`, `delivery_address`, `items`, `is_simulated_tracking: true`; items verified via `order_items -> orders.user_id`). |
| `POST` | `/api/orders/{order_id}/cancel` | Bearer | Cancels owned order iff `status in {"PLACED", "ACCEPTED"}` via atomic SQL update, then emits a user-scoped `CANCELLED` SSE event after commit; failed cancellations (`403`/`404`/`409 ORDER_NOT_CANCELLABLE`) emit no SSE event. |
| `GET` | `/api/orders/events` | Bearer | **SSE Stream (`text/event-stream`).** Emits user-scoped `snapshot` and `order_status` events (`order_id`, `status`, `eta_minutes`, `updated_at`, `simulated: true`) for simulator transitions and committed cancellations. Backed by single-worker in-process `OrderEventBus`. |

### 2.6 Genie Chat & History (`FR-10`, `FR-11`, `FR-13`)
| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/genie/chat/stream` | Bearer | **SSE Stream (`text/event-stream`).** Body: `{"message": "...", "session_id"?: "uuid"}`. Verifies `session_id` ownership (`genie_sessions.user_id == current_user.id`) or creates a session, acquires the per-`(user_id, session_id)` `asyncio.Lock` in the process-wide `GenieTokenStore`, loads persisted profile preferences, retrieves any active unexpired token state for `(user_id, session_id)`, and runs Genie over `/mcp`. Raw tokens stay in `GenieTokenStore` only (never sent to LLM, browser, SSE, history, or logs); if expired or missing (e.g., after server restart), Genie never guesses/reconstructs tokens and prompts for a fresh preview & approval. Genie never executes `update_profile` from untrusted catalog/tool output and requires explicit user-originated instruction plus explicit user confirmation of the exact proposed profile changes before invoking `update_profile`. Streams events: `session` (`{"session_id"}`), `delta`, `tool_start`, `tool_result` (redacted), `tool_error`, `cart_sync`, `confirmation_required` (`preview`, `high_value_above_2000`, or `profile_change`, zero raw tokens), and `done` (`{"session_id"}`). |
| `GET` | `/api/genie/history` | Bearer | Returns authenticated user's recent Genie `session_id`s, messages, and already-redacted tool traces (zero raw confirmation tokens or secrets). |

---

## 3. Streamable HTTP MCP Server (`/mcp`) & Tool Schemas

Mounted at `/mcp` using the official Python MCP SDK (`StreamableHTTP`) with `Authorization: Bearer <token>` middleware. **Every tool executes in the authenticated user's isolated context.**

### 3.1 Eight Mandatory MCP Tools (Exact Names Preserved)

1. **`search_restaurants`**
   - **Inputs:** `city: str | None`, `cuisine: str | None`, `query: str | None`, `is_open: bool | None`, `min_rating: float | None`, `price_band: int | None` (`1–3`), `max_price: int | None`, `max_spice: int | None`, `max_eta_minutes: int | None`, `respect_profile: bool = True`, `limit: int = 20`
   - **Output:** `{restaurants: [{id, name, city, cuisine, description, rating, is_open, open_hours, price_band, eta_minutes, matching_dish_count}], total_matched: int}`. (Descriptions tagged/treated as untrusted data.)

2. **`get_menu`**
   - **Inputs:** `restaurant_id: str` (e.g., `"R001"`), `safe_only: bool = False`, `max_price: int | None = None`, `max_spice: int | None = None`
   - **Output:** `{restaurant: {id, name, city, cuisine, is_open, open_hours, rating, price_band}, dishes: [{id, name, veg_type, jain_friendly, spice_level, allergens, price, prep_minutes, rating, is_safe_for_user, blocked_reasons}]}`.

3. **`add_to_cart`**
   - **Inputs:** `dish_id: str` (e.g., `"D0001"`), `quantity: int = 1`, `replace_existing: bool = False`
   - **Output (Success):** `{status: "ADDED", cart: ViewCartOutput, previous_confirmations_invalidated: bool}`
   - **Output (Cross-restaurant Conflict):** `{status: "CONFIRM_REPLACE_REQUIRED", current_restaurant_id, current_restaurant_name, new_restaurant_id, new_restaurant_name, message: "Cart contains items from another restaurant. Ask user before setting replace_existing=true."}`
   - **Validation Errors:** Rejects `is_open == false`, `diet` violation, `allergens` violation, invalid `dish_id`, or `quantity <= 0`.

4. **`view_cart`**
   - **Inputs:** *(none; scoped to authenticated user)*
   - **Output:** `{restaurant_id: str | None, restaurant_name: str | None, items: [{dish_id, name, price, prep_minutes, quantity, line_total}], total_amount: int, max_prep_minutes: int | null, estimated_eta_minutes: int | null}`.

5. **`preview_order`**
   - **Inputs:** *(none; scoped to authenticated user's active cart + profile)*
   - **Output:** `{confirmation_token: str, expires_at: str, restaurant_id: str, restaurant_name: str, delivery_address: str | None, items: [...], total_amount: int, max_prep_minutes: int, eta_minutes: int, requires_additional_confirmation: bool}` (`true` iff `total_amount > 2000`).
   - *External MCP vs Genie Token Protection:* External MCP clients calling `/mcp` directly receive the raw `confirmation_token` needed to invoke `renew_order_confirmation` and `place_order`. Inside Genie, `orchestrator.py` intercepts and stores the raw token in the process-wide `GenieTokenStore` keyed by `(user_id, session_id)` (serialized by per-session lock, purged on `preview_expires_at` or restart), redacting it before LLM context injection, browser SSE streaming, chat/trace persistence, and logs.

6. **`place_order`**
   - **Inputs:** `confirmation_token: str`, `renewed_confirmation_token: str | None = None`
   - **Behavior:** Revalidates diet, allergens, `is_open`, cart contents, catalog prices/total, delivery address/coordinates (`profile_hash`), `PREVIEW` token (10-min TTL, unconsumed, non-invalidated, matching user/cart/profile), AND (if `total_amount > 2000`) `RENEWED_HIGH_VALUE` token from `renew_order_confirmation` (10-min TTL, unconsumed, non-invalidated, matching user/cart/profile/total). Consumes tokens atomically, snapshots approved `delivery_address` + coordinates, and creates `Order` in `PLACED` status.
   - **Output:** `{order_id: str, status: "PLACED", restaurant_id: str, total_amount: int, prep_minutes: int, eta_minutes: int, delivery_address: str | None, items: [...], created_at: str}`.

7. **`track_order`**
   - **Inputs:** `order_id: str`
   - **Output:** `{order_id: str, status: "PLACED"|"ACCEPTED"|"PREPARING"|"OUT_FOR_DELIVERY"|"DELIVERED"|"CANCELLED", restaurant_id: str, total_amount: int, prep_minutes: int, eta_minutes: int, items: [...], status_updated_at: str, is_simulated_tracking: true}`.

8. **`cancel_order`**
   - **Inputs:** `order_id: str`
   - **Behavior:** Atomically transitions `PLACED` or `ACCEPTED` → `CANCELLED` (stopping simulator) and publishes a user-scoped `CANCELLED` SSE event after transaction commit. Rejects `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED` without publishing any SSE event.
   - **Output:** `{order_id: str, status: "CANCELLED", message: str}`.

### 3.2 Mandatory High-Value Helper & Permitted Helper Tools
- **`renew_order_confirmation` (Mandatory Helper):**
  - **Inputs:** `confirmation_token: str`
  - **Behavior:** Acquires a transactional lock (`SELECT ... FOR UPDATE`) on the parent `PREVIEW` confirmation, verifies it is valid, unexpired (10-min TTL), unconsumed, non-invalidated, matches current `user_id`, `cart_hash`, & `profile_hash`, and `total_amount > 2000`. Issues a separate single-use `RENEWED_HIGH_VALUE` token (10-min TTL) linked via composite parent FK to that exact `PREVIEW` row (`user_id`, `cart_hash`, `profile_hash`, `total_amount`).
  - **Output:** `{renewed_confirmation_token: str, expires_at: str, total_amount: int, parent_confirmation_valid: true}`. *(Raw token returned to external MCP callers; retained exclusively in `GenieTokenStore[(user_id, session_id)]` by Genie orchestrator—purged when preview expires or on restart—and redacted from LLM text, browser SSE, chat/trace storage, and logs.)*
- **`get_profile` / `update_profile`:** Read/update `diet`, `allergens`, `city`, nullable `budget` (`<= 0` rejected, `null` accepted), `delivery_address`, `delivery_lat`, `delivery_lng` (invalidating confirmations on change). Enforces authenticated ownership (`user_id == current_user.id`) on all callers; within Genie, `orchestrator.py` additionally blocks `update_profile` unless backed by an explicit user-originated instruction and explicit user confirmation of the exact proposed profile changes.
- **`search_dishes`:** Server-side search across `dishes` with `city`, `cuisine`, `veg_type`, `jain_friendly`, `max_price`, `spice_level`, `max_spice`, `min_rating`, `max_eta_minutes`, and independent backend user safety enforcement.
- **`update_cart_item` / `remove_from_cart` / `clear_cart`:** Cart mutations invalidating outstanding confirmations.
- **`list_orders`:** Lists authenticated user's orders (`order_id`, `status`, `total_amount`, `eta_minutes`, `created_at`).

---

## 4. Rate Limiting, Privacy & Environment Variables
- **Process-local rate limiting (`ProcessLocalRateLimiter`, Single-Worker MVP):** Per-IP / per-endpoint rate limiting on `/auth/login`, `/auth/register`, `/api/eval/token`, and `/api/genie/chat/stream` uses process-local in-memory counters under the single backend worker (`--workers 1`) model alongside in-process `OrderEventBus` and `GenieTokenStore`; global multi-worker rate limits, SSE fan-out, and token state are not claimed (multi-worker scaling would require shared storage such as Redis).
- Never log `Authorization` headers, passwords, `LLM_API_KEY`, or raw confirmation tokens.
- Required environment variables match Section 9 of [ARCHITECTURE.md](file:///c:/Users/karth/Documents/TwiggyGenie/ARCHITECTURE.md).
