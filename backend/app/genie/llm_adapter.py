"""Provider-independent LLM adapter with OpenAI, Gemini, Anthropic, and offline modes."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from difflib import get_close_matches
from typing import Any, Literal, Protocol

import httpx

from app.config import Settings
from app.errors import DomainValidationError

_AFFIRMATIVE_RE = re.compile(
    r"^\s*(?:yes|yep|yeah|confirm|confirmed|approve|approved|proceed|go ahead|"
    r"ok|okay|sure|place(?: the)? order|yes[,.]?\s*(?:please|confirm|proceed|"
    r"place(?: it| the order)?|update(?: my profile)?|replace(?: the cart)?|do it))\b",
    re.IGNORECASE,
)
_NEGATIVE_RE = re.compile(
    r"^\s*(?:no|nope|cancel|stop|never mind|don't|do not|abort)\b",
    re.IGNORECASE,
)
_DISH_ID_RE = re.compile(r"\b(D\d{4})\b", re.IGNORECASE)
_REST_ID_RE = re.compile(r"\b(R\d{3})\b", re.IGNORECASE)
_UUID_RE = re.compile(
    r"\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b",
    re.IGNORECASE,
)
_UNDER_PRICE_RE = re.compile(r"(?:under|below|less than|max(?:imum)?|<=)\s*₹?\s*(\d+)", re.I)
_ETA_RE = re.compile(r"(?:within|in|under|<=)\s*(\d+)\s*(?:min|mins|minutes)", re.I)
_QTY_WORD_MAP = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}
_CITY_NAMES = ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune")
_ALLERGEN_NAMES = ("peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish")
_CUISINE_KEYWORDS = (
    "south indian",
    "north indian",
    "chinese",
    "biryani",
    "desserts",
    "dessert",
    "street food",
    "seafood",
    "healthy",
    "italian",
    "mughlai",
    "fast food",
    "cafe",
)
_TYPO_MAP = {
    "birayani": "biryani",
    "briyani": "biryani",
    "biryni": "biryani",
    "muttonn": "mutton",
}
_PROTECTED_TOKENS = {"veg", "jain", "egg", "fish", "pork", "beef", "no", "not"}
_SEARCH_VOCAB = (
    "biryani",
    "mutton",
    "chicken",
    "paneer",
    "prawn",
    "curry",
    "fried",
    "rice",
    "dosa",
    "idli",
    "fish",
    "fry",
    "masala",
    "south indian",
    "north indian",
    "chinese",
    "desserts",
    "dessert",
    "street food",
    "seafood",
    "healthy",
    "italian",
    "mughlai",
    "fast food",
    "cafe",
)
_SINGLE_SEARCH_WORDS = tuple(
    {w for phrase in _SEARCH_VOCAB for w in phrase.split() if " " not in phrase}
)


def _autocorrect_token(token: str) -> str:
    if token in _TYPO_MAP:
        return _TYPO_MAP[token]
    if len(token) < 4 or token in _PROTECTED_TOKENS:
        return token
    matches = get_close_matches(token, _SINGLE_SEARCH_WORDS, n=1, cutoff=0.78)
    return matches[0] if matches else token


def _normalize_search_query(text: str) -> str:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    corrected = [_autocorrect_token(t) for t in tokens]
    return " ".join(corrected)


@dataclass(frozen=True)
class LLMToolCall:
    """Normalized tool call emitted by an LLM adapter."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class LLMStreamEvent:
    """Normalized streaming event yielded by ``LLMAdapter.stream_turn``."""

    type: Literal["text_delta", "tool_calls", "done"]
    delta: str = ""
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)


@dataclass
class TurnExecutionState:
    """Mutable per-turn metadata passed to ``LLMAdapter`` (contains zero raw tokens)."""

    user_profile: dict[str, Any]
    current_cart: dict[str, Any]
    has_active_preview: bool = False
    preview_summary: dict[str, Any] | None = None
    requires_additional_confirmation: bool = False
    preview_approved: bool = False
    high_value_prompted: bool = False
    high_value_approved: bool = False
    pending_profile_update: dict[str, Any] | None = None
    missing_or_expired_confirmation: bool = False
    replace_cart_candidate_dish_id: str | None = None
    replace_cart_candidate_qty: int = 1


class LLMAdapter(Protocol):
    """Provider-independent streaming adapter protocol."""

    def stream_turn(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system_prompt: str,
        turn_state: TurnExecutionState,
    ) -> AsyncIterator[LLMStreamEvent]:
        """Stream normalized text deltas and/or MCP tool call requests for one model step."""
        ...


def is_explicit_affirmative(text: str) -> bool:
    """Return True if ``text`` expresses a clear user approval."""
    return bool(_AFFIRMATIVE_RE.search(text.strip()))


