# UI & UX Design Specification — Twiggy Genie

**Sources of Truth:** [PRD.md](file:///c:/Users/karth/Documents/TwiggyGenie/PRD.md), [API.md](file:///c:/Users/karth/Documents/TwiggyGenie/API.md).  
**Status:** Implemented Design System (React + Vite + TypeScript + Tailwind CSS).

---

## 1. Visual Direction & Design Principles

1. **Safety & Clarity First:** Dietary classification (`veg`, `jain`, `eggetarian`, `nonveg`), allergen warnings, restaurant open/closed status, and price/ETA figures must be immediately scannable without clutter or decorative bloat.
2. **Trustworthy AI Transparency:** Genie's reasoning is backed by a visible, secret-redacted MCP tool execution trace and a live synchronized cart panel—never hiding what tools ran or whether a call succeeded or failed.
3. **Explicit High-Stakes Confirmation:** Every order preview shows itemized dishes, exact INR total, and delivery ETA before approval; orders `> ₹2,000` present an unmistakable secondary confirmation banner/step.
4. **Honest Simulation Labeling:** Live SSE order tracking explicitly states that updates are **simulated order-status progression** (not real rider GPS).

---

## 2. Color System & Typography

### Palette (Tailwind CSS Semantic Tokens)
- **Canvas & Surfaces:** `#F8FAFC` (`slate-50`) app background, `#FFFFFF` cards with `1px solid #E2E8F0` (`slate-200`) borders.
- **Primary Brand Accent:** `#EA580C` (`orange-600`, hover `#C2410C`) for primary actions (`Add`, `Preview Order`, `Send`).
- **Text Hierarchy:** `#0F172A` (`slate-900`) primary, `#475569` (`slate-600`) secondary, `#64748B` (`slate-500`) captions.
- **Dietary & Safety Semantics (High Contrast, WCAG AA ≥ 4.5:1):**
  - `veg`: `#15803D` (`green-700`) on `#DCFCE7` (`green-100`)
  - `jain`: `#0F766E` (`teal-700`) on `#CCFBF1` (`teal-100`)
  - `egg` / `eggetarian`: `#B45309` (`amber-700`) on `#FEF3C7` (`amber-100`)
  - `nonveg`: `#B91C1C` (`red-700`) on `#FEE2E2` (`red-100`)
  - **Allergen Conflict / Closed Restaurant:** `#991B1B` (`red-800`) on `#FEF2F2` with `#FCA5A5` border.
  - **High-Value (`> ₹2,000`) Renewal Alert:** `#92400E` (`amber-800`) on `#FFFBEB` with `#F59E0B` border.

### Typography
- **UI Font:** `Inter, system-ui, -apple-system, sans-serif`.
- **Tabular Numerals (`tabular-nums`):** Required for all INR prices (`₹343`), ETAs (`24 min`), ratings (`4.7`), and spice levels (`0–5`).
- **Monospace:** `JetBrains Mono, ui-monospace, monospace` for `restaurant_id` (`R001`), `dish_id` (`D0001`), `order_id`, and MCP tool names (`add_to_cart`).

---

## 3. Spacing, Layout & Responsive Behavior

- **Grid & Spacing:** `4px` base unit (`p-4` cards, `gap-4` / `gap-6` layout grids, max container width `1280px`).
- **Desktop (`lg` ≥ 1024px):** Top navigation bar + 2-column split workspace on Discovery/Genie views (`~65%` main browse/chat pane + `~35%` sticky **Live Cart & Preview Panel**).
- **Mobile (`< 1024px`):** Single-column layout with bottom/header cart summary pill opening a slide-over **Live Cart Drawer** so cart sync stays accessible on small viewports.

---

## 4. Reusable Components

1. **`TopNav`:** App title, city & active diet/allergen summary pills (clicking opens Profile/Preferences), navigation links (`Discover`, `Genie`, `Orders`, `Profile`), and Logout.
2. **`FilterBar`:** Server-backed controls for `city`, `cuisine`, `diet`/safe toggle, `price_band` (`1–3`), dish `max_price` (₹), `min_rating`, `max_eta_minutes`, and `max_spice` (`0–5`), plus active filter clear button.
3. **`RestaurantCard`:** Name, `id` (`R001`), city, cuisine, rating, `price_band` (`₹`–`₹₹₹`), `is_open` badge (`Open` / `Closed — Not accepting orders`), `matching_dish_count`, ETA estimate, and truncated plain-text `description` rendered strictly as escaped text (never HTML/Markdown interpreted as UI directives).
4. **`DishRow`:** `id` (`D0001`), name, `veg_type`/`jain_friendly` badge, `spice_level` (`0–5`), allergen chips (highlighting any match with user profile), `prep_minutes`, `price` (₹), `is_safe_for_user` / `blocked_reasons` safety indicators, and `Add` button (disabled with reason tooltip from `blocked_reasons` when restaurant is closed or dish violates user's diet/allergens).
5. **`LiveCartPanel`:** Always synchronized with backend `view_cart` (both on manual UI clicks and automatically when Genie triggers `cart_sync`). Supports quantity `+`/`-`, remove, clear, `Preview Order`, and displays cross-restaurant replace-cart confirmation modal when `CART_RESTAURANT_CONFLICT` occurs.
6. **`CheckoutConfirmationCard`:** Displays itemized `preview_order` output, `total_amount` (₹), `max(prep_minutes)` + `eta_minutes`, 10-minute countdown timer, and:
   - Standard `Confirm & Place Order` button (`<= ₹2,000`), or
   - Explicit two-step `High-Value Order (> ₹2,000)` warning + `Authorize High-Value Order` (`renew_order_confirmation`) → `Place Order` flow.
7. **`ToolTraceList` (in Genie):** Collapsible/compact card per MCP tool call showing:
   - `tool_name` (`search_restaurants`, `add_to_cart`, etc.)
   - Status pill (`Running` spinner, `Succeeded` green check, `Failed` red badge)
   - Readable summary / error message
   - **Never** displays passwords, JWTs, or raw preview/renewed confirmation tokens (process-wide server-side `GenieTokenStore` retains raw tokens and streams only redacted summaries).
8. **`OrderTimelineCard`:** Shows `order_id`, restaurant, itemized snapshot, total (₹), ETA, explicit `"Simulated Live Status (not real GPS)"` badge, 5-step progress stepper (`PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED`, or `CANCELLED` banner), SSE live-connection indicator, and `Cancel Order` button enabled only for `PLACED` and `ACCEPTED`.

---

## 5. Navigation, Forms & States (Loading / Empty / Error)

- **Loading:** Skeleton rows for restaurants/menus/orders; typing/streaming cursor + `"Running <tool_name>..."` indicator in Genie.
- **Empty:** Clear empty states with `"Reset Filters"` action when no restaurants/dishes match (e.g., Mumbai Desserts or soy-free Chinese), `"Your cart is empty"` prompt, and `"No orders yet"` state.
- **Error:** Inline non-intrusive banners/alerts showing exact server `error.message` (e.g., allergen blocked, closed restaurant, confirmation expired/invalidated, non-cancellable order status) with actionable recovery buttons (`Re-run Preview`, `Replace Cart`).
- **Accessibility:** Semantic `<button>`, `<label>`, focus-visible rings, keyboard-dismissible modals, `aria-live="polite"` on Genie streaming output and SSE Order Timeline updates.

---

## 6. Page-Level Layout Guidance (6 Screens)

1. **Login / Register (`/auth`):** Clean centered card with mode tabs (`Login` / `Register`), email/password fields, and initial profile preferences (`diet`, `allergens`, `city`, optional `budget`).
2. **Profile & Preferences (`/profile`):** Form persisting `diet` (`veg` | `jain` | `eggetarian` | `nonveg`), multi-select `allergens`, `city`, nullable `budget` (blank submits `null`; `<= 0` shows inline validation error), and delivery address / optional coordinates (displaying active city-centroid fallback notice when coordinates are blank).
3. **Discover Restaurants (`/discover`):** `FilterBar` + grid of `RestaurantCard`s + sticky `LiveCartPanel`.
4. **Restaurant Menu (`/restaurants/:id`):** Restaurant header (with `Open`/`Closed` banner and ETA), safe-only toggle + dish filters, `DishRow` list + sticky `LiveCartPanel`.
5. **Genie Workspace (`/genie`):** Left/main column: streaming chat messages (maintaining `session_id` across turns), inline `ToolTraceList`, inline `CheckoutConfirmationCard` (enforcing 4-step UX & `> ₹2,000` separate approval; showing a clear recovery prompt to re-preview and re-approve if preview expires or a server restart clears active token state; presenting any user-requested profile change for explicit confirmation before `update_profile`), and composer; right column: synchronized `LiveCartPanel` + active persisted preference summary pills.
6. **Orders & Live Simulated Tracking (`/orders`):** List of `OrderTimelineCard`s updated automatically via authenticated `GET /api/orders/events` SSE stream without page refresh, with clear `"Simulated status updates"` notice.
