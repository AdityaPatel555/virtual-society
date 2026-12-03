"""HTTP and SSE endpoints for discussions, human participation, and provider status."""

import sqlite3
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict, Field, field_validator

from virtual_society.api.export import (
    build_export_filename,
    format_discussion_json,
    format_discussion_markdown,
    normalize_export_format,
)
from virtual_society.cognition.population import AVAILABLE_HANDLES, INHABITANTS
from virtual_society.cognition.schemas import ConversationScope
from virtual_society.core.config import (
    diagnose_ollama_readiness,
    resolve_frontend_dist_dir,
    resolve_serve_frontend,
)
from virtual_society.gateway.router import ProviderStatusSnapshot
from virtual_society.orchestration.discussion import DiscussionService
from virtual_society.persistence.repository import (
    DatabaseHealthStatus,
    DiscussionAccessDeniedError,
    DiscussionMessageRecord,
    DiscussionNotFoundError,
    DiscussionRecord,
    DiscussionStatus,
    DiscussionSummary,
    InhabitantNotFoundError,
    PublicInhabitantState,
    Visibility,
)

DEFAULT_LOCAL_VIEWER_ID = "local-you"

router = APIRouter(prefix="/api/v1", tags=["discussions"])


class _APISchema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CreateDiscussionRequest(_APISchema):
    question: str = Field(min_length=1, max_length=2000)
    visibility: Visibility = "public"

    @field_validator("question")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("question must not be empty")
        return stripped


class CreateCommentRequest(_APISchema):
    content: str = Field(min_length=1, max_length=2000)
    reply_to_message_id: str | None = Field(default=None, max_length=128)

    @field_validator("content")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("content must not be empty")
        return stripped

    @field_validator("reply_to_message_id")
    @classmethod
    def _normalize_reply_to_message_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class MessageOut(_APISchema):
    id: str
    discussion_id: str
    sequence_number: int
    author_handle: str
    author_type: Literal["human", "inhabitant"]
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


class DiscussionSummaryOut(_APISchema):
    id: str
    question: str
    visibility: Visibility
    status: DiscussionStatus
    created_at: datetime
    updated_at: datetime
    comment_count: int = 0


class DiscussionListOut(_APISchema):
    items: list[DiscussionSummaryOut]


class DiscussionOut(_APISchema):
    id: str
    question: str
    visibility: Visibility
    status: DiscussionStatus
    created_at: datetime
    updated_at: datetime
    notice: str | None = None
    error: str | None = None
    messages: list[MessageOut]
    available_handles: list[str]
    last_event_seq: int = 0


class StopDiscussionOut(_APISchema):
    id: str
    status: DiscussionStatus


class ProviderStatusOut(_APISchema):
    local_available: bool
    local_models: list[str]
    free_cloud_providers: list[str]
    active_default_model: str | None
    fallback_active: bool
    fallback_notice: str | None
    zero_cost_enforced: Literal[True] = True
    ollama_reachable: bool
    configured_local_model: str | None = None
    configured_local_model_available: bool = False
    cloud_private_allowed: bool = False


class InhabitantCommunicationOut(_APISchema):
    formality: str
    typical_length: str
    rhythm_note: str
    epistemic_style: str


class InhabitantProfileOut(_APISchema):
    handle: str
    display_name: str
    occupation: str
    is_synthetic_ai: Literal[True] = True
    expertise: list[str]
    interests: list[str]
    core_values: list[str]
    knowledge_gaps: list[str]
    communication_style: InhabitantCommunicationOut


class InhabitantListOut(_APISchema):
    items: list[InhabitantProfileOut]


class PublicBeliefOut(_APISchema):
    topic_key: str
    stance: float
    certainty: float
    rationale: str
    source: Literal["baseline", "public_discussion"]
    evidence_count: int
    updated_at: datetime


class PublicOpinionEvolutionOut(_APISchema):
    discussion_id: str | None = None
    topic_key: str
    previous_stance: float
    new_stance: float
    previous_certainty: float
    new_certainty: float
    stance_changed: bool
    explanation: str
    recorded_at: datetime


class PublicEpisodicMemoryOut(_APISchema):
    memory_id: str
    discussion_id: str
    discussion_question: str
    topic_key: str
    summary: str
    keywords: list[str]
    importance: float
    created_at: datetime


