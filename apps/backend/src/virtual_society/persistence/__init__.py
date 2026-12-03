"""Persistence protocols and SQLite-backed repository."""

from virtual_society.persistence.repository import (
    DEFAULT_DB_PATH,
    CheckpointResponder,
    DiscussionAccessDeniedError,
    DiscussionExecutionState,
    DiscussionMessageRecord,
    DiscussionNotFoundError,
    DiscussionRecord,
    DiscussionSummary,
    ModelUsageRecord,
    PersistedSSEEvent,
    SocietyRepository,
    SQLiteSocietyRepository,
    resolve_db_path,
)

__all__ = [
    "DEFAULT_DB_PATH",
    "CheckpointResponder",
    "DiscussionAccessDeniedError",
    "DiscussionExecutionState",
    "DiscussionMessageRecord",
    "DiscussionNotFoundError",
    "DiscussionRecord",
    "DiscussionSummary",
    "ModelUsageRecord",
    "PersistedSSEEvent",
    "SQLiteSocietyRepository",
    "SocietyRepository",
    "resolve_db_path",
]
