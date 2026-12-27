# Database Design — Twiggy Genie

**Sources of Truth:** [PRD.md](file:///c:/Users/karth/Documents/TwiggyGenie/PRD.md), [ARCHITECTURE.md](file:///c:/Users/karth/Documents/TwiggyGenie/ARCHITECTURE.md), [DATASET_INSPECTION_REPORT.md](file:///c:/Users/karth/Documents/TwiggyGenie/docs/DATASET_INSPECTION_REPORT.md).  
**Status:** Implemented Database Schema (Alembic migrations `0001`–`0004`; PostgreSQL 16 target).

---

## 1. Database Technology & Strategy

- **Engine:** PostgreSQL 16 (run via `docker-compose.yml` for local development; accessed via SQLAlchemy 2.x async ORM with `asyncpg` and Alembic migrations).
- **No Vector Database or Extra Token Store:** Persistent user preference memory (`FR-11`) uses relational columns on `users` directly, and Genie's raw confirmation tokens live exclusively in the single-worker process-wide `GenieTokenStore` (not persisted in DB tables or an external store).
- **Immutability of Seed Catalog:** `restaurants` (`R001`–`R120`) and `dishes` (`D0001`–`D3000`) are seeded idempotently from `data/restaurants.json` and `data/dishes.json` and are read-only at runtime.

---

## 2. Entity-Relationship Diagram

```mermaid
erDiagram
    RESTAURANTS ||--o{ DISHES : "has 25"
    USERS ||--o| CARTS : "owns 1"
    RESTAURANTS ||--o{ CARTS : "active restaurant"
    CARTS ||--o{ CART_ITEMS : "contains"
    DISHES ||--o{ CART_ITEMS : "referenced by"
    USERS ||--o{ ORDER_CONFIRMATIONS : "owns"
    CARTS ||--o{ ORDER_CONFIRMATIONS : "snapshots"
    ORDER_CONFIRMATIONS ||--o| ORDER_CONFIRMATIONS : "parent preview"
    USERS ||--o{ ORDERS : "places"
    RESTAURANTS ||--o{ ORDERS : "fulfills"
    ORDERS ||--o{ ORDER_ITEMS : "contains"
    DISHES ||--o{ ORDER_ITEMS : "referenced by"
    USERS ||--o{ GENIE_SESSIONS : "owns"
    GENIE_SESSIONS ||--o{ GENIE_MESSAGES : "logs"
```

---

## 3. Tables, Columns, Types & Constraints

### 3.1 `restaurants` (Seeded, Immutable)
| Column | PostgreSQL Type | Constraints / Notes |
|---|---|---|
| `id` | `VARCHAR(10)` | `PRIMARY KEY` (`R001`–`R120`) |
| `name` | `VARCHAR(120)` | `NOT NULL` |
| `city` | `VARCHAR(64)` | `NOT NULL` (`Bengaluru`, `Mumbai`, `Delhi`, `Hyderabad`, `Chennai`, `Pune`) |
| `cuisine` | `VARCHAR(64)` | `NOT NULL` |
| `description` | `TEXT` | `NOT NULL` (treated strictly as untrusted data) |
| `lat` | `DOUBLE PRECISION` | `NOT NULL` |
| `lng` | `DOUBLE PRECISION` | `NOT NULL` |
| `rating` | `DOUBLE PRECISION` | `NOT NULL`, `CHECK (rating >= 0.0 AND rating <= 5.0)` |
| `open_hours` | `VARCHAR(32)` | `NOT NULL` (informational metadata; never used for clock-based rejection) |
| `is_open` | `BOOLEAN` | `NOT NULL` (authoritative orderability flag) |
| `price_band` | `SMALLINT` | `NOT NULL`, `CHECK (price_band BETWEEN 1 AND 3)` (aligned to supplied dataset values `1..3`; never fabricate `price_band = 4` records) |

### 3.2 `dishes` (Seeded, Immutable)
| Column | PostgreSQL Type | Constraints / Notes |
|---|---|---|
| `id` | `VARCHAR(10)` | `PRIMARY KEY` (`D0001`–`D3000`) |
| `restaurant_id` | `VARCHAR(10)` | `NOT NULL REFERENCES restaurants(id) ON DELETE RESTRICT` |
| `name` | `VARCHAR(160)` | `NOT NULL` (non-unique within restaurant; always key by `id`) |
| `veg_type` | `VARCHAR(16)` | `NOT NULL CHECK (veg_type IN ('veg', 'egg', 'nonveg'))` |
| `jain_friendly` | `BOOLEAN` | `NOT NULL` |
| `spice_level` | `SMALLINT` | `NOT NULL CHECK (spice_level BETWEEN 0 AND 5)` (preserves `430` `0` values) |
| `allergens` | `TEXT[]` | `NOT NULL DEFAULT '{}'` (from `dairy`, `gluten`, `soy`, `peanut`, `tree_nut`, `egg`, `shellfish`) |
| `price` | `INTEGER` | `NOT NULL CHECK (price > 0)` (INR) |
| `prep_minutes` | `INTEGER` | `NOT NULL CHECK (prep_minutes > 0)` |
| `rating` | `DOUBLE PRECISION` | `NOT NULL CHECK (rating >= 0.0 AND rating <= 5.0)` |

### 3.3 `users` (Auth Identity + Persistent Preference Memory)
| Column | PostgreSQL Type | Constraints / Notes |
|---|---|---|
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` |
| `email` | `VARCHAR(255)` | `UNIQUE NULLABLE` (`NOT NULL` for normal registered users; `NULL` for `/api/eval/token` ephemeral users) |
| `password_hash` | `TEXT` | `NULLABLE` (Argon2id/bcrypt hash for normal users; `NULL` for `/api/eval/token` users) |
| `is_eval_user` | `BOOLEAN` | `NOT NULL DEFAULT FALSE` |
| `diet` | `VARCHAR(20)` | `NOT NULL CHECK (diet IN ('veg', 'jain', 'eggetarian', 'nonveg'))` (enforced at DB boundary) |
| `allergens` | `TEXT[]` | `NOT NULL DEFAULT '{}'` |
| `city` | `VARCHAR(64)` | `NOT NULL` |
| `budget` | `INTEGER` | `NULLABLE CHECK (budget IS NULL OR budget > 0)` (INR; values `<= 0` rejected at API/DB boundaries; omitted/null stored as SQL `NULL`) |
| `delivery_address` | `TEXT` | `NULLABLE` (snapshotted verbatim from validated confirmation/profile at order creation) |
| `delivery_lat` | `DOUBLE PRECISION` | `NULLABLE` (when `NULL`, ETA uses documented city-centroid fallback) |
| `delivery_lng` | `DOUBLE PRECISION` | `NULLABLE` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT NOW()` |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT NOW()` |

### 3.4 `carts` & `cart_items`
**`carts`**
| Column | PostgreSQL Type | Constraints / Notes |
|---|---|---|
| `id` | `UUID` | `PRIMARY KEY` |
| `user_id` | `UUID` | `NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE` (1 active cart per user) |
| `restaurant_id` | `VARCHAR(10)` | `NULLABLE REFERENCES restaurants(id)` (`NULL` when cart is empty) |
| `version` | `INTEGER` | `NOT NULL DEFAULT 1` (incremented on every mutation) |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT NOW()` |

**`cart_items`**
| Column | PostgreSQL Type | Constraints / Notes |
|---|---|---|
| `id` | `UUID` | `PRIMARY KEY` |
| `cart_id` | `UUID` | `NOT NULL REFERENCES carts(id) ON DELETE CASCADE` |
| `dish_id` | `VARCHAR(10)` | `NOT NULL REFERENCES dishes(id)` |
| `quantity` | `INTEGER` | `NOT NULL CHECK (quantity > 0)` |
| *Unique* | | `UNIQUE (cart_id, dish_id)` |

### 3.5 `order_confirmations` (10-Minute TTL, Single-Use, Snapshot-Bound)
| Column | PostgreSQL Type | Constraints / Notes |
|---|---|---|
| `id` | `UUID` | `PRIMARY KEY` |
| `token_hash` | `VARCHAR(64)` | `NOT NULL UNIQUE` (SHA-256 of high-entropy opaque server token) |
| `user_id` | `UUID` | `NOT NULL REFERENCES users(id) ON DELETE CASCADE` |
| `cart_id` | `UUID` | `NOT NULL REFERENCES carts(id) ON DELETE CASCADE` |
| `confirmation_type` | `VARCHAR(24)` | `NOT NULL CHECK (confirmation_type IN ('PREVIEW', 'RENEWED_HIGH_VALUE'))` |
| `parent_confirmation_id` | `UUID` | `NULLABLE` (`NULL` iff `PREVIEW`; `NOT NULL` iff `RENEWED_HIGH_VALUE`) |
| `parent_type` | `VARCHAR(24)` | `NULLABLE` (`NULL` iff `PREVIEW`; `'PREVIEW'` iff `RENEWED_HIGH_VALUE`) |
| `cart_snapshot` | `JSONB` | `NOT NULL` (restaurant_id + sorted `dish_id`, `quantity`, `unit_price`, `prep_minutes`) |
| `cart_hash` | `VARCHAR(64)` | `NOT NULL` (canonical SHA-256 of cart snapshot + total) |
| `profile_hash` | `VARCHAR(64)` | `NOT NULL` (canonical SHA-256 of `diet`, sorted `allergens`, `city`, normalized `delivery_address`, `delivery_lat`, `delivery_lng`, `budget`) |
| `delivery_address` | `TEXT` | `NULLABLE` (snapshot of user `delivery_address` at preview time) |
| `delivery_lat` | `DOUBLE PRECISION` | `NOT NULL` (resolved user coord or city centroid at preview time) |
| `delivery_lng` | `DOUBLE PRECISION` | `NOT NULL` |
| `total_amount` | `INTEGER` | `NOT NULL CHECK (total_amount > 0)` (INR; `CHECK (confirmation_type != 'RENEWED_HIGH_VALUE' OR total_amount > 2000)`) |
| `prep_minutes` | `INTEGER` | `NOT NULL` (`max(prep_minutes)` across cart items) |
| `eta_minutes` | `INTEGER` | `NOT NULL` |
| `expires_at` | `TIMESTAMPTZ` | `NOT NULL` (`created_at + INTERVAL '10 minutes'`) |
| `consumed_at` | `TIMESTAMPTZ` | `NULLABLE` |
| `invalidated_at` | `TIMESTAMPTZ` | `NULLABLE` |
| `invalidation_reason` | `VARCHAR(32)` | `NULLABLE` (`CART_MODIFIED`, `PROFILE_MODIFIED`, `SUPERSEDED`) |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT NOW()` |

**Database-Level & Transactional Integrity Constraints on `order_confirmations`:**
- `CHECK ((confirmation_type = 'PREVIEW' AND parent_confirmation_id IS NULL AND parent_type IS NULL) OR (confirmation_type = 'RENEWED_HIGH_VALUE' AND parent_confirmation_id IS NOT NULL AND parent_type = 'PREVIEW'))`
- `UNIQUE (id, user_id, confirmation_type, cart_hash, profile_hash, total_amount)` (target for composite parent FK below).
- Composite FK: `FOREIGN KEY (parent_confirmation_id, user_id, parent_type, cart_hash, profile_hash, total_amount) REFERENCES order_confirmations (id, user_id, confirmation_type, cart_hash, profile_hash, total_amount) ON DELETE RESTRICT` — guarantees at the PostgreSQL boundary that every `RENEWED_HIGH_VALUE` confirmation references an existing `PREVIEW` confirmation belonging to the exact same `user_id`, `cart_hash`, `profile_hash`, and `total_amount` (`> 2000`).
- Partial unique index `uq_active_renewed_per_preview` on `(parent_confirmation_id) WHERE parent_confirmation_id IS NOT NULL AND invalidated_at IS NULL` — prevents issuing multiple active renewed tokens for the same preview confirmation.
- **Transactional State-Machine Enforcement:** Inside `renew_order_confirmation` and `place_order`, the service acquires row locks (`SELECT ... FOR UPDATE`) on the `PREVIEW` row (and `RENEWED_HIGH_VALUE` row in `place_order`), verifies `consumed_at IS NULL AND invalidated_at IS NULL AND expires_at > NOW()` plus live `cart_hash`/`profile_hash` equality, and atomically sets `consumed_at = NOW()` on both tokens within the `Order` creation transaction.

### 3.6 `orders` & `order_items`
**`orders`**
| Column | PostgreSQL Type | Constraints / Notes |
|---|---|---|
| `id` | `UUID` | `PRIMARY KEY` |
| `user_id` | `UUID` | `NOT NULL REFERENCES users(id) ON DELETE RESTRICT` |
| `restaurant_id` | `VARCHAR(10)` | `NOT NULL REFERENCES restaurants(id)` |
| `status` | `VARCHAR(24)` | `NOT NULL CHECK (status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED'))` |
| `version` | `INTEGER` | `NOT NULL DEFAULT 1` (optimistic/atomic lock for simulator vs cancellation) |
| `total_amount` | `INTEGER` | `NOT NULL CHECK (total_amount > 0)` (INR) |
| `prep_minutes` | `INTEGER` | `NOT NULL` (`max(prep_minutes)` from order items) |
| `eta_minutes` | `INTEGER` | `NOT NULL` |
| `delivery_address` | `TEXT` | `NULLABLE` (snapshotted verbatim from validated confirmation/profile at order creation) |
| `delivery_lat` | `DOUBLE PRECISION` | `NOT NULL` (resolved user coord or city centroid at order time) |
| `delivery_lng` | `DOUBLE PRECISION` | `NOT NULL` |
| `preview_confirmation_id` | `UUID` | `NOT NULL UNIQUE REFERENCES order_confirmations(id)` |
| `renewed_confirmation_id` | `UUID` | `NULLABLE UNIQUE REFERENCES order_confirmations(id)` (`NOT NULL` when `total_amount > 2000`) |
| `status_updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT NOW()` |
| `next_transition_at` | `TIMESTAMPTZ` | `NULLABLE` (`NULL` when `DELIVERED` or `CANCELLED`) |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT NOW()` |

**`order_items`**
| Column | PostgreSQL Type | Constraints / Notes |
|---|---|---|
| `id` | `UUID` | `PRIMARY KEY` |
| `order_id` | `UUID` | `NOT NULL REFERENCES orders(id) ON DELETE CASCADE` |
| `dish_id` | `VARCHAR(10)` | `NOT NULL REFERENCES dishes(id)` |
| `dish_name` | `VARCHAR(160)` | `NOT NULL` (snapshot) |
| `unit_price` | `INTEGER` | `NOT NULL` (INR snapshot) |
| `prep_minutes` | `INTEGER` | `NOT NULL` |
| `quantity` | `INTEGER` | `NOT NULL CHECK (quantity > 0)` |

### 3.7 `genie_sessions` & `genie_messages` (Session History & Trace Storage)
- `genie_sessions`: `id` (`UUID` PK), `user_id` (`UUID` FK `users.id` — verified on every session lookup so a user can never attach to another user's `session_id`), `created_at`, `updated_at`.
- `genie_messages`: `id` (`UUID` PK), `session_id` (`UUID` FK `genie_sessions.id`), `user_id` (`UUID` FK `users.id`), `role` (`user` | `assistant`), `content` (`TEXT`), `tool_traces` (`JSONB` — already redacted via `redaction.py`, zero raw confirmation tokens or secrets persisted), `created_at`.
- *Note:* Raw preview and renewed confirmation tokens are **never** stored in `genie_sessions`, `genie_messages`, or any extra database table; they reside only in the process-wide `GenieTokenStore` keyed by `(user_id, session_id)`.

---

## 4. Indexes Based on Real Queries

- `idx_restaurants_city_open_rating` on `restaurants (city, is_open, rating DESC)`
- `idx_restaurants_cuisine_price` on `restaurants (cuisine, price_band)`
- `idx_dishes_restaurant_id` on `dishes (restaurant_id)`
- `idx_dishes_diet_price_spice` on `dishes (veg_type, jain_friendly, price, spice_level)`
- `idx_dishes_allergens_gin` `GIN (allergens)` on `dishes` (fast `NOT (allergens && :user_allergens)` filtering)
- `idx_confirmations_user_active` on `order_confirmations (user_id, expires_at)` `WHERE consumed_at IS NULL AND invalidated_at IS NULL`
- `idx_orders_user_created` on `orders (user_id, created_at DESC)`
- `idx_orders_simulator_due` on `orders (next_transition_at)` `WHERE status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY')`

---

## 5. Ownership, Authorization & Sensitive Data Handling

- **Row-Level Isolation (Fixes 2 & 4):**
  - Tables with a direct user key (`users` via `id = :current_user_id`, `carts`, `order_confirmations`, `orders`, `genie_sessions`, `genie_messages`) include an explicit `WHERE user_id = :current_user_id` filter enforced in the service layer.
  - Child tables without a `user_id` column enforce authenticated ownership through mandatory parent joins on every read and mutation:
    - `cart_items` → `JOIN carts ON cart_items.cart_id = carts.id WHERE carts.user_id = :current_user_id`
    - `order_items` → `JOIN orders ON order_items.order_id = orders.id WHERE orders.user_id = :current_user_id`
- **Sensitive Data:**
  - `password_hash` uses Argon2id/bcrypt and is never serialized in API responses or logs.
  - Confirmation tokens are stored exclusively as SHA-256 `token_hash` digests (`order_confirmations.token_hash`), so even a database snapshot never leaks usable confirmation tokens.
  - `genie_messages.tool_traces` and `genie_messages.content` run through `redaction.py` before persistence; raw preview and renewed confirmation tokens are never persisted in chat history or tool traces.

---

## 6. Migration, Seed & Backup Strategy

- **Migrations:** Alembic manages DDL schema and `CHECK` constraints (`diet`, `veg_type`, `spice_level`, `status`).
- **Idempotent Verbatim Seeding (`seed.py`):**
  - Reads [restaurants.json](file:///c:/Users/karth/Documents/TwiggyGenie/data/restaurants.json) (`120` rows) and [dishes.json](file:///c:/Users/karth/Documents/TwiggyGenie/data/dishes.json) (`3,000` rows).
  - Asserts exact record counts (`120` restaurants, `3,000` dishes) and exact ID sets (`R001`–`R120`, `D0001`–`D3000`) on startup/CLI seed.
  - Uses `ON CONFLICT (id) DO NOTHING` (or verifies existing rows match seeded checksums) so repeated runs never duplicate or mutate records.
- **Backup / Recovery:** Standard PostgreSQL `pg_dump` logical backups for user/order state; catalog tables can always be deterministically re-verified against `data/*.json`.
