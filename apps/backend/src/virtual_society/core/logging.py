"""Structured runtime logging with strict secret and prompt redaction."""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

_KNOWN_SECRET_ENV_NAMES: tuple[str, ...] = (
    "OPENROUTER_API_KEY",
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "VIRTUAL_SOCIETY_API_KEY",
)

_SECRET_VALUE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"AIza[0-9A-Za-z_-]{16,}"), "[REDACTED_KEY]"),
    (re.compile(r"gsk_[0-9A-Za-z_-]{12,}"), "[REDACTED_KEY]"),
    (re.compile(r"sk-or-[0-9A-Za-z_-]{10,}"), "[REDACTED_KEY]"),
    (re.compile(r"\bsk-[0-9A-Za-z_-]{12,}"), "[REDACTED_KEY]"),
    (re.compile(r"(?i)(bearer\s+)[0-9A-Za-z._-]+"), r"\1[REDACTED]"),
    (
        re.compile(r"(?i)([?&](?:key|api_key|token|access_token|secret)=)([^&\s]+)"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(
            r"(?i)\b((?:api_key|apikey|token|password|secret|x-viewer-id|viewer_id)"
            r"\s*[:=]\s*)([^\s,;'\"]+)"
        ),
        r"\1[REDACTED]",
    ),
)


def _collect_configured_secrets(extra_secrets: Sequence[str] = ()) -> list[str]:
    secrets: list[str] = []
    for name in _KNOWN_SECRET_ENV_NAMES:
        val = os.getenv(name)
        if val and val.strip():
            secrets.append(val.strip())
    for extra in extra_secrets:
        if extra and extra.strip():
            secrets.append(extra.strip())
    # Replace longest secrets first so prefix overlaps never leave fragments behind.
    return sorted(set(secrets), key=len, reverse=True)


def redact_sensitive_text(
    text: str,
    *,
    extra_secrets: Sequence[str] = (),
    max_length: int = 300,
) -> str:
    """Scrub API keys, bearer tokens, viewer IDs, and key query parameters from text."""
    sanitized = str(text)
    for secret in _collect_configured_secrets(extra_secrets):
        sanitized = sanitized.replace(secret, "[REDACTED_SECRET]")
    for pattern, replacement in _SECRET_VALUE_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    sanitized = " ".join(sanitized.split())
    if len(sanitized) > max_length:
        return sanitized[: max_length - 3].rstrip() + "..."
    return sanitized


def classify_error_category(exc: BaseException | str) -> str:
    """Map an exception into a non-sensitive diagnostic error category."""
    if isinstance(exc, str):
        lowered = exc.lower()
        name = lowered
    else:
        name = type(exc).__name__.lower()
        lowered = str(exc).lower()

    if "paidendpoint" in name or "forbidden" in name:
        return "paid_forbidden"
    if "modelunavailable" in name:
        return "model_unavailable"
    if "timeout" in name or "timed out" in lowered:
        return "timeout"
    if "connect" in name or "unreachable" in lowered or "refused" in lowered:
        return "connection_error"
    if "httpstatuserror" in name or "http" in name:
        return "http_error"
    if "empty" in lowered:
        return "empty_output"
    if "json" in lowered or "valueerror" in name or "keyerror" in name:
        return "invalid_response"
    return "runtime_error"


def log_runtime_event(
    logger_name: str,
    event_type: str,
    *,
    level: int = logging.INFO,
    provider: str | None = None,
    model: str | None = None,
    discussion_id: str | None = None,
    phase: str | None = None,
    task_type: str | None = None,
    duration_ms: float | None = None,
    status: str | None = None,
    error_category: str | None = None,
    fallback_used: bool | None = None,
    visibility: str | None = None,
    message: str | None = None,
    extra_secrets: Sequence[str] = (),
) -> None:
    """Emit a single-line structured JSON runtime/inference event with zero secrets."""
    payload: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "event_type": event_type,
    }
    if provider is not None:
        payload["provider"] = provider
    if model is not None:
        payload["model"] = model
    if discussion_id is not None:
        payload["discussion_id"] = discussion_id
    if phase is not None:
        payload["phase"] = phase
    if task_type is not None:
        payload["task_type"] = task_type
    if duration_ms is not None:
        payload["duration_ms"] = round(float(duration_ms), 2)
    if status is not None:
        payload["status"] = status
    if error_category is not None:
        payload["error_category"] = error_category
    if fallback_used is not None:
        payload["fallback_used"] = bool(fallback_used)
    if visibility is not None:
        payload["visibility"] = visibility
    if message is not None:
        payload["message"] = redact_sensitive_text(message, extra_secrets=extra_secrets)

    logging.getLogger(logger_name).log(
        level,
        json.dumps(payload, separators=(",", ":"), sort_keys=True),
    )
