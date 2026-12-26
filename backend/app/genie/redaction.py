"""Secret redaction for LLM context, SSE events, tool traces, chat history, and logs."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import Any

REDACTED_VALUE = "[REDACTED]"
SERVER_MANAGED_MARKER = "[SERVER_MANAGED]"

_SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "password",
        "password_hash",
        "token",
        "access_token",
        "refresh_token",
        "bearer_token",
        "authorization",
        "api_key",
        "llm_api_key",
        "jwt_secret_key",
        "secret",
        "client_secret",
        "confirmation_token",
        "renewed_confirmation_token",
        "preview_token",
        "renewed_token",
    }
)

_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}")
_API_KEY_RE = re.compile(
    r"\b(?:sk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,})\b"
)
_KV_SECRET_RE = re.compile(
    r"(?i)\b(password|api_key|llm_api_key|jwt_secret_key|confirmation_token|"
    r"renewed_confirmation_token|access_token)\s*[:=]\s*['\"]?([^\s,'\"}{]+)['\"]?"
)


def redact_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Scrub passwords, Bearer tokens, JWTs, API keys, and confirmation tokens from text."""
    if not text:
        return text

    sanitized = text
    for secret in extra_secrets:
        if secret and len(secret) >= 6:
            sanitized = sanitized.replace(secret, REDACTED_VALUE)

    sanitized = _BEARER_RE.sub(f"Bearer {REDACTED_VALUE}", sanitized)
    sanitized = _JWT_RE.sub("[REDACTED_JWT]", sanitized)
    sanitized = _API_KEY_RE.sub("[REDACTED_API_KEY]", sanitized)
    sanitized = _KV_SECRET_RE.sub(
        lambda match: f"{match.group(1)}={REDACTED_VALUE}",
        sanitized,
    )
    return sanitized


def redact_value(
    value: Any,
    extra_secrets: Iterable[str] = (),
    *,
    preserve_server_managed_marker: bool = True,
) -> Any:
    """Recursively redact secret keys and token substrings inside JSON-serializable structures."""
    extra_tuple = tuple(s for s in extra_secrets if s and len(s) >= 6)

    if isinstance(value, str):
        if preserve_server_managed_marker and value == SERVER_MANAGED_MARKER:
            return value
        return redact_secrets(value, extra_tuple)

    if isinstance(value, dict):
        redacted_dict: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            if key_str.lower() in _SENSITIVE_KEYS:
                if preserve_server_managed_marker and item == SERVER_MANAGED_MARKER:
                    redacted_dict[key_str] = SERVER_MANAGED_MARKER
                elif key_str.lower() in ("confirmation_token", "renewed_confirmation_token"):
                    redacted_dict[key_str] = SERVER_MANAGED_MARKER if item else None
                else:
                    redacted_dict[key_str] = REDACTED_VALUE if item is not None else None
            else:
                redacted_dict[key_str] = redact_value(
                    item,
                    extra_tuple,
                    preserve_server_managed_marker=preserve_server_managed_marker,
                )
        return redacted_dict

    if isinstance(value, list):
        return [
            redact_value(
                elem,
                extra_tuple,
                preserve_server_managed_marker=preserve_server_managed_marker,
            )
            for elem in value
        ]

    if isinstance(value, tuple):
        return [
            redact_value(
                elem,
                extra_tuple,
                preserve_server_managed_marker=preserve_server_managed_marker,
            )
            for elem in value
        ]

    return value


class SecretRedactingFilter(logging.Filter):
    """Logging filter scrubbing secrets from formatted messages and args."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            cleaned = redact_secrets(rendered)
            if cleaned != rendered:
                record.msg = cleaned
                record.args = ()
        except Exception:
            pass
        return True