class PublicSemanticMemoryOut(_APISchema):
    semantic_id: str
    topic_key: str
    conclusion: str
    confidence: float
    supporting_episode_count: int
    importance: float
    updated_at: datetime


class PublicRelationshipOut(_APISchema):
    target_handle: str
    familiarity: float
    trust: float
    respect: float
    affinity: float
    interaction_count: int
    last_interaction_at: datetime
    notes: list[str]


class InhabitantPublicStateOut(_APISchema):
    handle: str
    display_name: str
    is_synthetic_ai: Literal[True] = True
    beliefs: list[PublicBeliefOut]
    opinion_evolution: list[PublicOpinionEvolutionOut]
    episodic_memories: list[PublicEpisodicMemoryOut]
    semantic_memories: list[PublicSemanticMemoryOut]
    relationships: list[PublicRelationshipOut]


class ApplicationDiagnosticsOut(_APISchema):
    service: Literal["virtual-society-backend"] = "virtual-society-backend"
    version: str
    runtime_status: Literal["ready", "degraded"]
    database_status: DatabaseHealthStatus
    spa_serving_enabled: bool
    spa_dist_available: bool


class InferenceDiagnosticsOut(_APISchema):
    local_status: Literal["ready", "model_missing", "unreachable"]
    ollama_reachable: bool
    configured_local_model: str | None
    configured_local_model_available: bool
    installed_local_models: list[str]
    active_default_provider: Literal["ollama", "openrouter", "groq", "gemini"] | None
    active_default_model: str | None
    configured_free_cloud_providers: list[str]
    cloud_keys_live_verified: Literal[False] = False
    zero_cost_enforced: Literal[True] = True
    troubleshooting_hint: str | None = None


class UsageProviderSummaryOut(_APISchema):
    provider: str
    calls: int
    ok_calls: int
    error_calls: int
    avg_latency_ms: float | None = None
    max_latency_ms: float | None = None
    input_tokens: int
    output_tokens: int


class UsageDiagnosticsOut(_APISchema):
    status: Literal["available", "unavailable"]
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
    by_provider: list[UsageProviderSummaryOut] = Field(default_factory=list)


class PrivacyDiagnosticsOut(_APISchema):
    allow_cloud_private: bool
    private_local_only_enforced: bool
    policy_summary: str
    telemetry_redacted: Literal[True] = True


class DiagnosticsOut(_APISchema):
    generated_at: datetime
    application: ApplicationDiagnosticsOut
    inference: InferenceDiagnosticsOut
    recent_usage: UsageDiagnosticsOut
    privacy: PrivacyDiagnosticsOut


def get_discussion_service(request: Request) -> DiscussionService:
    """Resolve the active ``DiscussionService`` from ``app.state`` lazily."""
    service = getattr(request.app.state, "discussion_service", None)
    if service is None:
        service = DiscussionService()
        request.app.state.discussion_service = service
    return service


def _resolve_viewer_id(
    header_viewer_id: str | None,
    query_viewer_id: str | None = None,
) -> str:
    candidate = (query_viewer_id or header_viewer_id or "").strip()
    return candidate or DEFAULT_LOCAL_VIEWER_ID


def _parse_last_event_id(
    header_last_event_id: str | None,
    query_last_event_id: int | None,
) -> int:
    if query_last_event_id is not None and query_last_event_id >= 0:
        return query_last_event_id
    if header_last_event_id is not None:
        try:
            parsed = int(header_last_event_id.strip())
            if parsed >= 0:
                return parsed
        except ValueError:
            pass
    return 0


def _to_message_out(msg: DiscussionMessageRecord) -> MessageOut:
    return MessageOut(
        id=msg.id,
        discussion_id=msg.discussion_id,
        sequence_number=msg.sequence_number,
        author_handle=msg.author_handle,
        author_type=msg.author_type,
        content=msg.content,
        phase=msg.phase,
        created_at=msg.created_at,
        author_id=msg.author_id,
        visibility=msg.visibility,
        event_type=msg.event_type,
        reply_to_message_id=msg.reply_to_message_id,
        thread_id=msg.thread_id,
        addressed_agent_ids=list(msg.addressed_agent_ids),
        recipient_agent_ids=list(msg.recipient_agent_ids),
        conversation_scope=msg.conversation_scope,
    )