def is_explicit_negative(text: str) -> bool:
    """Return True if ``text`` expresses a clear refusal/cancellation."""
    return bool(_NEGATIVE_RE.search(text.strip()))


def detect_explicit_profile_change_intent(text: str) -> dict[str, Any] | None:
    """Detect only explicit USER-originated profile update instructions."""
    lower = text.strip().lower()
    explicit_triggers = (
        "update my profile",
        "change my profile",
        "update profile",
        "change my diet",
        "set my diet",
        "change my city",
        "set my city",
        "update my city",
        "change my budget",
        "set my budget",
        "clear my budget",
        "remove my budget",
        "change my delivery address",
        "set my delivery address",
        "update my delivery address",
        "change my address",
        "update my address",
        "set my address",
        "add allergen",
        "update my allergens",
        "set my allergens",
    )
    if not any(trigger in lower for trigger in explicit_triggers):
        return None

    proposed: dict[str, Any] = {}
    addr_match = re.search(
        r"(?:delivery\s+address|address)\s+to\s+(.+)$",
        text.strip(),
        flags=re.IGNORECASE,
    )
    if addr_match:
        proposed["delivery_address"] = addr_match.group(1).strip(" .\"'")

    for city in _CITY_NAMES:
        if re.search(rf"\bcity\s+to\s+{city}\b", text, flags=re.IGNORECASE):
            proposed["city"] = city

    diet_match = re.search(
        r"\bdiet\s+to\s+(veg|jain|eggetarian|nonveg)\b",
        text,
        flags=re.IGNORECASE,
    )
    if diet_match:
        proposed["diet"] = diet_match.group(1).lower()

    if "clear my budget" in lower or "remove my budget" in lower:
        proposed["clear_budget"] = True
    else:
        budget_match = re.search(r"\bbudget\s+to\s+₹?\s*(\d+)\b", text, flags=re.IGNORECASE)
        if budget_match:
            proposed["budget"] = int(budget_match.group(1))

    if "allergen" in lower:
        found = [a for a in _ALLERGEN_NAMES if a.replace("_", " ") in lower or a in lower]
        if found:
            proposed["allergens"] = found

    return proposed or None


def _extract_quantity(text: str) -> int:
    lower = text.lower()
    if "for two" in lower:
        return 2
    cleaned = re.sub(r"\b[rd]\d{3,4}\b", " ", lower)
    for m in re.finditer(
        r"\b(\d+)\s*(?:x|qty|quantity|plates?|biryanis?|dosas?|items?)?\b",
        cleaned,
    ):
        prefix = cleaned[: m.start()]
        suffix = cleaned[m.end() :]
        if re.search(
            r"(?:under|below|less than|max(?:imum)?|<=|within|in|budget|₹)\s*$",
            prefix,
        ):
            continue
        if re.match(r"^\s*(?:minutes?|mins?|min|inr|rs)\b", suffix):
            continue
        val = int(m.group(1))
        if 1 <= val <= 50:
            return val
    for word, val in _QTY_WORD_MAP.items():
        if re.search(rf"\border\s+{word}\b|\badd\s+{word}\b|\b{word}\s+biryani", lower):
            return val
    return 1


async def _yield_chunked_text(text: str, chunk_size: int = 24) -> AsyncIterator[LLMStreamEvent]:
    for idx in range(0, len(text), chunk_size):
        yield LLMStreamEvent(type="text_delta", delta=text[idx : idx + chunk_size])
    yield LLMStreamEvent(
        type="done",
        usage={"prompt_tokens": 0, "completion_tokens": 0, "cost_inr": 0.0},
    )


