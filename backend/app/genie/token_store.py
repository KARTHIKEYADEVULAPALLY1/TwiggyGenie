"""Process-wide server-side GenieTokenStore keyed strictly by (user_id, session_id)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class StoredTokenState:
    """Server-only protected confirmation token & pending confirmation state for one session."""

    user_id: uuid.UUID
    session_id: uuid.UUID
    preview_token: str | None = None
    preview_expires_at: datetime | None = None
    renewed_token: str | None = None
    renewed_expires_at: datetime | None = None
    total_amount: int | None = None
    requires_additional_confirmation: bool = False
    preview_summary: dict[str, Any] | None = None
    preview_approved: bool = False
    high_value_prompted: bool = False
    high_value_approved: bool = False
    pending_profile_update: dict[str, Any] | None = None
    pending_cart_replace: dict[str, Any] | None = None
    known_raw_tokens: set[str] = field(default_factory=set)

    def has_active_preview(self, now: datetime) -> bool:
        return (
            self.preview_token is not None
            and self.preview_expires_at is not None
            and self.preview_expires_at > now
        )

    def has_active_renewed(self, now: datetime) -> bool:
        return (
            self.has_active_preview(now)
            and self.renewed_token is not None
            and self.renewed_expires_at is not None
            and self.renewed_expires_at > now
        )


class GenieTokenStore:
    """Process-wide server-side state manager for Genie raw confirmation tokens.

    Design invariants (ARCHITECTURE.md §8):
    - Single process-wide instance for single-worker (``--workers 1``) MVP.
    - Strictly keyed by ``(user_id, session_id)`` so users can never access each other's tokens.
    - Serializes concurrent requests for the same ``(user_id, session_id)`` via ``asyncio.Lock``.
    - Never exposes raw tokens to the LLM, browser SSE streams, chat history, traces, or logs.
    - Immediately purges both preview and renewed tokens when the preview confirmation expires.
    - Never reconstructs or guesses tokens if missing, expired, or lost on backend restart.
    """

    def __init__(self) -> None:
        self._entries: dict[tuple[uuid.UUID, uuid.UUID], StoredTokenState] = {}
        self._locks: dict[tuple[uuid.UUID, uuid.UUID], asyncio.Lock] = {}

    @asynccontextmanager
    async def acquire_session_lock(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
    ) -> AsyncIterator[None]:
        """Serialize concurrent Genie operations for the same ``(user_id, session_id)``."""
        key = (user_id, session_id)
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        async with lock:
            yield

    def _purge_if_preview_expired(
        self,
        key: tuple[uuid.UUID, uuid.UUID],
        *,
        now: datetime,
    ) -> StoredTokenState | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        if entry.preview_expires_at is not None and entry.preview_expires_at <= now:
            # Preview expired: purge BOTH preview and renewed tokens immediately.
            entry.preview_token = None
            entry.preview_expires_at = None
            entry.renewed_token = None
            entry.renewed_expires_at = None
            entry.total_amount = None
            entry.requires_additional_confirmation = False
            entry.preview_summary = None
            entry.preview_approved = False
            entry.high_value_prompted = False
            entry.high_value_approved = False
            if entry.pending_profile_update is None and entry.pending_cart_replace is None:
                self._entries.pop(key, None)
                return None
        return entry

    def get_state(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        now: datetime | None = None,
    ) -> StoredTokenState | None:
        """Return active state for ``(user_id, session_id)``, purging expired preview state."""
        current_now = now or datetime.now(UTC)
        return self._purge_if_preview_expired((user_id, session_id), now=current_now)

    def save_preview(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        preview_token: str,
        expires_at: datetime,
        total_amount: int,
        requires_additional_confirmation: bool,
        summary: dict[str, Any],
    ) -> StoredTokenState:
        """Store a newly issued ``PREVIEW`` confirmation token in protected server memory."""
        key = (user_id, session_id)
        entry = self._entries.get(key)
        if entry is None:
            entry = StoredTokenState(user_id=user_id, session_id=session_id)
            self._entries[key] = entry

        entry.preview_token = preview_token
        entry.preview_expires_at = expires_at
        entry.renewed_token = None
        entry.renewed_expires_at = None
        entry.total_amount = total_amount
        entry.requires_additional_confirmation = requires_additional_confirmation
        entry.preview_summary = summary
        entry.preview_approved = False
        entry.high_value_prompted = False
        entry.high_value_approved = False
        entry.known_raw_tokens.add(preview_token)
        return entry

    def save_renewed(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        renewed_token: str,
        expires_at: datetime,
        now: datetime | None = None,
    ) -> StoredTokenState | None:
        """Attach a ``RENEWED_HIGH_VALUE`` token only if an active preview still exists."""
        current_now = now or datetime.now(UTC)
        entry = self._purge_if_preview_expired((user_id, session_id), now=current_now)
        if entry is None or not entry.has_active_preview(current_now):
            return None
        entry.renewed_token = renewed_token
        entry.renewed_expires_at = expires_at
        entry.known_raw_tokens.add(renewed_token)
        return entry

    def mark_preview_approved(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        now: datetime | None = None,
    ) -> StoredTokenState | None:
        current_now = now or datetime.now(UTC)
        entry = self._purge_if_preview_expired((user_id, session_id), now=current_now)
        if entry is None or not entry.has_active_preview(current_now):
            return None
        entry.preview_approved = True
        return entry

    def mark_high_value_prompted(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        now: datetime | None = None,
    ) -> StoredTokenState | None:
        current_now = now or datetime.now(UTC)
        entry = self._purge_if_preview_expired((user_id, session_id), now=current_now)
        if entry is None or not entry.has_active_preview(current_now):
            return None
        entry.high_value_prompted = True
        return entry

    def mark_high_value_approved(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        now: datetime | None = None,
    ) -> StoredTokenState | None:
        current_now = now or datetime.now(UTC)
        entry = self._purge_if_preview_expired((user_id, session_id), now=current_now)
        if entry is None or not entry.has_active_preview(current_now):
            return None
        entry.high_value_approved = True
        return entry

    def clear_tokens(self, user_id: uuid.UUID, session_id: uuid.UUID) -> None:
        """Clear preview and renewed tokens after order placement or cart/profile mutation."""
        key = (user_id, session_id)
        entry = self._entries.get(key)
        if entry is None:
            return
        entry.preview_token = None
        entry.preview_expires_at = None
        entry.renewed_token = None
        entry.renewed_expires_at = None
        entry.total_amount = None
        entry.requires_additional_confirmation = False
        entry.preview_summary = None
        entry.preview_approved = False
        entry.high_value_prompted = False
        entry.high_value_approved = False
        if entry.pending_profile_update is None and entry.pending_cart_replace is None:
            self._entries.pop(key, None)

    def invalidate_all_for_user(self, user_id: uuid.UUID) -> None:
        """Invalidate confirmation state across all active sessions belonging to ``user_id``."""
        for key_uid, key_sid in list(self._entries.keys()):
            if key_uid == user_id:
                self.clear_tokens(key_uid, key_sid)

    def set_pending_profile_update(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        proposed_changes: dict[str, Any],
    ) -> None:
        key = (user_id, session_id)
        entry = self._entries.get(key)
        if entry is None:
            entry = StoredTokenState(user_id=user_id, session_id=session_id)
            self._entries[key] = entry
        entry.pending_profile_update = dict(proposed_changes)

    def get_pending_profile_update(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
    ) -> dict[str, Any] | None:
        entry = self._entries.get((user_id, session_id))
        if entry is None or entry.pending_profile_update is None:
            return None
        return dict(entry.pending_profile_update)

    def clear_pending_profile_update(self, user_id: uuid.UUID, session_id: uuid.UUID) -> None:
        key = (user_id, session_id)
        entry = self._entries.get(key)
        if entry is None:
            return
        entry.pending_profile_update = None
        if entry.preview_token is None and entry.pending_cart_replace is None:
            self._entries.pop(key, None)

    def set_pending_cart_replace(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        candidate: dict[str, Any],
    ) -> None:
        key = (user_id, session_id)
        entry = self._entries.get(key)
        if entry is None:
            entry = StoredTokenState(user_id=user_id, session_id=session_id)
            self._entries[key] = entry
        entry.pending_cart_replace = dict(candidate)

    def get_pending_cart_replace(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
    ) -> dict[str, Any] | None:
        entry = self._entries.get((user_id, session_id))
        if entry is None or entry.pending_cart_replace is None:
            return None
        return dict(entry.pending_cart_replace)

    def clear_pending_cart_replace(self, user_id: uuid.UUID, session_id: uuid.UUID) -> None:
        key = (user_id, session_id)
        entry = self._entries.get(key)
        if entry is None:
            return
        entry.pending_cart_replace = None
        if entry.preview_token is None and entry.pending_profile_update is None:
            self._entries.pop(key, None)

    def known_secrets(self, user_id: uuid.UUID, session_id: uuid.UUID) -> tuple[str, ...]:
        """Return any raw confirmation tokens ever tracked in this session for redaction."""
        entry = self._entries.get((user_id, session_id))
        if entry is None:
            return ()
        return tuple(entry.known_raw_tokens)

    def purge_expired(self, *, now: datetime | None = None) -> int:
        """Purge all expired session token states; returns count of purged entries."""
        current_now = now or datetime.now(UTC)
        purged = 0
        for key in list(self._entries.keys()):
            before = self._entries.get(key)
            had_preview = before is not None and before.preview_token is not None
            after = self._purge_if_preview_expired(key, now=current_now)
            if had_preview and (after is None or after.preview_token is None):
                purged += 1
        return purged