def _to_discussion_out(record: DiscussionRecord, *, last_event_seq: int) -> DiscussionOut:
    return DiscussionOut(
        id=record.id,
        question=record.question,
        visibility=record.visibility,
        status=record.status,
        created_at=record.created_at,
        updated_at=record.updated_at,
        notice=record.notice,
        error=record.error,
        messages=[_to_message_out(m) for m in record.messages],
        available_handles=list(AVAILABLE_HANDLES),
        last_event_seq=last_event_seq,
    )


def _map_repo_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (DiscussionNotFoundError, InhabitantNotFoundError)):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, DiscussionAccessDeniedError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.get("/providers/status", response_model=ProviderStatusOut)
async def get_providers_status(request: Request) -> ProviderStatusOut:
    """Return zero-cost provider readiness without revealing secrets."""
    service = get_discussion_service(request)
    snap = await service.get_provider_status()
    ollama_reachable = (
        snap.ollama_reachable if snap.ollama_reachable is not None else snap.local_available
    )
    configured_local_model = snap.configured_local_model
    if configured_local_model is None and snap.local_available and not snap.free_cloud_providers:
        configured_local_model = snap.active_default_model or (
            snap.local_models[0] if snap.local_models else None
        )
    configured_local_model_available = (
        snap.configured_local_model_available
        if snap.configured_local_model_available is not None
        else (snap.local_available and bool(snap.local_models))
    )
    return ProviderStatusOut(
        local_available=snap.local_available,
        local_models=list(snap.local_models),
        free_cloud_providers=list(snap.free_cloud_providers),
        active_default_model=snap.active_default_model,
        fallback_active=snap.fallback_active,
        fallback_notice=snap.fallback_notice,
        zero_cost_enforced=True,
        ollama_reachable=ollama_reachable,
        configured_local_model=configured_local_model,
        configured_local_model_available=configured_local_model_available,
        cloud_private_allowed=snap.cloud_private_allowed,
    )