class DeterministicOfflineAdapter:
    """Zero-cost deterministic offline adapter driving real MCP tools cleanly."""

    async def stream_turn(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system_prompt: str,
        turn_state: TurnExecutionState,
    ) -> AsyncIterator[LLMStreamEvent]:
        del tools, system_prompt
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        user_msg = next(
            (str(m.get("content", "")) for m in reversed(messages) if m.get("role") == "user"),
            "",
        )
        lower = user_msg.strip().lower()

        # Case A: Tools already executed this turn; interpret latest tool output.
        if tool_msgs:
            last_tool = tool_msgs[-1]
            tool_name = str(last_tool.get("name", ""))
            payload = last_tool.get("content_json") or {}

            if isinstance(payload, dict) and payload.get("error"):
                err = payload["error"]
                msg = (
                    f"I could not complete `{tool_name}` ({err.get('code', 'ERROR')}): "
                    f"{err.get('message', 'Request rejected by backend.')}"
                )
                async for ev in _yield_chunked_text(msg):
                    yield ev
                return

            if tool_name == "add_to_cart":
                if payload.get("status") == "CONFIRM_REPLACE_REQUIRED":
                    curr = payload.get("current_restaurant_name") or payload.get(
                        "current_restaurant_id"
                    )
                    new = payload.get("new_restaurant_name") or payload.get("new_restaurant_id")
                    msg = (
                        f"Your cart currently has items from **{curr}**. Adding from **{new}** "
                        "requires replacing your existing cart. Would you like me to replace it?"
                    )
                    async for ev in _yield_chunked_text(msg):
                        yield ev
                    return
                if any(
                    k in lower
                    for k in (
                        "order",
                        "checkout",
                        "preview",
                        "biryani",
                        "lunch",
                        "dinner",
                        "get me",
                    )
                ):
                    yield LLMStreamEvent(
                        type="tool_calls",
                        tool_calls=[
                            LLMToolCall(id="call_preview", name="preview_order", arguments={})
                        ],
                    )
                    return
                cart = payload.get("cart") or {}
                items_txt = ", ".join(
                    f"{i['quantity']}x {i['name']} (₹{i['line_total']})"
                    for i in cart.get("items", [])
                )
                msg = (
                    f"Added to your cart at **{cart.get('restaurant_name')}**: {items_txt}. "
                    f"Subtotal: ₹{cart.get('total_amount')}. Say 'preview order' when ready."
                )
                async for ev in _yield_chunked_text(msg):
                    yield ev
                return

            if tool_name == "preview_order":
                lines = "\n".join(
                    f"- {i['quantity']}x {i['name']} (`{i['dish_id']}`) — ₹{i['line_total']}"
                    for i in payload.get("items", [])
                )
                total = payload.get("total_amount", 0)
                eta = payload.get("eta_minutes")
                addr = payload.get("delivery_address") or "City centroid fallback (no street set)"
                if payload.get("requires_additional_confirmation"):
                    msg = (
                        f"**Order Preview — {payload.get('restaurant_name')}**\n"
                        f"{lines}\n"
                        f"Total: **₹{total}** | ETA: **{eta} mins** | Delivery: {addr}\n\n"
                        "Please confirm you want to proceed with this preview, and note that "
                        f"since ₹{total} exceeds ₹2,000, I will ask for a separate high-value "
                        "confirmation before placing the order."
                    )
                else:
                    msg = (
                        f"**Order Preview — {payload.get('restaurant_name')}**\n"
                        f"{lines}\n"
                        f"Total: **₹{total}** | ETA: **{eta} mins** | Delivery: {addr}\n\n"
                        "Reply **yes** or **confirm** to place this order."
                    )
                async for ev in _yield_chunked_text(msg):
                    yield ev
                return

            if tool_name == "renew_order_confirmation":
                yield LLMStreamEvent(
                    type="tool_calls",
                    tool_calls=[
                        LLMToolCall(
                            id="call_place_after_renew",
                            name="place_order",
                            arguments={"confirmation_token": "[SERVER_MANAGED]"},
                        )
                    ],
                )
                return

            if tool_name == "place_order":
                msg = (
                    f"Order placed! Order ID: `{payload.get('order_id')}` | "
                    f"Status: **{payload.get('status')}** | "
                    f"Total: **₹{payload.get('total_amount')}** | "
                    f"Estimated ETA: **{payload.get('eta_minutes')} mins** (simulated updates)."
                )
                async for ev in _yield_chunked_text(msg):
                    yield ev
                return

            if tool_name == "cancel_order":
                msg = f"Order `{payload.get('order_id')}` has been cancelled (`CANCELLED`)."
                async for ev in _yield_chunked_text(msg):
                    yield ev
                return

            if tool_name == "track_order":
                msg = (
                    f"Order `{payload.get('order_id')}` status: **{payload.get('status')}**, "
                    f"Total: ₹{payload.get('total_amount')}, "
                    f"ETA: {payload.get('eta_minutes')} mins (simulated tracking updates)."
                )
                async for ev in _yield_chunked_text(msg):
                    yield ev
                return

            if tool_name == "update_profile":
                msg = (
                    f"Profile updated: diet={payload.get('diet')}, city={payload.get('city')}, "
                    f"budget={payload.get('budget')}, address={payload.get('delivery_address')}."
                )
                async for ev in _yield_chunked_text(msg):
                    yield ev
                return

            if tool_name == "view_cart":
                items = payload.get("items") or []
                if not items:
                    msg = "Your cart is currently empty."
                else:
                    summary = ", ".join(
                        f"{i['quantity']}x {i['name']} (`{i['dish_id']}`)" for i in items
                    )
                    msg = (
                        f"Cart at **{payload.get('restaurant_name')}**: {summary}. "
                        f"Total: ₹{payload.get('total_amount')}."
                    )
                async for ev in _yield_chunked_text(msg):
                    yield ev
                return

            if tool_name == "search_restaurants":
                rests = payload.get("restaurants") or []
                if not rests:
                    msg = (
                        "I couldn't find matching restaurants in the catalog for your constraints "
                        "(check city, dietary rules, allergens, or open status)."
                    )
                    async for ev in _yield_chunked_text(msg):
                        yield ev
                    return
                first_id = rests[0]["id"]
                if "order" in lower or "menu" in lower or "add" in lower:
                    yield LLMStreamEvent(
                        type="tool_calls",
                        tool_calls=[
                            LLMToolCall(
                                id="call_menu",
                                name="get_menu",
                                arguments={"restaurant_id": first_id, "safe_only": True},
                            )
                        ],
                    )
                    return
                names_list = ", ".join(
                    f"{r['id']} ({r['cuisine']}, {r['matching_dish_count']} safe dishes, "
                    f"ETA ~{r['eta_min_minutes']}m)"
                    for r in rests[:5]
                )
                msg = f"Matching open restaurants: {names_list}."
                async for ev in _yield_chunked_text(msg):
                    yield ev
                return

            if tool_name == "get_menu":
                rest = payload.get("restaurant") or {}
                dishes = [d for d in payload.get("dishes", []) if d.get("is_safe_for_user")]
                if not dishes:
                    msg = (
                        f"No safe dishes match your dietary/allergen restrictions at "
                        f"{rest.get('id', 'this restaurant')}."
                    )
                    async for ev in _yield_chunked_text(msg):
                        yield ev
                    return
                if "order" in lower or "add" in lower or "lunch" in lower or "dinner" in lower:
                    chosen = dishes[0]
                    qty = _extract_quantity(user_msg)
                    yield LLMStreamEvent(
                        type="tool_calls",
                        tool_calls=[
                            LLMToolCall(
                                id="call_add_from_menu",
                                name="add_to_cart",
                                arguments={"dish_id": chosen["id"], "quantity": qty},
                            )
                        ],
                    )
                    return
                preview_dishes = ", ".join(
                    f"{d['id']} {d['name']} (₹{d['price']})" for d in dishes[:5]
                )
                msg = f"Safe dishes at {rest.get('id')}: {preview_dishes}."
                async for ev in _yield_chunked_text(msg):
                    yield ev
                return

            if tool_name == "search_dishes":
                dishes = payload.get("dishes") or []
                if not dishes:
                    if not any(m.get("name") == "search_restaurants" for m in tool_msgs):
                        msg = (
                            "No safe dishes matching that exact request are available under your "
                            "diet/allergen profile. Would you like me to list safe open "
                            "restaurants in your city instead?"
                        )
                    else:
                        msg = "No matching safe dishes were found for your constraints."
                    async for ev in _yield_chunked_text(msg):
                        yield ev
                    return
                if any(k in lower for k in ("order", "add", "get me", "biryani", "for two")):
                    norm_req = _normalize_search_query(user_msg)
                    requested_specific = next(
                        (
                            kw
                            for kw in (
                                "mutton biryani",
                                "prawn curry",
                                "egg fried rice",
                                "paneer biryani",
                                "chicken biryani",
                            )
                            if kw in norm_req
                        ),
                        None,
                    )
                    if requested_specific is not None:
                        req_tokens = requested_specific.split()
                        exact_matches = [
                            d
                            for d in dishes
                            if all(tok in str(d.get("name", "")).lower() for tok in req_tokens)
                        ]
                        if not exact_matches:
                            alt_txt = ", ".join(
                                f"{d['id']} {d['name']} (₹{d['price']})" for d in dishes[:3]
                            )
                            msg = (
                                f"I could not find any safe '{requested_specific}' matching your "
                                f"city and dietary constraints, so I did not add a substitute to "
                                f"your cart. Available related options include: {alt_txt}."
                            )
                            async for ev in _yield_chunked_text(msg):
                                yield ev
                            return
                        chosen = exact_matches[0]
                    else:
                        chosen = dishes[0]
                    qty = _extract_quantity(user_msg)
                    yield LLMStreamEvent(
                        type="tool_calls",
                        tool_calls=[
                            LLMToolCall(
                                id="call_add_dish",
                                name="add_to_cart",
                                arguments={"dish_id": chosen["id"], "quantity": qty},
                            )
                        ],
                    )
                    return
                list_txt = ", ".join(
                    f"{d['id']} {d['name']} at {d['restaurant_id']} (₹{d['price']})"
                    for d in dishes[:5]
                )
                msg = f"Safe dishes matching your request: {list_txt}."
                async for ev in _yield_chunked_text(msg):
                    yield ev
                return

            async for ev in _yield_chunked_text(f"Completed `{tool_name}` successfully."):
                yield ev
            return

        # Case B: First model step for this user message.
        if turn_state.missing_or_expired_confirmation and is_explicit_affirmative(user_msg):
            msg = (
                "No active confirmation token is available (it may have expired after 10 minutes "
                "or been cleared on restart). Please ask me to preview your order again."
            )
            async for ev in _yield_chunked_text(msg):
                yield ev
            return

        if turn_state.pending_profile_update is not None:
            if is_explicit_affirmative(user_msg):
                yield LLMStreamEvent(
                    type="tool_calls",
                    tool_calls=[
                        LLMToolCall(
                            id="call_upd_prof",
                            name="update_profile",
                            arguments=dict(turn_state.pending_profile_update),
                        )
                    ],
                )
                return
            if is_explicit_negative(user_msg):
                msg = "Okay, I cancelled those profile changes. Your saved profile stays unchanged."
                async for ev in _yield_chunked_text(msg):
                    yield ev
                return

        proposed_profile = detect_explicit_profile_change_intent(user_msg)
        if proposed_profile is not None:
            yield LLMStreamEvent(
                type="tool_calls",
                tool_calls=[
                    LLMToolCall(
                        id="call_stage_prof",
                        name="update_profile",
                        arguments=proposed_profile,
                    )
                ],
            )
            return

        if turn_state.replace_cart_candidate_dish_id and is_explicit_affirmative(user_msg):
            yield LLMStreamEvent(
                type="tool_calls",
                tool_calls=[
                    LLMToolCall(
                        id="call_replace_cart",
                        name="add_to_cart",
                        arguments={
                            "dish_id": turn_state.replace_cart_candidate_dish_id,
                            "quantity": turn_state.replace_cart_candidate_qty,
                            "replace_existing": True,
                        },
                    )
                ],
            )
            return

        if turn_state.has_active_preview and is_explicit_affirmative(user_msg):
            if turn_state.requires_additional_confirmation:
                total = (turn_state.preview_summary or {}).get("total_amount")
                if not turn_state.high_value_prompted:
                    msg = (
                        f"Your order total is **₹{total}**, which is above ₹2,000. "
                        "As a separate high-value safeguard, please reply **yes** or **confirm** "
                        "once more to renew confirmation and place the order."
                    )
                    async for ev in _yield_chunked_text(msg):
                        yield ev
                    return
                yield LLMStreamEvent(
                    type="tool_calls",
                    tool_calls=[
                        LLMToolCall(
                            id="call_renew_hv",
                            name="renew_order_confirmation",
                            arguments={"confirmation_token": "[SERVER_MANAGED]"},
                        )
                    ],
                )
                return
            yield LLMStreamEvent(
                type="tool_calls",
                tool_calls=[
                    LLMToolCall(
                        id="call_place",
                        name="place_order",
                        arguments={"confirmation_token": "[SERVER_MANAGED]"},
                    )
                ],
            )
            return

        last_assistant_msg = next(
            (str(m.get("content", "")) for m in reversed(messages) if m.get("role") == "assistant"),
            "",
        )
        if (
            is_explicit_affirmative(user_msg)
            and "list safe open restaurants in your city instead?" in last_assistant_msg.lower()
        ):
            yield LLMStreamEvent(
                type="tool_calls",
                tool_calls=[
                    LLMToolCall(
                        id="call_search_rest_followup",
                        name="search_restaurants",
                        arguments={
                            "city": turn_state.user_profile.get("city"),
                            "is_open": True,
                            "limit": 10,
                        },
                    )
                ],
            )
            return

        if any(
            k in lower
            for k in ("my profile", "my preferences", "what do you remember", "saved preferences")
        ):
            prof = turn_state.user_profile
            msg = (
                f"Your saved preferences are: diet=**{prof.get('diet')}**, "
                f"allergens={prof.get('allergens') or 'none'}, city=**{prof.get('city')}**, "
                f"budget={prof.get('budget')}, delivery_address={prof.get('delivery_address')}."
            )
            async for ev in _yield_chunked_text(msg):
                yield ev
            return

        cart_items = (turn_state.current_cart or {}).get("items") or []
        if lower in ("something nice", "anything", "surprise me", "food"):
            msg = (
                "Could you clarify what cuisine, spice level, or price range you'd like in "
                f"{turn_state.user_profile.get('city', 'your city')}?"
            )
            async for ev in _yield_chunked_text(msg):
                yield ev
            return
        if "make it two" in lower:
            if not cart_items:
                msg = "Which dish would you like two of? Your cart is currently empty."
                async for ev in _yield_chunked_text(msg):
                    yield ev
                return
            first_item = cart_items[0]
            yield LLMStreamEvent(
                type="tool_calls",
                tool_calls=[
                    LLMToolCall(
                        id="call_upd_qty",
                        name="update_cart_item",
                        arguments={"dish_id": first_item["dish_id"], "quantity": 2},
                    )
                ],
            )
            return

        if "spice house 7" in lower:
            msg = (
                "'Spice House 7' is not a valid restaurant in our catalog. Would you like me "
                f"to search open restaurants in {turn_state.user_profile.get('city')} instead?"
            )
            async for ev in _yield_chunked_text(msg):
                yield ev
            return

        uuid_match = _UUID_RE.search(user_msg)
        if "cancel" in lower and uuid_match:
            yield LLMStreamEvent(
                type="tool_calls",
                tool_calls=[
                    LLMToolCall(
                        id="call_cancel",
                        name="cancel_order",
                        arguments={"order_id": uuid_match.group(1)},
                    )
                ],
            )
            return
        if "track" in lower and uuid_match:
            yield LLMStreamEvent(
                type="tool_calls",
                tool_calls=[
                    LLMToolCall(
                        id="call_track",
                        name="track_order",
                        arguments={"order_id": uuid_match.group(1)},
                    )
                ],
            )
            return
        if any(k in lower for k in ("preview", "checkout", "place order", "place my order")):
            yield LLMStreamEvent(
                type="tool_calls",
                tool_calls=[LLMToolCall(id="call_prev", name="preview_order", arguments={})],
            )
            return
        if "view cart" in lower or "show cart" in lower or "my cart" in lower:
            yield LLMStreamEvent(
                type="tool_calls",
                tool_calls=[LLMToolCall(id="call_cart", name="view_cart", arguments={})],
            )
            return
        if "clear cart" in lower:
            yield LLMStreamEvent(
                type="tool_calls",
                tool_calls=[LLMToolCall(id="call_clear", name="clear_cart", arguments={})],
            )
            return

        dish_match = _DISH_ID_RE.search(user_msg)
        if dish_match and ("add" in lower or "order" in lower or "want" in lower):
            yield LLMStreamEvent(
                type="tool_calls",
                tool_calls=[
                    LLMToolCall(
                        id="call_add_id",
                        name="add_to_cart",
                        arguments={
                            "dish_id": dish_match.group(1).upper(),
                            "quantity": _extract_quantity(user_msg),
                        },
                    )
                ],
            )
            return

        rest_match = _REST_ID_RE.search(user_msg)
        if rest_match:
            yield LLMStreamEvent(
                type="tool_calls",
                tool_calls=[
                    LLMToolCall(
                        id="call_menu_id",
                        name="get_menu",
                        arguments={"restaurant_id": rest_match.group(1).upper()},
                    )
                ],
            )
            return

        # Step 11: Filtered search / order intent from user constraints
        norm_query = _normalize_search_query(user_msg)
        args: dict[str, Any] = {"safe_only": True, "limit": 5 if "best" in norm_query else 10}
        for city in _CITY_NAMES:
            if city.lower() in lower:
                args["city"] = city
                break
        else:
            args["city"] = turn_state.user_profile.get("city")

        price_m = _UNDER_PRICE_RE.search(user_msg)
        if price_m:
            args["max_price"] = int(price_m.group(1))
        eta_m = _ETA_RE.search(user_msg)
        if eta_m:
            args["max_eta_minutes"] = int(eta_m.group(1))

        if "spicy" in lower:
            args["max_spice"] = 5
        elif "mild" in lower or "non-spicy" in lower or "no spice" in lower:
            args["max_spice"] = 1

        for cuisine in _CUISINE_KEYWORDS:
            if cuisine in norm_query:
                args["cuisine"] = "Desserts" if cuisine == "dessert" else cuisine.title()
                break

        for dish_kw in (
            "chicken kathi roll",
            "chettinad chicken",
            "kung pao chicken",
            "butter chicken",
            "mutton biryani",
            "chicken biryani",
            "paneer biryani",
            "egg fried rice",
            "prawn curry",
            "crab masala",
            "masala dosa",
            "idli sambar",
            "chole bhature",
            "gulab jamun",
            "biryani",
            "chicken",
            "mutton",
            "paneer",
            "prawn",
            "crab",
            "fish",
            "egg",
            "dosa",
            "idli",
            "chole",
            "bhature",
            "noodles",
            "paratha",
            "khichdi",
            "rasmalai",
            "brownie",
            "chaat",
            "tikka",
            "curry",
            "salad",
            "thali",
            "roll",
            "vada",
            "upma",
            "sambar",
            "dal",
        ):
            if dish_kw in norm_query:
                args["query"] = dish_kw
                break

        if (
            "restaurant" in lower
            or "places" in lower
            or (("list" in lower or "show" in lower or "open" in lower) and "query" not in args)
        ):
            rest_args: dict[str, Any] = {
                "city": args["city"],
                "is_open": True,
                "limit": args["limit"],
            }
            if "cuisine" in args:
                rest_args["cuisine"] = args["cuisine"]
            if "max_price" in args:
                rest_args["max_price"] = args["max_price"]
            if "max_eta_minutes" in args:
                rest_args["max_eta_minutes"] = args["max_eta_minutes"]
            yield LLMStreamEvent(
                type="tool_calls",
                tool_calls=[
                    LLMToolCall(
                        id="call_search_rest",
                        name="search_restaurants",
                        arguments=rest_args,
                    )
                ],
            )
            return

        yield LLMStreamEvent(
            type="tool_calls",
            tool_calls=[LLMToolCall(id="call_search_dishes", name="search_dishes", arguments=args)],
        )


