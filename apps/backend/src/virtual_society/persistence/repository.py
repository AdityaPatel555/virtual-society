"""SQLite-backed SocietyRepository matching the modular monolith storage contract."""

import json
import sqlite3
import statistics
import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from virtual_society.cognition.graph import author_id_for_handle
from virtual_society.cognition.memory import _MEMORY_NAMESPACE, ConsolidationOutput
from virtual_society.cognition.population import (
    INHABITANTS,
    INHABITANTS_BY_HANDLE,
    INHABITANTS_BY_ID,
    build_initial_cognitive_states,
)
from virtual_society.cognition.schemas import (
    BeliefRecord,
    ConversationScope,
    EmotionalState,
    EpisodicMemory,
    InhabitantCognitiveState,
    SemanticMemory,
    SocialRelationship,
)
from virtual_society.core.config import (
    DEFAULT_DB_PATH as DEFAULT_DB_PATH,
)
from virtual_society.core.config import (
    resolve_db_path as resolve_db_path,
)
from virtual_society.core.config import (
    validate_sqlite_db_path,
)

Visibility = Literal["public", "private"]
DiscussionStatus = Literal["running", "completed", "stopped", "paused_no_model", "failed"]
AuthorType = Literal["human", "inhabitant"]


def _iso_utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _parse_utc(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class DiscussionNotFoundError(LookupError):
    """Raised when a requested discussion ID does not exist."""


class DiscussionAccessDeniedError(PermissionError):
    """Raised when a caller is unauthorized to view or mutate a discussion."""


class InhabitantNotFoundError(LookupError):
    """Raised when a requested inhabitant handle does not exist."""


class _RepoSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DiscussionSummary(_RepoSchema):
    """Lightweight history entry for a creator's discussion list."""

    id: str
    question: str
    visibility: Visibility
    status: DiscussionStatus
    created_at: datetime
    updated_at: datetime
    comment_count: int = Field(default=0, ge=0)


def _default_event_type_for_phase(phase: str) -> str:
    if phase == "question":
        return "question"
    if phase == "initial":
        return "initial_opinion"
    if phase == "social":
        return "social_reply"
    if phase == "human":
        return "human_comment"
    return "discussion_message"


class DiscussionMessageRecord(_RepoSchema):
    """One persisted chronological message inside a discussion."""

    id: str
    discussion_id: str
    sequence_number: int = Field(ge=1)
    author_handle: str
    author_type: AuthorType
    content: str
    phase: str
    created_at: datetime
    author_id: str | None = None
    visibility: Visibility = "public"
    event_type: str = "discussion_message"
    reply_to_message_id: str | None = None
    thread_id: str | None = None
    addressed_agent_ids: list[str] = Field(default_factory=list)
    recipient_agent_ids: list[str] = Field(default_factory=list)
    conversation_scope: ConversationScope = "general_discussion"

    @property
    def message_id(self) -> str:
        return self.id


class CheckpointResponder(_RepoSchema):
    """One planned responder entry inside a persisted follow-up checkpoint."""

    handle: str
    is_mentioned: bool = False


class DiscussionExecutionState(_RepoSchema):
    """Minimal durable execution checkpoint for restart and retry recovery."""

    mode: Literal["full", "human_followup"]
    phase: Literal["initial", "social", "followup", "finalizing"]
    completed_initial_handles: list[str] = Field(default_factory=list)
    attempted_social_handles: list[str] = Field(default_factory=list)
    consecutive_silences: int = Field(default=0, ge=0)
    consolidated_for_wave: bool = False
    human_message_id: str | None = None
    target_thread_id: str | None = None
    reply_to_message_id: str | None = None
    conversation_scope: ConversationScope = "general_discussion"
    mentioned_handles: list[str] = Field(default_factory=list)
    responders: list[CheckpointResponder] = Field(default_factory=list)
    completed_followup_handles: list[str] = Field(default_factory=list)


class DiscussionRecord(_RepoSchema):
    """Full discussion metadata and chronological messages."""

    id: str
    creator_id: str
    question: str
    topic_key: str
    visibility: Visibility
    status: DiscussionStatus
    notice: str | None = None
    error: str | None = None
    participants: list[str] = Field(default_factory=list)
    execution_state: DiscussionExecutionState | None = None
    messages: list[DiscussionMessageRecord] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class PersistedSSEEvent(_RepoSchema):
    """One persisted SSE event row supporting ``Last-Event-ID`` replay."""

    seq: int = Field(ge=1)
    discussion_id: str
    event_type: str
    data: dict[str, Any]
    created_at: datetime


class ModelUsageRecord(_RepoSchema):
    """Zero-cost usage ledger row for an inference attempt."""

    id: str
    discussion_id: str
    agent_handle: str
    task_type: str
    provider: str
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    latency_ms: float = Field(ge=0.0)
    cost_usd: float = Field(default=0.0, ge=0.0, le=0.0)
    fallback_used: bool
    status: str
    created_at: datetime


class PublicBeliefSummary(_RepoSchema):
    topic_key: str
    stance: float
    certainty: float
    rationale: str
    source: Literal["baseline", "public_discussion"]
    evidence_count: int
    updated_at: datetime


class PublicOpinionEvolutionEntry(_RepoSchema):
    discussion_id: str | None = None
    topic_key: str
    previous_stance: float
    new_stance: float
    previous_certainty: float
    new_certainty: float
    stance_changed: bool
    explanation: str
    recorded_at: datetime


class PublicEpisodicMemorySummary(_RepoSchema):
    memory_id: str
    discussion_id: str
    discussion_question: str
    topic_key: str
    summary: str
    keywords: list[str]
    importance: float
    created_at: datetime


class PublicSemanticMemorySummary(_RepoSchema):
    semantic_id: str
    topic_key: str
    conclusion: str
    confidence: float
    supporting_episode_count: int
    importance: float
    updated_at: datetime


class PublicRelationshipSummary(_RepoSchema):
    target_handle: str
    familiarity: float
    trust: float
    respect: float
    affinity: float
    interaction_count: int
    last_interaction_at: datetime
    notes: list[str]


class PublicInhabitantState(_RepoSchema):
    handle: str
    display_name: str
    beliefs: list[PublicBeliefSummary]
    opinion_evolution: list[PublicOpinionEvolutionEntry]
    episodic_memories: list[PublicEpisodicMemorySummary]
    semantic_memories: list[PublicSemanticMemorySummary]
    relationships: list[PublicRelationshipSummary]


DatabaseHealthStatus = Literal["available", "read_only", "unavailable"]


class UsageProviderSummary(_RepoSchema):
    provider: str
    calls: int
    ok_calls: int
    error_calls: int
    avg_latency_ms: float | None = None
    max_latency_ms: float | None = None
    input_tokens: int
    output_tokens: int


class UsageDiagnosticsSummary(_RepoSchema):
    recent_window_limit: int
    total_calls: int
    ok_calls: int
    error_calls: int
    avg_latency_ms: float | None = None
    median_latency_ms: float | None = None
    max_latency_ms: float | None = None
    total_input_tokens: int
    total_output_tokens: int
    latest_recorded_at: datetime | None = None
    by_provider: list[UsageProviderSummary] = Field(default_factory=list)


class SocietyRepository(Protocol):
    """Backend storage interface mirroring ADR-0001 repository boundaries."""

    def create_discussion(
        self,
        *,
        discussion_id: str,
        creator_id: str,
        question: str,
        topic_key: str,
        visibility: Visibility,
        participants: Sequence[str],
        created_at: datetime,
        opening_message: DiscussionMessageRecord,
        execution_state: DiscussionExecutionState | None = None,
    ) -> DiscussionRecord: ...

    def list_discussions(self, *, viewer_id: str) -> list[DiscussionSummary]: ...

    def list_recent_public_discussions(
        self, *, viewer_id: str, limit: int = 5
    ) -> list[DiscussionSummary]: ...

    def get_discussion(self, discussion_id: str, *, viewer_id: str) -> DiscussionRecord: ...

    def discussion_exists(self, discussion_id: str) -> bool: ...

    def get_discussion_internal(self, discussion_id: str) -> DiscussionRecord: ...

    def authorize_write(self, discussion_id: str, *, viewer_id: str) -> DiscussionRecord: ...

    def delete_discussion(self, discussion_id: str, *, viewer_id: str) -> None: ...

    def append_message(
        self,
        *,
        discussion_id: str,
        message_id: str,
        author_handle: str,
        author_type: AuthorType,
        content: str,
        phase: str,
        created_at: datetime,
        author_id: str | None = None,
        visibility: Visibility | None = None,
        event_type: str | None = None,
        reply_to_message_id: str | None = None,
        thread_id: str | None = None,
        addressed_agent_ids: Sequence[str] = (),
        recipient_agent_ids: Sequence[str] = (),
        conversation_scope: ConversationScope = "general_discussion",
        execution_state: DiscussionExecutionState | None = None,
        update_execution_state: bool = False,
    ) -> DiscussionMessageRecord: ...

    def record_human_comment(
        self,
        *,
        discussion_id: str,
        message_id: str,
        content: str,
        created_at: datetime,
        author_id: str,
        visibility: Visibility,
        event_type: str,
        reply_to_message_id: str | None,
        thread_id: str,
        addressed_agent_ids: Sequence[str],
        recipient_agent_ids: Sequence[str],
        conversation_scope: ConversationScope,
        participants: Sequence[str],
        execution_state: DiscussionExecutionState,
    ) -> DiscussionMessageRecord: ...

    def update_discussion_state(
        self,
        discussion_id: str,
        *,
        status: DiscussionStatus | None = None,
        notice: str | None = None,
        update_notice: bool = False,
        error: str | None = None,
        update_error: bool = False,
        participants: Sequence[str] | None = None,
        execution_state: DiscussionExecutionState | None = None,
        update_execution_state: bool = False,
        updated_at: datetime,
    ) -> None: ...

    def recover_interrupted_discussions(
        self,
        *,
        active_discussion_ids: Sequence[str] = (),
        recovery_reason: str,
        now: datetime,
    ) -> list[str]: ...

    def append_sse_event(
        self,
        *,
        discussion_id: str,
        event_type: str,
        data: dict[str, Any],
        created_at: datetime,
    ) -> PersistedSSEEvent: ...

    def list_sse_events(
        self,
        discussion_id: str,
        *,
        after_seq: int = 0,
    ) -> list[PersistedSSEEvent]: ...

    def record_model_usage(self, usage: ModelUsageRecord) -> None: ...

    def load_cognitive_states(
        self,
        agent_ids: Sequence[UUID] | None = None,
    ) -> dict[UUID, InhabitantCognitiveState]: ...

    def apply_public_consolidation(
        self,
        *,
        visibility: str,
        consolidation: ConsolidationOutput,
    ) -> None: ...

    def count_public_cognitive_records(self) -> dict[str, int]: ...

    def get_public_inhabitant_state(self, handle: str) -> PublicInhabitantState: ...

    def check_database_health(self) -> DatabaseHealthStatus: ...

    def get_usage_diagnostics_summary(
        self, *, recent_limit: int = 100
    ) -> UsageDiagnosticsSummary: ...


_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS discussions (
    id TEXT PRIMARY KEY,
    creator_id TEXT NOT NULL,
    question TEXT NOT NULL,
    topic_key TEXT NOT NULL,
    visibility TEXT NOT NULL CHECK (visibility IN ('public', 'private')),
    status TEXT NOT NULL CHECK (
        status IN ('running', 'completed', 'stopped', 'paused_no_model', 'failed')
    ),
    notice TEXT,
    error TEXT,
    participants_json TEXT NOT NULL,
    execution_state_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_discussions_creator ON discussions(creator_id, created_at DESC);

CREATE TABLE IF NOT EXISTS discussion_messages (
    id TEXT PRIMARY KEY,
    discussion_id TEXT NOT NULL REFERENCES discussions(id) ON DELETE CASCADE,
    sequence_number INTEGER NOT NULL,
    author_handle TEXT NOT NULL,
    author_type TEXT NOT NULL CHECK (author_type IN ('human', 'inhabitant')),
    content TEXT NOT NULL,
    phase TEXT NOT NULL,
    created_at TEXT NOT NULL,
    author_id TEXT,
    visibility TEXT NOT NULL DEFAULT 'public' CHECK (visibility IN ('public', 'private')),
    event_type TEXT NOT NULL DEFAULT 'discussion_message',
    reply_to_message_id TEXT,
    thread_id TEXT,
    addressed_agent_ids_json TEXT NOT NULL DEFAULT '[]',
    recipient_agent_ids_json TEXT NOT NULL DEFAULT '[]',
    conversation_scope TEXT NOT NULL DEFAULT 'general_discussion'
        CHECK (conversation_scope IN ('general_discussion', 'direct_mention', 'branch_reply')),
    UNIQUE(discussion_id, sequence_number)
);

CREATE INDEX IF NOT EXISTS idx_messages_discussion_seq
    ON discussion_messages(discussion_id, sequence_number ASC);

CREATE TABLE IF NOT EXISTS discussion_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    discussion_id TEXT NOT NULL REFERENCES discussions(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_discussion_seq
    ON discussion_events(discussion_id, seq ASC);

CREATE TABLE IF NOT EXISTS inhabitant_beliefs (
    agent_id TEXT NOT NULL,
    topic_key TEXT NOT NULL,
    stance REAL NOT NULL CHECK (stance >= -1.0 AND stance <= 1.0),
    anchor_stance REAL NOT NULL CHECK (anchor_stance >= -1.0 AND anchor_stance <= 1.0),
    certainty REAL NOT NULL CHECK (certainty >= 0.0 AND certainty <= 1.0),
    rationale TEXT NOT NULL,
    evidence_references_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (agent_id, topic_key)
);

CREATE TABLE IF NOT EXISTS opinion_history (
    opinion_history_id TEXT PRIMARY KEY,
    simulation_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    topic_key TEXT NOT NULL,
    previous_stance REAL NOT NULL,
    new_stance REAL NOT NULL,
    previous_certainty REAL NOT NULL,
    new_certainty REAL NOT NULL,
    stance_changed INTEGER NOT NULL,
    triggering_event_id TEXT,
    argument_references_json TEXT NOT NULL,
    explanation TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS episodic_memories (
    memory_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    discussion_id TEXT NOT NULL,
    visibility TEXT NOT NULL CHECK (visibility = 'public'),
    topic_key TEXT NOT NULL,
    summary TEXT NOT NULL,
    keywords_json TEXT NOT NULL,
    importance REAL NOT NULL CHECK (importance >= 0.0 AND importance <= 1.0),
    source_message_ids_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_episodic_agent_topic
    ON episodic_memories(agent_id, topic_key, created_at DESC);

CREATE TABLE IF NOT EXISTS semantic_memories (
    semantic_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    visibility TEXT NOT NULL CHECK (visibility = 'public'),
    topic_key TEXT NOT NULL,
    conclusion TEXT NOT NULL,
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    supporting_episode_ids_json TEXT NOT NULL,
    importance REAL NOT NULL CHECK (importance >= 0.0 AND importance <= 1.0),
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_semantic_agent_topic
    ON semantic_memories(agent_id, topic_key, updated_at DESC);

CREATE TABLE IF NOT EXISTS social_relationships (
    source_agent_id TEXT NOT NULL,
    target_handle TEXT NOT NULL,
    familiarity REAL NOT NULL CHECK (familiarity >= 0.0 AND familiarity <= 1.0),
    trust REAL NOT NULL CHECK (trust >= 0.0 AND trust <= 1.0),
    respect REAL NOT NULL CHECK (respect >= 0.0 AND respect <= 1.0),
    affinity REAL NOT NULL CHECK (affinity >= 0.0 AND affinity <= 1.0),
    interaction_count INTEGER NOT NULL CHECK (interaction_count >= 0),
    last_interaction_at TEXT NOT NULL,
    notes_json TEXT NOT NULL,
    PRIMARY KEY (source_agent_id, target_handle)
);

CREATE TABLE IF NOT EXISTS emotional_states (
    agent_id TEXT PRIMARY KEY,
    curiosity REAL NOT NULL CHECK (curiosity >= 0.0 AND curiosity <= 1.0),
    frustration REAL NOT NULL CHECK (frustration >= 0.0 AND frustration <= 1.0),
    conviction REAL NOT NULL CHECK (conviction >= 0.0 AND conviction <= 1.0),
    caution REAL NOT NULL CHECK (caution >= 0.0 AND caution <= 1.0),
    excitement REAL NOT NULL CHECK (excitement >= 0.0 AND excitement <= 1.0),
    uncertainty REAL NOT NULL CHECK (uncertainty >= 0.0 AND uncertainty <= 1.0),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_usage_ledger (
    id TEXT PRIMARY KEY,
    discussion_id TEXT NOT NULL,
    agent_handle TEXT NOT NULL,
    task_type TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    latency_ms REAL NOT NULL,
    cost_usd REAL NOT NULL CHECK (cost_usd = 0.0),
    fallback_used INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


class SQLiteSocietyRepository:
    """Thread-safe SQLite implementation of ``SocietyRepository``."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._db_path = validate_sqlite_db_path(db_path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self._db_path,
            check_same_thread=False,
            isolation_level=None,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            if self._db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL;")
            self._conn.executescript(_SCHEMA_SQL)
            self._migrate_discussions_schema()
            self._migrate_discussion_messages_schema()
            self._seed_population_if_empty()

    @property
    def db_path(self) -> str:
        return self._db_path

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()

    def _migrate_discussions_schema(self) -> None:
        """Idempotently add durable checkpoint columns to legacy ``discussions`` tables."""
        with self._lock:
            existing_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(discussions)").fetchall()
            }
            if "execution_state_json" in existing_cols:
                return
            self._conn.execute("BEGIN")
            try:
                self._conn.execute("ALTER TABLE discussions ADD COLUMN execution_state_json TEXT")
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def _migrate_discussion_messages_schema(self) -> None:
        """Idempotently migrate legacy ``discussion_messages`` tables with V3 graph columns."""
        columns_to_add = (
            ("author_id", "TEXT"),
            ("visibility", "TEXT"),
            ("event_type", "TEXT"),
            ("reply_to_message_id", "TEXT"),
            ("thread_id", "TEXT"),
            ("addressed_agent_ids_json", "TEXT"),
            ("recipient_agent_ids_json", "TEXT"),
            ("conversation_scope", "TEXT"),
        )
        with self._lock:
            existing_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(discussion_messages)").fetchall()
            }
            self._conn.execute("BEGIN")
            try:
                for col_name, col_type in columns_to_add:
                    if col_name not in existing_cols:
                        self._conn.execute(
                            f"ALTER TABLE discussion_messages ADD COLUMN {col_name} {col_type}"
                        )

                self._conn.execute(
                    """
                    UPDATE discussion_messages
                    SET thread_id = discussion_id
                    WHERE thread_id IS NULL
                    """
                )
                self._conn.execute(
                    """
                    UPDATE discussion_messages
                    SET conversation_scope = 'general_discussion'
                    WHERE conversation_scope IS NULL
                    """
                )
                self._conn.execute(
                    """
                    UPDATE discussion_messages
                    SET visibility = COALESCE(
                        (
                            SELECT d.visibility
                            FROM discussions d
                            WHERE d.id = discussion_messages.discussion_id
                        ),
                        'public'
                    )
                    WHERE visibility IS NULL
                    """
                )
                self._conn.execute(
                    """
                    UPDATE discussion_messages
                    SET event_type = CASE phase
                        WHEN 'question' THEN 'question'
                        WHEN 'initial' THEN 'initial_opinion'
                        WHEN 'social' THEN 'social_reply'
                        WHEN 'human' THEN 'human_comment'
                        ELSE 'discussion_message'
                    END
                    WHERE event_type IS NULL
                    """
                )
                self._conn.execute(
                    """
                    UPDATE discussion_messages
                    SET addressed_agent_ids_json = '[]'
                    WHERE addressed_agent_ids_json IS NULL
                    """
                )
                self._conn.execute(
                    """
                    UPDATE discussion_messages
                    SET recipient_agent_ids_json = '[]'
                    WHERE recipient_agent_ids_json IS NULL
                    """
                )

                null_author_rows = self._conn.execute(
                    """
                    SELECT id, author_handle, author_type
                    FROM discussion_messages
                    WHERE author_id IS NULL
                    """
                ).fetchall()
                for row in null_author_rows:
                    resolved = author_id_for_handle(
                        row["author_handle"],
                        author_type=row["author_type"],
                    )
                    self._conn.execute(
                        "UPDATE discussion_messages SET author_id = ? WHERE id = ?",
                        (resolved, row["id"]),
                    )

                self._conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_messages_thread
                        ON discussion_messages(discussion_id, thread_id, sequence_number ASC)
                    """
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def _seed_population_if_empty(self) -> None:
        baseline = build_initial_cognitive_states()
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                for item in INHABITANTS:
                    agent_id = item.profile.agent_id
                    state = baseline[agent_id]
                    emo = state.emotional_state
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO emotional_states (
                            agent_id, curiosity, frustration, conviction,
                            caution, excitement, uncertainty, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(agent_id),
                            emo.curiosity,
                            emo.frustration,
                            emo.conviction,
                            emo.caution,
                            emo.excitement,
                            emo.uncertainty,
                            _iso_utc(emo.updated_at),
                        ),
                    )
                    for belief in state.beliefs.values():
                        self._conn.execute(
                            """
                            INSERT OR IGNORE INTO inhabitant_beliefs (
                                agent_id, topic_key, stance, anchor_stance,
                                certainty, rationale, evidence_references_json, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                str(belief.agent_id),
                                belief.topic_key,
                                belief.stance,
                                belief.anchor_stance,
                                belief.certainty,
                                belief.rationale,
                                json.dumps(belief.evidence_references),
                                _iso_utc(belief.updated_at),
                            ),
                        )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def create_discussion(
        self,
        *,
        discussion_id: str,
        creator_id: str,
        question: str,
        topic_key: str,
        visibility: Visibility,
        participants: Sequence[str],
        created_at: datetime,
        opening_message: DiscussionMessageRecord,
        execution_state: DiscussionExecutionState | None = None,
    ) -> DiscussionRecord:
        iso_created = _iso_utc(created_at)
        iso_msg = _iso_utc(opening_message.created_at)
        exec_json = execution_state.model_dump_json() if execution_state is not None else None
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                self._conn.execute(
                    """
                    INSERT INTO discussions (
                        id, creator_id, question, topic_key, visibility,
                        status, notice, error, participants_json, execution_state_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?)
                    """,
                    (
                        discussion_id,
                        creator_id,
                        question,
                        topic_key,
                        visibility,
                        "running",
                        json.dumps(list(participants)),
                        exec_json,
                        iso_created,
                        iso_created,
                    ),
                )
                resolved_author_id = opening_message.author_id or author_id_for_handle(
                    opening_message.author_handle,
                    author_type=opening_message.author_type,
                )
                resolved_event_type = (
                    opening_message.event_type
                    if opening_message.event_type != "discussion_message"
                    else _default_event_type_for_phase(opening_message.phase)
                )
                resolved_thread_id = opening_message.thread_id or discussion_id
                self._conn.execute(
                    """
                    INSERT INTO discussion_messages (
                        id, discussion_id, sequence_number, author_handle,
                        author_type, content, phase, created_at,
                        author_id, visibility, event_type, reply_to_message_id,
                        thread_id, addressed_agent_ids_json, recipient_agent_ids_json,
                        conversation_scope
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        opening_message.id,
                        discussion_id,
                        opening_message.sequence_number,
                        opening_message.author_handle,
                        opening_message.author_type,
                        opening_message.content,
                        opening_message.phase,
                        iso_msg,
                        resolved_author_id,
                        visibility,
                        resolved_event_type,
                        opening_message.reply_to_message_id,
                        resolved_thread_id,
                        json.dumps(opening_message.addressed_agent_ids),
                        json.dumps(opening_message.recipient_agent_ids),
                        opening_message.conversation_scope,
                    ),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return self.get_discussion_internal(discussion_id)

    @staticmethod
    def _row_to_summary(row: sqlite3.Row, *, comment_count: int = 0) -> DiscussionSummary:
        return DiscussionSummary(
            id=row["id"],
            question=row["question"],
            visibility=row["visibility"],
            status=row["status"],
            created_at=_parse_utc(row["created_at"]),
            updated_at=_parse_utc(row["updated_at"]),
            comment_count=max(0, int(comment_count)),
        )

    def list_discussions(self, *, viewer_id: str) -> list[DiscussionSummary]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, question, visibility, status, created_at, updated_at
                FROM discussions
                WHERE creator_id = ?
                ORDER BY created_at DESC, rowid DESC
                """,
                (viewer_id,),
            ).fetchall()
        return [self._row_to_summary(row) for row in rows]

    def list_recent_public_discussions(
        self, *, viewer_id: str, limit: int = 5
    ) -> list[DiscussionSummary]:
        clamped_limit = max(1, min(int(limit), 5))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT
                    d.id,
                    d.question,
                    d.visibility,
                    d.status,
                    d.created_at,
                    d.updated_at,
                    COALESCE(COUNT(m.id), 0) AS comment_count
                FROM discussions AS d
                LEFT JOIN discussion_messages AS m
                    ON m.discussion_id = d.id
                   AND m.phase IN ('initial', 'social', 'human')
                   AND m.author_type IN ('human', 'inhabitant')
                WHERE d.creator_id = ?
                  AND d.visibility = 'public'
                GROUP BY d.id
                ORDER BY d.updated_at DESC, d.created_at DESC, d.rowid DESC
                LIMIT ?
                """,
                (viewer_id, clamped_limit),
            ).fetchall()
        return [self._row_to_summary(row, comment_count=int(row["comment_count"])) for row in rows]

    def _fetch_discussion_row(self, discussion_id: str) -> sqlite3.Row:
        row = self._conn.execute(
            "SELECT * FROM discussions WHERE id = ?",
            (discussion_id,),
        ).fetchone()
        if row is None:
            msg = f"Discussion '{discussion_id}' not found."
            raise DiscussionNotFoundError(msg)
        return row

    def _row_to_record(self, row: sqlite3.Row) -> DiscussionRecord:
        disc_visibility: Visibility = row["visibility"]
        msg_rows = self._conn.execute(
            """
            SELECT id, discussion_id, sequence_number, author_handle,
                   author_type, content, phase, created_at,
                   author_id, visibility, event_type, reply_to_message_id,
                   thread_id, addressed_agent_ids_json, recipient_agent_ids_json,
                   conversation_scope
            FROM discussion_messages
            WHERE discussion_id = ?
            ORDER BY sequence_number ASC
            """,
            (row["id"],),
        ).fetchall()
        messages = [
            DiscussionMessageRecord(
                id=m["id"],
                discussion_id=m["discussion_id"],
                sequence_number=m["sequence_number"],
                author_handle=m["author_handle"],
                author_type=m["author_type"],
                content=m["content"],
                phase=m["phase"],
                created_at=_parse_utc(m["created_at"]),
                author_id=m["author_id"]
                or author_id_for_handle(m["author_handle"], author_type=m["author_type"]),
                visibility=m["visibility"] or disc_visibility,
                event_type=m["event_type"] or _default_event_type_for_phase(m["phase"]),
                reply_to_message_id=m["reply_to_message_id"],
                thread_id=m["thread_id"] or m["discussion_id"],
                addressed_agent_ids=json.loads(m["addressed_agent_ids_json"] or "[]"),
                recipient_agent_ids=json.loads(m["recipient_agent_ids_json"] or "[]"),
                conversation_scope=m["conversation_scope"] or "general_discussion",
            )
            for m in msg_rows
        ]
        raw_exec_state = (
            row["execution_state_json"] if "execution_state_json" in row.keys() else None
        )
        execution_state = (
            DiscussionExecutionState.model_validate_json(raw_exec_state) if raw_exec_state else None
        )
        return DiscussionRecord(
            id=row["id"],
            creator_id=row["creator_id"],
            question=row["question"],
            topic_key=row["topic_key"],
            visibility=row["visibility"],
            status=row["status"],
            notice=row["notice"],
            error=row["error"],
            participants=json.loads(row["participants_json"]),
            execution_state=execution_state,
            messages=messages,
            created_at=_parse_utc(row["created_at"]),
            updated_at=_parse_utc(row["updated_at"]),
        )

    def discussion_exists(self, discussion_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM discussions WHERE id = ?",
                (discussion_id,),
            ).fetchone()
        return row is not None

    def get_discussion_internal(self, discussion_id: str) -> DiscussionRecord:
        with self._lock:
            row = self._fetch_discussion_row(discussion_id)
            return self._row_to_record(row)

    def get_discussion(self, discussion_id: str, *, viewer_id: str) -> DiscussionRecord:
        with self._lock:
            row = self._fetch_discussion_row(discussion_id)
            if row["visibility"] == "private" and row["creator_id"] != viewer_id:
                msg = "Not authorized to access this private discussion."
                raise DiscussionAccessDeniedError(msg)
            return self._row_to_record(row)

    def authorize_write(self, discussion_id: str, *, viewer_id: str) -> DiscussionRecord:
        with self._lock:
            row = self._fetch_discussion_row(discussion_id)
            if row["creator_id"] != viewer_id:
                msg = "Only the creator of this discussion may post comments or stop it."
                raise DiscussionAccessDeniedError(msg)
            return self._row_to_record(row)

    def delete_discussion(self, discussion_id: str, *, viewer_id: str) -> None:
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                row = self._fetch_discussion_row(discussion_id)
                if row["creator_id"] != viewer_id:
                    msg = "Only the creator of this discussion may delete it."
                    raise DiscussionAccessDeniedError(msg)
                self._conn.execute(
                    "DELETE FROM discussion_events WHERE discussion_id = ?",
                    (discussion_id,),
                )
                self._conn.execute(
                    "DELETE FROM discussion_messages WHERE discussion_id = ?",
                    (discussion_id,),
                )
                self._conn.execute(
                    "DELETE FROM model_usage_ledger WHERE discussion_id = ?",
                    (discussion_id,),
                )
                self._conn.execute(
                    "DELETE FROM discussions WHERE id = ?",
                    (discussion_id,),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def _insert_message_locked(
        self,
        *,
        discussion_id: str,
        message_id: str,
        author_handle: str,
        author_type: AuthorType,
        content: str,
        phase: str,
        created_at: datetime,
        author_id: str | None,
        visibility: Visibility | None,
        event_type: str | None,
        reply_to_message_id: str | None,
        thread_id: str | None,
        addressed_agent_ids: Sequence[str],
        recipient_agent_ids: Sequence[str],
        conversation_scope: ConversationScope,
    ) -> DiscussionMessageRecord:
        iso_now = _iso_utc(created_at)
        resolved_author_id = author_id or author_id_for_handle(
            author_handle,
            author_type=author_type,
        )
        resolved_event_type = event_type or _default_event_type_for_phase(phase)
        resolved_thread_id = thread_id or discussion_id
        resolved_addressed = list(addressed_agent_ids)
        resolved_recipients = list(recipient_agent_ids)
        disc_row = self._fetch_discussion_row(discussion_id)
        parent_vis: Visibility = disc_row["visibility"]
        resolved_visibility: Visibility = (
            "private" if parent_vis == "private" else (visibility or parent_vis)
        )
        seq_row = self._conn.execute(
            """
            SELECT COALESCE(MAX(sequence_number), 0) + 1 AS next_seq
            FROM discussion_messages
            WHERE discussion_id = ?
            """,
            (discussion_id,),
        ).fetchone()
        next_seq = int(seq_row["next_seq"])
        self._conn.execute(
            """
            INSERT INTO discussion_messages (
                id, discussion_id, sequence_number, author_handle,
                author_type, content, phase, created_at,
                author_id, visibility, event_type, reply_to_message_id,
                thread_id, addressed_agent_ids_json, recipient_agent_ids_json,
                conversation_scope
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                message_id,
                discussion_id,
                next_seq,
                author_handle,
                author_type,
                content,
                phase,
                iso_now,
                resolved_author_id,
                resolved_visibility,
                resolved_event_type,
                reply_to_message_id,
                resolved_thread_id,
                json.dumps(resolved_addressed),
                json.dumps(resolved_recipients),
                conversation_scope,
            ),
        )
        return DiscussionMessageRecord(
            id=message_id,
            discussion_id=discussion_id,
            sequence_number=next_seq,
            author_handle=author_handle,
            author_type=author_type,
            content=content,
            phase=phase,
            created_at=created_at.astimezone(UTC),
            author_id=resolved_author_id,
            visibility=resolved_visibility,
            event_type=resolved_event_type,
            reply_to_message_id=reply_to_message_id,
            thread_id=resolved_thread_id,
            addressed_agent_ids=resolved_addressed,
            recipient_agent_ids=resolved_recipients,
            conversation_scope=conversation_scope,
        )

    def append_message(
        self,
        *,
        discussion_id: str,
        message_id: str,
        author_handle: str,
        author_type: AuthorType,
        content: str,
        phase: str,
        created_at: datetime,
        author_id: str | None = None,
        visibility: Visibility | None = None,
        event_type: str | None = None,
        reply_to_message_id: str | None = None,
        thread_id: str | None = None,
        addressed_agent_ids: Sequence[str] = (),
        recipient_agent_ids: Sequence[str] = (),
        conversation_scope: ConversationScope = "general_discussion",
        execution_state: DiscussionExecutionState | None = None,
        update_execution_state: bool = False,
    ) -> DiscussionMessageRecord:
        iso_now = _iso_utc(created_at)
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                record = self._insert_message_locked(
                    discussion_id=discussion_id,
                    message_id=message_id,
                    author_handle=author_handle,
                    author_type=author_type,
                    content=content,
                    phase=phase,
                    created_at=created_at,
                    author_id=author_id,
                    visibility=visibility,
                    event_type=event_type,
                    reply_to_message_id=reply_to_message_id,
                    thread_id=thread_id,
                    addressed_agent_ids=addressed_agent_ids,
                    recipient_agent_ids=recipient_agent_ids,
                    conversation_scope=conversation_scope,
                )
                if update_execution_state:
                    exec_json = (
                        execution_state.model_dump_json() if execution_state is not None else None
                    )
                    self._conn.execute(
                        """
                        UPDATE discussions
                        SET updated_at = ?, execution_state_json = ?
                        WHERE id = ?
                        """,
                        (iso_now, exec_json, discussion_id),
                    )
                else:
                    self._conn.execute(
                        "UPDATE discussions SET updated_at = ? WHERE id = ?",
                        (iso_now, discussion_id),
                    )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return record

    def record_human_comment(
        self,
        *,
        discussion_id: str,
        message_id: str,
        content: str,
        created_at: datetime,
        author_id: str,
        visibility: Visibility,
        event_type: str,
        reply_to_message_id: str | None,
        thread_id: str,
        addressed_agent_ids: Sequence[str],
        recipient_agent_ids: Sequence[str],
        conversation_scope: ConversationScope,
        participants: Sequence[str],
        execution_state: DiscussionExecutionState,
    ) -> DiscussionMessageRecord:
        """Persist a human comment and its follow-up checkpoint in one transaction."""
        iso_now = _iso_utc(created_at)
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                record = self._insert_message_locked(
                    discussion_id=discussion_id,
                    message_id=message_id,
                    author_handle="you",
                    author_type="human",
                    content=content,
                    phase="human",
                    created_at=created_at,
                    author_id=author_id,
                    visibility=visibility,
                    event_type=event_type,
                    reply_to_message_id=reply_to_message_id,
                    thread_id=thread_id,
                    addressed_agent_ids=addressed_agent_ids,
                    recipient_agent_ids=recipient_agent_ids,
                    conversation_scope=conversation_scope,
                )
                self._conn.execute(
                    """
                    UPDATE discussions
                    SET status = 'running',
                        error = NULL,
                        participants_json = ?,
                        execution_state_json = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        json.dumps(list(participants)),
                        execution_state.model_dump_json(),
                        iso_now,
                        discussion_id,
                    ),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return record

    def update_discussion_state(
        self,
        discussion_id: str,
        *,
        status: DiscussionStatus | None = None,
        notice: str | None = None,
        update_notice: bool = False,
        error: str | None = None,
        update_error: bool = False,
        participants: Sequence[str] | None = None,
        execution_state: DiscussionExecutionState | None = None,
        update_execution_state: bool = False,
        updated_at: datetime,
    ) -> None:
        clauses = ["updated_at = ?"]
        params: list[Any] = [_iso_utc(updated_at)]
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if update_notice:
            clauses.append("notice = ?")
            params.append(notice)
        if update_error:
            clauses.append("error = ?")
            params.append(error)
        if participants is not None:
            clauses.append("participants_json = ?")
            params.append(json.dumps(list(participants)))
        if update_execution_state:
            clauses.append("execution_state_json = ?")
            params.append(
                execution_state.model_dump_json() if execution_state is not None else None
            )
        params.append(discussion_id)
        sql = f"UPDATE discussions SET {', '.join(clauses)} WHERE id = ?"
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                cur = self._conn.execute(sql, params)
                if cur.rowcount == 0:
                    raise DiscussionNotFoundError(f"Discussion '{discussion_id}' not found.")
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def recover_interrupted_discussions(
        self,
        *,
        active_discussion_ids: Sequence[str] = (),
        recovery_reason: str,
        now: datetime,
    ) -> list[str]:
        """Reconcile orphaned ``running`` rows into recoverable ``stopped`` state idempotently."""
        active_set = set(active_discussion_ids)
        iso_now = _iso_utc(now)
        recovered_ids: list[str] = []
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                rows = self._conn.execute(
                    """
                    SELECT id
                    FROM discussions
                    WHERE status = 'running'
                    ORDER BY created_at ASC, rowid ASC
                    """
                ).fetchall()
                for row in rows:
                    disc_id = str(row["id"])
                    if disc_id in active_set:
                        continue
                    cur = self._conn.execute(
                        """
                        UPDATE discussions
                        SET status = 'stopped',
                            error = ?,
                            updated_at = ?
                        WHERE id = ? AND status = 'running'
                        """,
                        (recovery_reason, iso_now, disc_id),
                    )
                    if cur.rowcount == 0:
                        continue
                    event_payload = json.dumps(
                        {
                            "status": "stopped",
                            "reason": "server_restart",
                            "error": recovery_reason,
                        }
                    )
                    self._conn.execute(
                        """
                        INSERT INTO discussion_events (
                            discussion_id, event_type, payload_json, created_at
                        )
                        VALUES (?, ?, ?, ?)
                        """,
                        (disc_id, "status", event_payload, iso_now),
                    )
                    self._conn.execute(
                        """
                        INSERT INTO discussion_events (
                            discussion_id, event_type, payload_json, created_at
                        )
                        VALUES (?, ?, ?, ?)
                        """,
                        (disc_id, "completed", event_payload, iso_now),
                    )
                    recovered_ids.append(disc_id)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return recovered_ids

    def append_sse_event(
        self,
        *,
        discussion_id: str,
        event_type: str,
        data: dict[str, Any],
        created_at: datetime,
    ) -> PersistedSSEEvent:
        iso_now = _iso_utc(created_at)
        payload = json.dumps(data)
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                cur = self._conn.execute(
                    """
                    INSERT INTO discussion_events (
                        discussion_id, event_type, payload_json, created_at
                    )
                    VALUES (?, ?, ?, ?)
                    """,
                    (discussion_id, event_type, payload, iso_now),
                )
                seq = int(cur.lastrowid or 0)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return PersistedSSEEvent(
            seq=seq,
            discussion_id=discussion_id,
            event_type=event_type,
            data=data,
            created_at=created_at.astimezone(UTC),
        )

    def list_sse_events(
        self,
        discussion_id: str,
        *,
        after_seq: int = 0,
    ) -> list[PersistedSSEEvent]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT seq, discussion_id, event_type, payload_json, created_at
                FROM discussion_events
                WHERE discussion_id = ? AND seq > ?
                ORDER BY seq ASC
                """,
                (discussion_id, after_seq),
            ).fetchall()
        return [
            PersistedSSEEvent(
                seq=int(row["seq"]),
                discussion_id=row["discussion_id"],
                event_type=row["event_type"],
                data=json.loads(row["payload_json"]),
                created_at=_parse_utc(row["created_at"]),
            )
            for row in rows
        ]

    def record_model_usage(self, usage: ModelUsageRecord) -> None:
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                self._conn.execute(
                    """
                    INSERT INTO model_usage_ledger (
                        id, discussion_id, agent_handle, task_type, provider,
                        model, input_tokens, output_tokens, latency_ms,
                        cost_usd, fallback_used, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        usage.id,
                        usage.discussion_id,
                        usage.agent_handle,
                        usage.task_type,
                        usage.provider,
                        usage.model,
                        usage.input_tokens,
                        usage.output_tokens,
                        usage.latency_ms,
                        usage.cost_usd,
                        1 if usage.fallback_used else 0,
                        usage.status,
                        _iso_utc(usage.created_at),
                    ),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def load_cognitive_states(
        self,
        agent_ids: Sequence[UUID] | None = None,
    ) -> dict[UUID, InhabitantCognitiveState]:
        target_ids = list(agent_ids) if agent_ids is not None else list(INHABITANTS_BY_ID.keys())
        states: dict[UUID, InhabitantCognitiveState] = {}
        target_strs = {str(aid) for aid in target_ids}

        with self._lock:
            emo_rows = self._conn.execute("SELECT * FROM emotional_states").fetchall()
            belief_rows = self._conn.execute("SELECT * FROM inhabitant_beliefs").fetchall()
            ep_rows = self._conn.execute(
                "SELECT * FROM episodic_memories "
                "WHERE visibility = 'public' ORDER BY created_at ASC"
            ).fetchall()
            sem_rows = self._conn.execute(
                "SELECT * FROM semantic_memories "
                "WHERE visibility = 'public' ORDER BY updated_at ASC"
            ).fetchall()
            rel_rows = self._conn.execute("SELECT * FROM social_relationships").fetchall()

        emo_by_id = {row["agent_id"]: row for row in emo_rows if row["agent_id"] in target_strs}
        beliefs_by_id: dict[str, dict[str, BeliefRecord]] = {}
        for row in belief_rows:
            aid_str = row["agent_id"]
            if aid_str not in target_strs:
                continue
            belief = BeliefRecord(
                agent_id=UUID(aid_str),
                topic_key=row["topic_key"],
                stance=float(row["stance"]),
                anchor_stance=float(row["anchor_stance"]),
                certainty=float(row["certainty"]),
                rationale=row["rationale"],
                evidence_references=json.loads(row["evidence_references_json"]),
                updated_at=_parse_utc(row["updated_at"]),
            )
            beliefs_by_id.setdefault(aid_str, {})[belief.topic_key] = belief

        eps_by_id: dict[str, list[EpisodicMemory]] = {}
        for row in ep_rows:
            aid_str = row["agent_id"]
            if aid_str not in target_strs:
                continue
            eps_by_id.setdefault(aid_str, []).append(
                EpisodicMemory(
                    memory_id=UUID(row["memory_id"]),
                    agent_id=UUID(aid_str),
                    discussion_id=row["discussion_id"],
                    visibility="public",
                    topic_key=row["topic_key"],
                    summary=row["summary"],
                    keywords=json.loads(row["keywords_json"]),
                    importance=float(row["importance"]),
                    source_message_ids=json.loads(row["source_message_ids_json"]),
                    created_at=_parse_utc(row["created_at"]),
                )
            )

        sems_by_id: dict[str, list[SemanticMemory]] = {}
        for row in sem_rows:
            aid_str = row["agent_id"]
            if aid_str not in target_strs:
                continue
            sems_by_id.setdefault(aid_str, []).append(
                SemanticMemory(
                    semantic_id=UUID(row["semantic_id"]),
                    agent_id=UUID(aid_str),
                    visibility="public",
                    topic_key=row["topic_key"],
                    conclusion=row["conclusion"],
                    confidence=float(row["confidence"]),
                    supporting_episode_ids=[
                        UUID(item) for item in json.loads(row["supporting_episode_ids_json"])
                    ],
                    importance=float(row["importance"]),
                    updated_at=_parse_utc(row["updated_at"]),
                )
            )

        rels_by_id: dict[str, dict[str, SocialRelationship]] = {}
        for row in rel_rows:
            aid_str = row["source_agent_id"]
            if aid_str not in target_strs:
                continue
            rel = SocialRelationship(
                source_agent_id=UUID(aid_str),
                target_handle=row["target_handle"],
                familiarity=float(row["familiarity"]),
                trust=float(row["trust"]),
                respect=float(row["respect"]),
                affinity=float(row["affinity"]),
                interaction_count=int(row["interaction_count"]),
                last_interaction_at=_parse_utc(row["last_interaction_at"]),
                notes=json.loads(row["notes_json"]),
            )
            rels_by_id.setdefault(aid_str, {})[rel.target_handle] = rel

        for agent_id in target_ids:
            defn = INHABITANTS_BY_ID[agent_id]
            aid_str = str(agent_id)
            emo_row = emo_by_id.get(aid_str)
            emotion = (
                EmotionalState(
                    curiosity=float(emo_row["curiosity"]),
                    frustration=float(emo_row["frustration"]),
                    conviction=float(emo_row["conviction"]),
                    caution=float(emo_row["caution"]),
                    excitement=float(emo_row["excitement"]),
                    uncertainty=float(emo_row["uncertainty"]),
                    updated_at=_parse_utc(emo_row["updated_at"]),
                )
                if emo_row is not None
                else defn.baseline_emotion.model_copy()
            )
            states[agent_id] = InhabitantCognitiveState(
                profile=defn.profile,
                personality=defn.personality,
                knowledge=defn.knowledge,
                emotional_state=emotion,
                communication=defn.communication,
                personal=defn.personal,
                beliefs=beliefs_by_id.get(aid_str, {}),
                episodic_memories=eps_by_id.get(aid_str, []),
                semantic_memories=sems_by_id.get(aid_str, []),
                relationships=rels_by_id.get(aid_str, {}),
            )

        return states

    def apply_public_consolidation(
        self,
        *,
        visibility: str,
        consolidation: ConsolidationOutput,
    ) -> None:
        if visibility != "public":
            msg = "Repository refuses to persist cognitive consolidation for non-public visibility."
            raise ValueError(msg)

        with self._lock:
            self._conn.execute("BEGIN")
            try:
                for belief in consolidation.updated_beliefs:
                    self._conn.execute(
                        """
                        INSERT INTO inhabitant_beliefs (
                            agent_id, topic_key, stance, anchor_stance,
                            certainty, rationale, evidence_references_json, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(agent_id, topic_key) DO UPDATE SET
                            stance = excluded.stance,
                            anchor_stance = excluded.anchor_stance,
                            certainty = excluded.certainty,
                            rationale = excluded.rationale,
                            evidence_references_json = excluded.evidence_references_json,
                            updated_at = excluded.updated_at
                        """,
                        (
                            str(belief.agent_id),
                            belief.topic_key,
                            belief.stance,
                            belief.anchor_stance,
                            belief.certainty,
                            belief.rationale,
                            json.dumps(belief.evidence_references),
                            _iso_utc(belief.updated_at),
                        ),
                    )

                for hist in consolidation.opinion_histories:
                    self._conn.execute(
                        """
                        INSERT OR REPLACE INTO opinion_history (
                            opinion_history_id, simulation_id, agent_id, topic_key,
                            previous_stance, new_stance, previous_certainty, new_certainty,
                            stance_changed, triggering_event_id, argument_references_json,
                            explanation, recorded_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(hist.opinion_history_id),
                            str(hist.simulation_id),
                            str(hist.agent_id),
                            hist.topic_key,
                            hist.previous_stance,
                            hist.new_stance,
                            hist.previous_certainty,
                            hist.new_certainty,
                            1 if hist.stance_changed else 0,
                            str(hist.triggering_event_id) if hist.triggering_event_id else None,
                            json.dumps([str(ref) for ref in hist.argument_references]),
                            hist.explanation,
                            _iso_utc(hist.recorded_at),
                        ),
                    )

                for ep in consolidation.new_episodes:
                    self._conn.execute(
                        """
                        INSERT OR REPLACE INTO episodic_memories (
                            memory_id, agent_id, discussion_id, visibility,
                            topic_key, summary, keywords_json, importance,
                            source_message_ids_json, created_at
                        ) VALUES (?, ?, ?, 'public', ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(ep.memory_id),
                            str(ep.agent_id),
                            ep.discussion_id,
                            ep.topic_key,
                            ep.summary,
                            json.dumps(ep.keywords),
                            ep.importance,
                            json.dumps(ep.source_message_ids),
                            _iso_utc(ep.created_at),
                        ),
                    )

                for sem in consolidation.updated_semantics:
                    self._conn.execute(
                        """
                        INSERT OR REPLACE INTO semantic_memories (
                            semantic_id, agent_id, visibility, topic_key,
                            conclusion, confidence, supporting_episode_ids_json,
                            importance, updated_at
                        ) VALUES (?, ?, 'public', ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(sem.semantic_id),
                            str(sem.agent_id),
                            sem.topic_key,
                            sem.conclusion,
                            sem.confidence,
                            json.dumps([str(eid) for eid in sem.supporting_episode_ids]),
                            sem.importance,
                            _iso_utc(sem.updated_at),
                        ),
                    )

                for agent_id, emo in consolidation.updated_emotions:
                    self._conn.execute(
                        """
                        INSERT INTO emotional_states (
                            agent_id, curiosity, frustration, conviction,
                            caution, excitement, uncertainty, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(agent_id) DO UPDATE SET
                            curiosity = excluded.curiosity,
                            frustration = excluded.frustration,
                            conviction = excluded.conviction,
                            caution = excluded.caution,
                            excitement = excluded.excitement,
                            uncertainty = excluded.uncertainty,
                            updated_at = excluded.updated_at
                        """,
                        (
                            str(agent_id),
                            emo.curiosity,
                            emo.frustration,
                            emo.conviction,
                            emo.caution,
                            emo.excitement,
                            emo.uncertainty,
                            _iso_utc(emo.updated_at),
                        ),
                    )

                for rel in consolidation.updated_relationships:
                    self._conn.execute(
                        """
                        INSERT INTO social_relationships (
                            source_agent_id, target_handle, familiarity,
                            trust, respect, affinity, interaction_count,
                            last_interaction_at, notes_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(source_agent_id, target_handle) DO UPDATE SET
                            familiarity = excluded.familiarity,
                            trust = excluded.trust,
                            respect = excluded.respect,
                            affinity = excluded.affinity,
                            interaction_count = excluded.interaction_count,
                            last_interaction_at = excluded.last_interaction_at,
                            notes_json = excluded.notes_json
                        """,
                        (
                            str(rel.source_agent_id),
                            rel.target_handle,
                            rel.familiarity,
                            rel.trust,
                            rel.respect,
                            rel.affinity,
                            rel.interaction_count,
                            _iso_utc(rel.last_interaction_at),
                            json.dumps(rel.notes),
                        ),
                    )

                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def count_public_cognitive_records(self) -> dict[str, int]:
        """Return aggregate row counts across public cognitive tables (helpful for audits/tests)."""
        tables = (
            "inhabitant_beliefs",
            "opinion_history",
            "episodic_memories",
            "semantic_memories",
            "social_relationships",
            "emotional_states",
        )
        counts: dict[str, int] = {}
        with self._lock:
            for table in tables:
                row = self._conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()
                counts[table] = int(row["c"])
        return counts

    def get_public_inhabitant_state(self, handle: str) -> PublicInhabitantState:
        """Load strictly public-derived beliefs, memories, and relationships for one inhabitant."""
        from uuid import uuid5

        defn = INHABITANTS_BY_HANDLE.get(handle.strip())
        if defn is None:
            msg = f"Inhabitant '{handle}' not found."
            raise InhabitantNotFoundError(msg)

        agent_id_str = str(defn.profile.agent_id)
        with self._lock:
            pub_disc_rows = self._conn.execute(
                """
                SELECT id, question, topic_key, participants_json
                FROM discussions
                WHERE visibility = 'public'
                """
            ).fetchall()
            priv_disc_rows = self._conn.execute(
                "SELECT id FROM discussions WHERE visibility = 'private'"
            ).fetchall()
            pub_msg_rows = self._conn.execute(
                """
                SELECT m.id, m.discussion_id, m.author_handle, d.topic_key
                FROM discussion_messages AS m
                INNER JOIN discussions AS d ON d.id = m.discussion_id
                WHERE d.visibility = 'public' AND m.visibility = 'public'
                """
            ).fetchall()
            priv_msg_rows = self._conn.execute(
                """
                SELECT m.id, m.discussion_id
                FROM discussion_messages AS m
                INNER JOIN discussions AS d ON d.id = m.discussion_id
                WHERE d.visibility = 'private' OR m.visibility = 'private'
                """
            ).fetchall()

            belief_rows = self._conn.execute(
                """
                SELECT topic_key, stance, certainty, rationale, evidence_references_json, updated_at
                FROM inhabitant_beliefs
                WHERE agent_id = ?
                ORDER BY updated_at DESC, topic_key ASC
                """,
                (agent_id_str,),
            ).fetchall()
            history_rows = self._conn.execute(
                """
                SELECT simulation_id, topic_key, previous_stance, new_stance,
                       previous_certainty, new_certainty, stance_changed, explanation, recorded_at
                FROM opinion_history
                WHERE agent_id = ?
                ORDER BY recorded_at DESC
                """,
                (agent_id_str,),
            ).fetchall()
            ep_rows = self._conn.execute(
                """
                SELECT memory_id, discussion_id, visibility, topic_key, summary,
                       keywords_json, importance, created_at
                FROM episodic_memories
                WHERE agent_id = ? AND visibility = 'public'
                ORDER BY created_at DESC
                """,
                (agent_id_str,),
            ).fetchall()
            sem_rows = self._conn.execute(
                """
                SELECT semantic_id, visibility, topic_key, conclusion, confidence,
                       supporting_episode_ids_json, importance, updated_at
                FROM semantic_memories
                WHERE agent_id = ? AND visibility = 'public'
                ORDER BY updated_at DESC
                """,
                (agent_id_str,),
            ).fetchall()
            rel_rows = self._conn.execute(
                """
                SELECT target_handle, familiarity, trust, respect, affinity,
                       interaction_count, last_interaction_at, notes_json
                FROM social_relationships
                WHERE source_agent_id = ? AND interaction_count > 0
                ORDER BY last_interaction_at DESC, target_handle ASC
                """,
                (agent_id_str,),
            ).fetchall()

        public_discs: dict[str, tuple[str, str]] = {}
        public_sim_to_disc: dict[str, str] = {}
        disc_participants: dict[str, set[str]] = {}
        for row in pub_disc_rows:
            did = str(row["id"])
            public_discs[did] = (str(row["question"]), str(row["topic_key"]))
            sim_uuid = str(uuid5(_MEMORY_NAMESPACE, f"discussion:{did}"))
            public_sim_to_disc[sim_uuid] = did
            disc_participants[did] = set(json.loads(row["participants_json"] or "[]"))

        private_sim_ids = {
            str(uuid5(_MEMORY_NAMESPACE, f"discussion:{r['id']}")) for r in priv_disc_rows
        }

        public_evidence_ids: set[str] = set()
        disc_authors: dict[str, set[str]] = {}
        for row in pub_msg_rows:
            mid = str(row["id"])
            did = str(row["discussion_id"])
            public_evidence_ids.add(mid)
            public_evidence_ids.add(str(uuid5(_MEMORY_NAMESPACE, f"msg:{did}:{mid}")))
            disc_authors.setdefault(did, set()).add(str(row["author_handle"]))

        private_evidence_ids: set[str] = set()
        for row in priv_msg_rows:
            mid = str(row["id"])
            did = str(row["discussion_id"])
            private_evidence_ids.add(mid)
            private_evidence_ids.add(str(uuid5(_MEMORY_NAMESPACE, f"msg:{did}:{mid}")))

        # Compute peer handles + public topic keys shared in actual public discussions.
        co_participant_topics: dict[str, set[str]] = {}
        for did, (_question, topic_key) in public_discs.items():
            authors = disc_authors.get(did, set())
            parts = disc_participants.get(did, set())
            if handle in authors or handle in parts:
                for peer in authors | parts:
                    if peer != handle:
                        co_participant_topics.setdefault(peer, set()).add(topic_key)

        # 1. Verified public episodes (must reference an existing public discussion).
        episodic_memories: list[PublicEpisodicMemorySummary] = []
        verified_episode_ids: set[str] = set()
        public_episode_topics: set[str] = set()
        for row in ep_rows:
            did = str(row["discussion_id"])
            if did not in public_discs:
                continue
            mem_id = str(row["memory_id"])
            question_text, _disc_topic = public_discs[did]
            verified_episode_ids.add(mem_id)
            public_episode_topics.add(str(row["topic_key"]))
            episodic_memories.append(
                PublicEpisodicMemorySummary(
                    memory_id=mem_id,
                    discussion_id=did,
                    discussion_question=question_text,
                    topic_key=str(row["topic_key"]),
                    summary=str(row["summary"]),
                    keywords=json.loads(row["keywords_json"] or "[]"),
                    importance=float(row["importance"]),
                    created_at=_parse_utc(str(row["created_at"])),
                )
            )

        # 2. Verified public semantic conclusions (must reference >= 1 verified public episode).
        semantic_memories: list[PublicSemanticMemorySummary] = []
        for row in sem_rows:
            raw_ep_ids = [str(x) for x in json.loads(row["supporting_episode_ids_json"] or "[]")]
            verified_refs = [eid for eid in raw_ep_ids if eid in verified_episode_ids]
            if not verified_refs:
                continue
            semantic_memories.append(
                PublicSemanticMemorySummary(
                    semantic_id=str(row["semantic_id"]),
                    topic_key=str(row["topic_key"]),
                    conclusion=str(row["conclusion"]),
                    confidence=float(row["confidence"]),
                    supporting_episode_count=len(verified_refs),
                    importance=float(row["importance"]),
                    updated_at=_parse_utc(str(row["updated_at"])),
                )
            )

        # 3. Verified public opinion history entries.
        opinion_evolution: list[PublicOpinionEvolutionEntry] = []
        public_history_topics: set[str] = set()
        for row in history_rows:
            sim_id = str(row["simulation_id"])
            if sim_id in private_sim_ids or sim_id not in public_sim_to_disc:
                continue
            topic = str(row["topic_key"])
            public_history_topics.add(topic)
            opinion_evolution.append(
                PublicOpinionEvolutionEntry(
                    discussion_id=public_sim_to_disc[sim_id],
                    topic_key=topic,
                    previous_stance=float(row["previous_stance"]),
                    new_stance=float(row["new_stance"]),
                    previous_certainty=float(row["previous_certainty"]),
                    new_certainty=float(row["new_certainty"]),
                    stance_changed=bool(row["stance_changed"]),
                    explanation=str(row["explanation"]),
                    recorded_at=_parse_utc(str(row["recorded_at"])),
                )
            )

        # 4. Verified beliefs: baseline seed or strictly verified public provenance.
        baseline_topic = defn.initial_opinion.topic_key
        beliefs: list[PublicBeliefSummary] = []
        for row in belief_rows:
            topic = str(row["topic_key"])
            raw_refs = [str(r) for r in json.loads(row["evidence_references_json"] or "[]")]
            if any(ref in private_evidence_ids for ref in raw_refs):
                continue
            verified_refs = [ref for ref in raw_refs if ref in public_evidence_ids]
            is_public_discussed = (
                topic in public_history_topics or topic in public_episode_topics
            ) and bool(verified_refs or topic in public_history_topics)
            is_unmodified_baseline = (
                topic == baseline_topic
                and not raw_refs
                and str(row["rationale"]) == defn.initial_opinion.position_summary
            )
            if not is_public_discussed and not is_unmodified_baseline:
                continue
            beliefs.append(
                PublicBeliefSummary(
                    topic_key=topic,
                    stance=float(row["stance"]),
                    certainty=float(row["certainty"]),
                    rationale=str(row["rationale"]),
                    source="public_discussion" if is_public_discussed else "baseline",
                    evidence_count=len(verified_refs),
                    updated_at=_parse_utc(str(row["updated_at"])),
                )
            )

        # 5. Verified public relationships (only peers sharing verified public discussions).
        relationships: list[PublicRelationshipSummary] = []
        for row in rel_rows:
            target = str(row["target_handle"])
            allowed_topics = co_participant_topics.get(target)
            if not allowed_topics:
                continue
            raw_notes = [str(n) for n in json.loads(row["notes_json"] or "[]")]
            safe_notes = [
                note
                for note in raw_notes
                if any(note.startswith(f"Public exchange on {t} ") for t in allowed_topics)
            ]
            relationships.append(
                PublicRelationshipSummary(
                    target_handle=target,
                    familiarity=float(row["familiarity"]),
                    trust=float(row["trust"]),
                    respect=float(row["respect"]),
                    affinity=float(row["affinity"]),
                    interaction_count=int(row["interaction_count"]),
                    last_interaction_at=_parse_utc(str(row["last_interaction_at"])),
                    notes=safe_notes,
                )
            )

        return PublicInhabitantState(
            handle=defn.profile.handle,
            display_name=defn.profile.display_name,
            beliefs=beliefs,
            opinion_evolution=opinion_evolution,
            episodic_memories=episodic_memories,
            semantic_memories=semantic_memories,
            relationships=relationships,
        )

    def check_database_health(self) -> DatabaseHealthStatus:
        """Probe SQLite connectivity and writability without exposing filesystem paths."""
        try:
            with self._lock:
                self._conn.execute("SELECT 1").fetchone()
                query_only = self._conn.execute("PRAGMA query_only").fetchone()
                if query_only is not None and int(query_only[0]) != 0:
                    return "read_only"
                if self._conn.in_transaction:
                    return "available"
                try:
                    self._conn.execute("BEGIN IMMEDIATE")
                    self._conn.execute("ROLLBACK")
                except sqlite3.OperationalError as exc:
                    lowered = str(exc).lower()
                    if "readonly" in lowered or "read-only" in lowered:
                        return "read_only"
                    return "unavailable"
        except sqlite3.Error:
            return "unavailable"
        return "available"

    def get_usage_diagnostics_summary(
        self,
        *,
        recent_limit: int = 100,
    ) -> UsageDiagnosticsSummary:
        """Aggregate recent model_usage_ledger telemetry safely without prompt or identity data."""
        bounded_limit = max(1, min(int(recent_limit), 500))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT
                    provider,
                    latency_ms,
                    input_tokens,
                    output_tokens,
                    status,
                    created_at
                FROM model_usage_ledger
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (bounded_limit,),
            ).fetchall()

        if not rows:
            return UsageDiagnosticsSummary(
                recent_window_limit=bounded_limit,
                total_calls=0,
                ok_calls=0,
                error_calls=0,
                avg_latency_ms=None,
                median_latency_ms=None,
                max_latency_ms=None,
                total_input_tokens=0,
                total_output_tokens=0,
                latest_recorded_at=None,
                by_provider=[],
            )

        latencies: list[float] = []
        ok_calls = 0
        error_calls = 0
        total_input_tokens = 0
        total_output_tokens = 0
        provider_buckets: dict[str, list[sqlite3.Row]] = {}

        for row in rows:
            provider = str(row["provider"])
            status_val = str(row["status"])
            latency = max(0.0, float(row["latency_ms"]))
            latencies.append(latency)
            total_input_tokens += max(0, int(row["input_tokens"]))
            total_output_tokens += max(0, int(row["output_tokens"]))
            if status_val == "ok":
                ok_calls += 1
            else:
                error_calls += 1
            provider_buckets.setdefault(provider, []).append(row)

        by_provider: list[UsageProviderSummary] = []
        for provider, p_rows in sorted(provider_buckets.items()):
            p_latencies = [max(0.0, float(r["latency_ms"])) for r in p_rows]
            p_ok = sum(1 for r in p_rows if str(r["status"]) == "ok")
            p_err = len(p_rows) - p_ok
            by_provider.append(
                UsageProviderSummary(
                    provider=provider,
                    calls=len(p_rows),
                    ok_calls=p_ok,
                    error_calls=p_err,
                    avg_latency_ms=round(sum(p_latencies) / len(p_latencies), 2),
                    max_latency_ms=round(max(p_latencies), 2),
                    input_tokens=sum(max(0, int(r["input_tokens"])) for r in p_rows),
                    output_tokens=sum(max(0, int(r["output_tokens"])) for r in p_rows),
                )
            )

        return UsageDiagnosticsSummary(
            recent_window_limit=bounded_limit,
            total_calls=len(rows),
            ok_calls=ok_calls,
            error_calls=error_calls,
            avg_latency_ms=round(sum(latencies) / len(latencies), 2),
            median_latency_ms=round(statistics.median(latencies), 2),
            max_latency_ms=round(max(latencies), 2),
            total_input_tokens=total_input_tokens,
            total_output_tokens=total_output_tokens,
            latest_recorded_at=_parse_utc(str(rows[0]["created_at"])),
            by_provider=by_provider,
        )