@router.get("/diagnostics", response_model=DiagnosticsOut)
async def get_runtime_diagnostics(request: Request) -> DiagnosticsOut:
    """Return redacted local runtime health, inference readiness, and recent usage stats."""
    service = get_discussion_service(request)
    snap = await service.get_provider_status()
    ollama_reachable = (
        snap.ollama_reachable if snap.ollama_reachable is not None else snap.local_available
    )
    configured_local_model = snap.configured_local_model
    if configured_local_model is None and snap.local_available and not snap.free_cloud_providers:
        configured_local_model = snap.active_default_model or (
            snap.local_models[0] if snap.local_models else None
        )
    configured_local_model_available = (
        snap.configured_local_model_available
        if snap.configured_local_model_available is not None
        else (snap.local_available and bool(snap.local_models))
    )
    normalized_snap = ProviderStatusSnapshot(
        local_available=snap.local_available,
        local_models=snap.local_models,
        free_cloud_providers=snap.free_cloud_providers,
        active_default_model=snap.active_default_model,
        fallback_active=snap.fallback_active,
        fallback_notice=snap.fallback_notice,
        zero_cost_enforced=True,
        ollama_reachable=ollama_reachable,
        configured_local_model=configured_local_model or "qwen3.5:9b",
        configured_local_model_available=configured_local_model_available,
        cloud_private_allowed=snap.cloud_private_allowed,
    )
    ollama_diag = diagnose_ollama_readiness(normalized_snap)

    try:
        db_status = service.check_database_health()
    except Exception:
        db_status = "unavailable"

    usage_status: Literal["available", "unavailable"] = "available"
    recent_window_limit = 100
    total_calls = 0
    ok_calls = 0
    error_calls = 0
    avg_latency_ms: float | None = None
    median_latency_ms: float | None = None
    max_latency_ms: float | None = None
    total_input_tokens = 0
    total_output_tokens = 0
    latest_recorded_at: datetime | None = None
    by_provider: list[UsageProviderSummaryOut] = []

    if db_status == "unavailable":
        usage_status = "unavailable"
    else:
        try:
            usage = service.get_usage_diagnostics_summary(recent_limit=recent_window_limit)
            recent_window_limit = usage.recent_window_limit
            total_calls = usage.total_calls
            ok_calls = usage.ok_calls
            error_calls = usage.error_calls
            avg_latency_ms = usage.avg_latency_ms
            median_latency_ms = usage.median_latency_ms
            max_latency_ms = usage.max_latency_ms
            total_input_tokens = usage.total_input_tokens
            total_output_tokens = usage.total_output_tokens
            latest_recorded_at = usage.latest_recorded_at
            by_provider = [
                UsageProviderSummaryOut(
                    provider=item.provider,
                    calls=item.calls,
                    ok_calls=item.ok_calls,
                    error_calls=item.error_calls,
                    avg_latency_ms=item.avg_latency_ms,
                    max_latency_ms=item.max_latency_ms,
                    input_tokens=item.input_tokens,
                    output_tokens=item.output_tokens,
                )
                for item in usage.by_provider
            ]
        except (sqlite3.Error, RuntimeError):
            usage_status = "unavailable"

    state_spa_enabled = getattr(request.app.state, "spa_serving_enabled", None)
    spa_serving_enabled = (
        state_spa_enabled if isinstance(state_spa_enabled, bool) else resolve_serve_frontend()
    )
    state_spa_available = getattr(request.app.state, "spa_dist_available", None)
    if isinstance(state_spa_available, bool):
        spa_dist_available = state_spa_available
    else:
        spa_dist_available = bool(
            spa_serving_enabled and (resolve_frontend_dist_dir() / "index.html").is_file()
        )

    active_default_provider: Literal["ollama", "openrouter", "groq", "gemini"] | None = None
    if snap.free_cloud_providers:
        first_cloud = snap.free_cloud_providers[0]
        if first_cloud in {"openrouter", "groq", "gemini"}:
            active_default_provider = cast(
                Literal["ollama", "openrouter", "groq", "gemini"],
                first_cloud,
            )
    elif configured_local_model_available or snap.local_available:
        active_default_provider = "ollama"

    if db_status != "available":
        runtime_status: Literal["ready", "degraded"] = "degraded"
    elif ollama_diag.status == "ready" or bool(snap.free_cloud_providers):
        runtime_status = "ready"
    else:
        runtime_status = "degraded"

    troubleshooting_hint: str | None = None
    if db_status == "unavailable":
        troubleshooting_hint = (
            "SQLite database is unavailable. Check VIRTUAL_SOCIETY_DB_PATH permissions "
            "and disk availability."
        )
    elif db_status == "read_only":
        troubleshooting_hint = (
            "SQLite database is read-only. Existing discussions remain readable, "
            "but new discussions cannot be saved."
        )
    elif ollama_diag.status != "ready":
        troubleshooting_hint = ollama_diag.message

    allow_cloud_private = bool(snap.cloud_private_allowed)
    policy_summary = (
        "Cloud fallback for private discussions is enabled by explicit opt-in "
        "(VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE=true)."
        if allow_cloud_private
        else "Private discussions stay local-only on Ollama unless "
        "VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE=true."
    )

    return DiagnosticsOut(
        generated_at=datetime.now(UTC),
        application=ApplicationDiagnosticsOut(
            version=str(getattr(request.app, "version", "0.1.0")),
            runtime_status=runtime_status,
            database_status=db_status,
            spa_serving_enabled=spa_serving_enabled,
            spa_dist_available=spa_dist_available,
        ),
        inference=InferenceDiagnosticsOut(
            local_status=ollama_diag.status,
            ollama_reachable=ollama_reachable,
            configured_local_model=configured_local_model,
            configured_local_model_available=configured_local_model_available,
            installed_local_models=list(snap.local_models),
            active_default_provider=active_default_provider,
            active_default_model=snap.active_default_model,
            configured_free_cloud_providers=list(snap.free_cloud_providers),
            troubleshooting_hint=troubleshooting_hint,
        ),
        recent_usage=UsageDiagnosticsOut(
            status=usage_status,
            recent_window_limit=recent_window_limit,
            total_calls=total_calls,
            ok_calls=ok_calls,
            error_calls=error_calls,
            avg_latency_ms=avg_latency_ms,
            median_latency_ms=median_latency_ms,
            max_latency_ms=max_latency_ms,
            total_input_tokens=total_input_tokens,
            total_output_tokens=total_output_tokens,
            latest_recorded_at=latest_recorded_at,
            by_provider=by_provider,
        ),
        privacy=PrivacyDiagnosticsOut(
            allow_cloud_private=allow_cloud_private,
            private_local_only_enforced=not allow_cloud_private,
            policy_summary=policy_summary,
        ),
    )