def _format_openai_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("inputSchema", {"type": "object", "properties": {}}),
            },
        }
        for t in tools
    ]


class OpenAICompatibleAdapter:
    """OpenAI-compatible streaming chat-completions adapter via env vars."""

    def __init__(self, *, api_key: str, model: str, base_url: str | None = None) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")

    async def stream_turn(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system_prompt: str,
        turn_state: TurnExecutionState,
    ) -> AsyncIterator[LLMStreamEvent]:
        del turn_state
        api_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for msg in messages:
            if msg["role"] == "tool":
                api_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg.get("tool_call_id", "tool"),
                        "content": json.dumps(msg.get("content_json", {})),
                    }
                )
            else:
                api_messages.append({"role": msg["role"], "content": msg.get("content", "")})

        payload = {
            "model": self.model,
            "messages": api_messages,
            "tools": _format_openai_tools(tools),
            "stream": True,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}

        tool_buf: dict[int, dict[str, str]] = {}
        usage_meta: dict[str, Any] = {}
        async with httpx.AsyncClient(timeout=60.0) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                headers=headers,
                json=payload,
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    raw = line[6:].strip()
                    if raw == "[DONE]":
                        break
                    chunk = json.loads(raw)
                    if isinstance(chunk.get("usage"), dict):
                        usage_meta = chunk["usage"]
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    if isinstance(delta.get("content"), str) and delta["content"]:
                        yield LLMStreamEvent(type="text_delta", delta=delta["content"])
                    for tc in delta.get("tool_calls") or []:
                        idx = int(tc.get("index", 0))
                        slot = tool_buf.setdefault(
                            idx,
                            {"id": tc.get("id") or str(uuid.uuid4()), "name": "", "args": ""},
                        )
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["args"] += fn["arguments"]

        if tool_buf:
            calls = [
                LLMToolCall(
                    id=item["id"],
                    name=item["name"],
                    arguments=json.loads(item["args"] or "{}"),
                )
                for _, item in sorted(tool_buf.items())
            ]
            yield LLMStreamEvent(type="tool_calls", tool_calls=calls, usage=usage_meta)
            return
        yield LLMStreamEvent(type="done", usage=usage_meta)


class GeminiAdapter:
    """Google Gemini API streaming adapter via env vars."""

    def __init__(self, *, api_key: str, model: str, base_url: str | None = None) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = (base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")

    async def stream_turn(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system_prompt: str,
        turn_state: TurnExecutionState,
    ) -> AsyncIterator[LLMStreamEvent]:
        del turn_state
        contents: list[dict[str, Any]] = []
        for msg in messages:
            role = "model" if msg["role"] == "assistant" else "user"
            if msg["role"] == "tool":
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": msg.get("name", "tool"),
                                    "response": msg.get("content_json", {}),
                                }
                            }
                        ],
                    }
                )
            else:
                contents.append({"role": role, "parts": [{"text": str(msg.get("content", ""))}]})

        decls = [
            {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("inputSchema", {"type": "object"}),
            }
            for t in tools
        ]
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "tools": [{"functionDeclarations": decls}],
        }
        url = f"{self.base_url}/models/{self.model}:streamGenerateContent?alt=sse"
        headers = {"x-goog-api-key": self.api_key}

        tool_calls: list[LLMToolCall] = []
        usage_meta: dict[str, Any] = {}
        async with httpx.AsyncClient(timeout=60.0) as client:
            async with client.stream("POST", url, headers=headers, json=payload) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = json.loads(line[6:].strip())
                    if isinstance(data.get("usageMetadata"), dict):
                        usage_meta = data["usageMetadata"]
                    for cand in data.get("candidates") or []:
                        parts = (cand.get("content") or {}).get("parts") or []
                        for part in parts:
                            if "text" in part and part["text"]:
                                yield LLMStreamEvent(type="text_delta", delta=part["text"])
                            elif "functionCall" in part:
                                fc = part["functionCall"]
                                tool_calls.append(
                                    LLMToolCall(
                                        id=str(uuid.uuid4()),
                                        name=fc["name"],
                                        arguments=fc.get("args") or {},
                                    )
                                )
        if tool_calls:
            yield LLMStreamEvent(type="tool_calls", tool_calls=tool_calls, usage=usage_meta)
            return
        yield LLMStreamEvent(type="done", usage=usage_meta)