@router.get("/inhabitants", response_model=InhabitantListOut)
async def list_inhabitants() -> InhabitantListOut:
    """Return read-only public profiles for the ten canonical fictional inhabitants."""
    return InhabitantListOut(
        items=[
            InhabitantProfileOut(
                handle=defn.profile.handle,
                display_name=defn.profile.display_name,
                occupation=defn.profile.occupation,
                is_synthetic_ai=True,
                expertise=list(defn.profile.expertise),
                interests=list(defn.profile.interests),
                core_values=list(defn.profile.core_values),
                knowledge_gaps=list(defn.profile.knowledge_gaps),
                communication_style=InhabitantCommunicationOut(
                    formality=defn.profile.voice.formality,
                    typical_length=defn.communication.typical_length_band,
                    rhythm_note=defn.communication.rhythm_note,
                    epistemic_style=defn.personality.epistemic_style,
                ),
            )
            for defn in INHABITANTS
        ]
    )


def _to_public_state_out(state: PublicInhabitantState) -> InhabitantPublicStateOut:
    return InhabitantPublicStateOut(
        handle=state.handle,
        display_name=state.display_name,
        beliefs=[
            PublicBeliefOut(
                topic_key=b.topic_key,
                stance=b.stance,
                certainty=b.certainty,
                rationale=b.rationale,
                source=b.source,
                evidence_count=b.evidence_count,
                updated_at=b.updated_at,
            )
            for b in state.beliefs
        ],
        opinion_evolution=[
            PublicOpinionEvolutionOut(
                discussion_id=ev.discussion_id,
                topic_key=ev.topic_key,
                previous_stance=ev.previous_stance,
                new_stance=ev.new_stance,
                previous_certainty=ev.previous_certainty,
                new_certainty=ev.new_certainty,
                stance_changed=ev.stance_changed,
                explanation=ev.explanation,
                recorded_at=ev.recorded_at,
            )
            for ev in state.opinion_evolution
        ],
        episodic_memories=[
            PublicEpisodicMemoryOut(
                memory_id=ep.memory_id,
                discussion_id=ep.discussion_id,
                discussion_question=ep.discussion_question,
                topic_key=ep.topic_key,
                summary=ep.summary,
                keywords=list(ep.keywords),
                importance=ep.importance,
                created_at=ep.created_at,
            )
            for ep in state.episodic_memories
        ],
        semantic_memories=[
            PublicSemanticMemoryOut(
                semantic_id=sem.semantic_id,
                topic_key=sem.topic_key,
                conclusion=sem.conclusion,
                confidence=sem.confidence,
                supporting_episode_count=sem.supporting_episode_count,
                importance=sem.importance,
                updated_at=sem.updated_at,
            )
            for sem in state.semantic_memories
        ],
        relationships=[
            PublicRelationshipOut(
                target_handle=rel.target_handle,
                familiarity=rel.familiarity,
                trust=rel.trust,
                respect=rel.respect,
                affinity=rel.affinity,
                interaction_count=rel.interaction_count,
                last_interaction_at=rel.last_interaction_at,
                notes=list(rel.notes),
            )
            for rel in state.relationships
        ],
    )


@router.get("/inhabitants/{handle}/state", response_model=InhabitantPublicStateOut)
async def get_inhabitant_public_state(
    handle: str,
    request: Request,
) -> InhabitantPublicStateOut:
    """Return read-only public cognitive state (beliefs, memories, relationships)."""
    service = get_discussion_service(request)
    try:
        state = service.get_public_inhabitant_state(handle)
    except InhabitantNotFoundError as exc:
        raise _map_repo_error(exc) from exc
    return _to_public_state_out(state)


def _to_summary_list_out(summaries: list[DiscussionSummary]) -> DiscussionListOut:
    return DiscussionListOut(
        items=[
            DiscussionSummaryOut(
                id=item.id,
                question=item.question,
                visibility=item.visibility,
                status=item.status,
                created_at=item.created_at,
                updated_at=item.updated_at,
                comment_count=item.comment_count,
            )
            for item in summaries
        ]
    )


@router.get("/discussions", response_model=DiscussionListOut)
async def list_discussions(
    request: Request,
    x_viewer_id: Annotated[str | None, Header(alias="X-Viewer-Id")] = None,
) -> DiscussionListOut:
    """List discussions created by the caller's viewer ID."""
    viewer_id = _resolve_viewer_id(x_viewer_id)
    service = get_discussion_service(request)
    return _to_summary_list_out(service.list_discussions(viewer_id=viewer_id))


@router.get("/discussions/recent", response_model=DiscussionListOut)
async def list_recent_public_discussions(
    request: Request,
    limit: Annotated[int, Query(ge=1)] = 5,
    x_viewer_id: Annotated[str | None, Header(alias="X-Viewer-Id")] = None,
) -> DiscussionListOut:
    """List up to 5 recent public discussions for the caller's viewer ID."""
    viewer_id = _resolve_viewer_id(x_viewer_id)
    service = get_discussion_service(request)
    summaries = service.list_recent_public_discussions(
        viewer_id=viewer_id,
        limit=min(limit, 5),
    )
    return _to_summary_list_out(summaries)


@router.post(
    "/discussions",
    response_model=DiscussionOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_discussion(
    body: CreateDiscussionRequest,
    request: Request,
    x_viewer_id: Annotated[str | None, Header(alias="X-Viewer-Id")] = None,
) -> DiscussionOut:
    """Create a discussion and start isolated initial opinions + social debate."""
    viewer_id = _resolve_viewer_id(x_viewer_id)
    service = get_discussion_service(request)
    record = await service.create_discussion(
        creator_id=viewer_id,
        question=body.question,
        visibility=body.visibility,
    )
    last_seq = service.get_last_event_seq(record.id)
    return _to_discussion_out(record, last_event_seq=last_seq)


@router.get("/discussions/{discussion_id}", response_model=DiscussionOut)
async def get_discussion(
    discussion_id: str,
    request: Request,
    x_viewer_id: Annotated[str | None, Header(alias="X-Viewer-Id")] = None,
    viewer_id: Annotated[str | None, Query()] = None,
) -> DiscussionOut:
    """Fetch a discussion and its chronological messages with privacy enforcement."""
    resolved_viewer = _resolve_viewer_id(x_viewer_id, viewer_id)
    service = get_discussion_service(request)
    try:
        record = service.get_discussion(discussion_id, viewer_id=resolved_viewer)
    except (DiscussionNotFoundError, DiscussionAccessDeniedError) as exc:
        raise _map_repo_error(exc) from exc
    last_seq = service.get_last_event_seq(discussion_id)
    return _to_discussion_out(record, last_event_seq=last_seq)


@router.get("/discussions/{discussion_id}/export")
async def export_discussion(
    discussion_id: str,
    request: Request,
    export_format: Annotated[Literal["md", "markdown", "json"], Query(alias="format")] = "md",
    x_viewer_id: Annotated[str | None, Header(alias="X-Viewer-Id")] = None,
    viewer_id: Annotated[str | None, Query()] = None,
) -> Response:
    """Export participant-visible discussion content as Markdown or JSON."""
    resolved_viewer = _resolve_viewer_id(x_viewer_id, viewer_id)
    service = get_discussion_service(request)
    try:
        record = service.get_discussion(discussion_id, viewer_id=resolved_viewer)
    except (DiscussionNotFoundError, DiscussionAccessDeniedError) as exc:
        raise _map_repo_error(exc) from exc

    normalized = normalize_export_format(export_format)
    filename = build_export_filename(record, normalized)
    if normalized == "json":
        body = format_discussion_json(record)
        media_type = "application/json; charset=utf-8"
    else:
        body = format_discussion_markdown(record)
        media_type = "text/markdown; charset=utf-8"

    return Response(
        content=body,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


def _authorize_stream_access(
    discussion_id: str,
    request: Request,
    x_viewer_id: Annotated[str | None, Header(alias="X-Viewer-Id")] = None,
    viewer_id: Annotated[str | None, Query()] = None,
) -> str:
    """Validate discussion visibility BEFORE FastAPI enters SSE streaming."""
    resolved_viewer = _resolve_viewer_id(x_viewer_id, viewer_id)
    service = get_discussion_service(request)
    try:
        service.get_discussion(discussion_id, viewer_id=resolved_viewer)
    except (DiscussionNotFoundError, DiscussionAccessDeniedError) as exc:
        raise _map_repo_error(exc) from exc
    return resolved_viewer


@router.get("/discussions/{discussion_id}/stream", response_class=EventSourceResponse)
async def stream_discussion(
    discussion_id: str,
    request: Request,
    resolved_viewer: Annotated[str, Depends(_authorize_stream_access)],
    last_event_id_header: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    last_event_id: Annotated[int | None, Query()] = None,
) -> AsyncGenerator[ServerSentEvent, None]:
    """Stream real-time SSE events with ``Last-Event-ID`` replay and privacy check."""
    resume_seq = _parse_last_event_id(last_event_id_header, last_event_id)
    service = get_discussion_service(request)

    async for envelope in service.subscribe_events(
        discussion_id,
        viewer_id=resolved_viewer,
        last_event_id=resume_seq,
    ):
        if await request.is_disconnected():
            break
        if envelope.event == "__ping__":
            yield ServerSentEvent(comment="ping")
            continue
        yield ServerSentEvent(
            event=envelope.event,
            id=str(envelope.seq) if envelope.seq is not None else None,
            data=envelope.data,
        )


@router.post(
    "/discussions/{discussion_id}/comments",
    response_model=MessageOut,
    status_code=status.HTTP_201_CREATED,
)
async def post_human_comment(
    discussion_id: str,
    body: CreateCommentRequest,
    request: Request,
    x_viewer_id: Annotated[str | None, Header(alias="X-Viewer-Id")] = None,
) -> MessageOut:
    """Append a human comment (with optional ``@handle`` mentions) and trigger responses."""
    resolved_viewer = _resolve_viewer_id(x_viewer_id)
    service = get_discussion_service(request)
    try:
        msg = await service.add_human_comment(
            discussion_id,
            viewer_id=resolved_viewer,
            content=body.content,
            reply_to_message_id=body.reply_to_message_id,
        )
    except (DiscussionNotFoundError, DiscussionAccessDeniedError) as exc:
        raise _map_repo_error(exc) from exc
    return _to_message_out(msg)


@router.post("/discussions/{discussion_id}/stop", response_model=StopDiscussionOut)
async def stop_discussion(
    discussion_id: str,
    request: Request,
    x_viewer_id: Annotated[str | None, Header(alias="X-Viewer-Id")] = None,
) -> StopDiscussionOut:
    """Stop an active discussion cleanly."""
    resolved_viewer = _resolve_viewer_id(x_viewer_id)
    service = get_discussion_service(request)
    try:
        record = await service.stop_discussion(discussion_id, viewer_id=resolved_viewer)
    except (DiscussionNotFoundError, DiscussionAccessDeniedError) as exc:
        raise _map_repo_error(exc) from exc
    return StopDiscussionOut(id=record.id, status=record.status)


@router.post("/discussions/{discussion_id}/resume", response_model=DiscussionOut)
async def resume_discussion(
    discussion_id: str,
    request: Request,
    x_viewer_id: Annotated[str | None, Header(alias="X-Viewer-Id")] = None,
) -> DiscussionOut:
    """Resume a paused or stopped discussion cleanly."""
    resolved_viewer = _resolve_viewer_id(x_viewer_id)
    service = get_discussion_service(request)
    try:
        record = await service.resume_discussion(discussion_id, viewer_id=resolved_viewer)
    except (DiscussionNotFoundError, DiscussionAccessDeniedError) as exc:
        raise _map_repo_error(exc) from exc
    last_seq = service.get_last_event_seq(discussion_id)
    return _to_discussion_out(record, last_event_seq=last_seq)


@router.delete(
    "/discussions/{discussion_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_discussion(
    discussion_id: str,
    request: Request,
    x_viewer_id: Annotated[str | None, Header(alias="X-Viewer-Id")] = None,
) -> Response:
    """Cancel any active background execution and delete an owned discussion."""
    resolved_viewer = _resolve_viewer_id(x_viewer_id)
    service = get_discussion_service(request)
    try:
        await service.delete_discussion(discussion_id, viewer_id=resolved_viewer)
    except (DiscussionNotFoundError, DiscussionAccessDeniedError) as exc:
        raise _map_repo_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