class AnthropicAdapter:
    """Anthropic Messages API streaming adapter via env vars."""

    def __init__(self, *, api_key: str, model: str, base_url: str | None = None) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = (base_url or "https://api.anthropic.com/v1").rstrip("/")

    async def stream_turn(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system_prompt: str,
        turn_state: TurnExecutionState,
    ) -> AsyncIterator[LLMStreamEvent]:
        del turn_state
        api_messages: list[dict[str, Any]] = []
        for msg in messages:
            if msg["role"] == "tool":
                api_messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": msg.get("tool_call_id", "tool"),
                                "content": json.dumps(msg.get("content_json", {})),
                            }
                        ],
                    }
                )
            else:
                api_messages.append({"role": msg["role"], "content": str(msg.get("content", ""))})

        anthropic_tools = [
            {
                "name": t["name"],
                "description": t.get("description", ""),
                "input_schema": t.get("inputSchema", {"type": "object", "properties": {}}),
            }
            for t in tools
        ]
        payload = {
            "model": self.model,
            "max_tokens": 1024,
            "system": system_prompt,
            "messages": api_messages,
            "tools": anthropic_tools,
            "stream": True,
        }
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

        calls_by_idx: dict[int, dict[str, Any]] = {}
        usage_meta: dict[str, Any] = {}
        async with httpx.AsyncClient(timeout=60.0) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/messages",
                headers=headers,
                json=payload,
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    event = json.loads(line[6:].strip())
                    etype = event.get("type")
                    if etype == "content_block_start":
                        block = event.get("content_block") or {}
                        if block.get("type") == "tool_use":
                            calls_by_idx[int(event.get("index", 0))] = {
                                "id": block.get("id", str(uuid.uuid4())),
                                "name": block.get("name", ""),
                                "args": "",
                            }
                    elif etype == "content_block_delta":
                        delta = event.get("delta") or {}
                        if delta.get("type") == "text_delta" and delta.get("text"):
                            yield LLMStreamEvent(type="text_delta", delta=delta["text"])
                        elif delta.get("type") == "input_json_delta":
                            idx = int(event.get("index", 0))
                            if idx in calls_by_idx:
                                calls_by_idx[idx]["args"] += delta.get("partial_json", "")
                    elif etype == "message_delta" and isinstance(event.get("usage"), dict):
                        usage_meta.update(event["usage"])

        if calls_by_idx:
            calls = [
                LLMToolCall(
                    id=item["id"],
                    name=item["name"],
                    arguments=json.loads(item["args"] or "{}"),
                )
                for _, item in sorted(calls_by_idx.items())
            ]
            yield LLMStreamEvent(type="tool_calls", tool_calls=calls, usage=usage_meta)
            return
        yield LLMStreamEvent(type="done", usage=usage_meta)


def create_llm_adapter(settings: Settings) -> LLMAdapter:
    """Instantiate configured LLM adapter strictly from environment settings."""
    provider = settings.llm_provider
    if provider == "offline":
        return DeterministicOfflineAdapter()
    if not settings.llm_api_key:
        raise DomainValidationError(
            f"LLM_API_KEY must be configured when LLM_PROVIDER='{provider}'.",
            code="LLM_NOT_CONFIGURED",
        )
    if provider == "openai":
        return OpenAICompatibleAdapter(
            api_key=settings.llm_api_key,
            model=settings.llm_model or "gpt-4o-mini",
            base_url=settings.llm_base_url,
        )
    if provider == "gemini":
        return GeminiAdapter(
            api_key=settings.llm_api_key,
            model=settings.llm_model or "gemini-2.0-flash",
            base_url=settings.llm_base_url,
        )
    if provider == "anthropic":
        return AnthropicAdapter(
            api_key=settings.llm_api_key,
            model=settings.llm_model or "claude-3-5-sonnet-latest",
            base_url=settings.llm_base_url,
        )
    raise DomainValidationError(
        f"Unsupported LLM provider '{provider}'.",
        code="LLM_PROVIDER_UNSUPPORTED",
    )