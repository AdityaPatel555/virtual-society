"""Deterministic conversation graph routing, author IDs, and branch context isolation."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from virtual_society.cognition.intent import (
    is_acknowledgment_message,
    normalize_topic_token,
    strip_mention_tokens,
)
from virtual_society.cognition.memory import tokenize_keywords
from virtual_society.cognition.population import INHABITANTS_BY_HANDLE, INHABITANTS_BY_ID
from virtual_society.cognition.schemas import ConversationScope

_BROADCAST_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\beveryone\b", re.IGNORECASE),
    re.compile(r"\beverybody\b", re.IGNORECASE),
    re.compile(r"\banyone\s+else\b", re.IGNORECASE),
    re.compile(r"\banyone\b", re.IGNORECASE),
    re.compile(r"\banybody\b", re.IGNORECASE),
    re.compile(r"\byou\s+all\b", re.IGNORECASE),
    re.compile(r"\ball\s+of\s+you\b", re.IGNORECASE),
    re.compile(r"\byou\s+guys\b", re.IGNORECASE),
    re.compile(r"\by'?all\b", re.IGNORECASE),
    re.compile(r"\bfolks\b", re.IGNORECASE),
    re.compile(r"\bthe\s+(?:whole\s+)?group\b", re.IGNORECASE),
    re.compile(r"\bwhat\s+do\s+others\b", re.IGNORECASE),
    re.compile(r"\brest\s+of\s+you\b", re.IGNORECASE),
)

_CONTINUATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\bthat\s+(?:point|idea|part|one|stuff|thing|approach|take|reply)\b", re.IGNORECASE
    ),
    re.compile(r"\bwhat\s+(?:about|of)\s+(?:you|yours|that|this|those|it)\b", re.IGNORECASE),
    re.compile(r"\b(?:how\s+about\s+you|and\s+you)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:tell\s+me\s+more|say\s+more|go\s+on|keep\s+going|expand\s+on\s+that)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:what\s+you\s+said|you\s+mentioned|you\s+said)\b", re.IGNORECASE),
    re.compile(
        r"\bcan\s+you\s+(?:explain|elaborate|clarify|give\s+an\s+example|unpack)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:why\s+do\s+you|why\s+is\s+that|why\s+does\s+that|"
        r"how\s+is\s+that|how\s+does\s+that|how\s+so)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bcan\s+i\s+have\s+some\b", re.IGNORECASE),
)

_TOPIC_PIVOT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bby\s+the\s+way\b", re.IGNORECASE),
    re.compile(r"\bbtw\b", re.IGNORECASE),
    re.compile(r"\bon\s+(?:another|a\s+different|a\s+separate)\s+note\b", re.IGNORECASE),
    re.compile(r"\bswitching\s+gears\b", re.IGNORECASE),
    re.compile(r"\bchang(?:e|ing)\s+(?:the\s+)?subject\b", re.IGNORECASE),
    re.compile(r"\b(?:new|different|separate|unrelated)\s+(?:topic|question)\b", re.IGNORECASE),
    re.compile(r"\boff[\s-]+topic\b", re.IGNORECASE),
    re.compile(r"\b(?:totally|completely)\s+(?:unrelated|different)\b", re.IGNORECASE),
    re.compile(r"\brandom\s+question\b", re.IGNORECASE),
)

_CONTRAST_PIVOT_PREFIX_RE = re.compile(
    r"^(?:no[,.\s!—-]+|nope[,.\s!]+|actually[,.\s!]+|instead[,.\s!]+|"
    r"forget\s+that|never\s+mind)",
    re.IGNORECASE,
)

_CONVERSATIONAL_FILLER_TOKENS: frozenset[str] = frozenset(
    {
        "about",
        "actually",
        "agree",
        "also",
        "already",
        "always",
        "another",
        "any",
        "anyone",
        "anything",
        "ask",
        "asked",
        "back",
        "because",
        "been",
        "before",
        "being",
        "best",
        "better",
        "bit",
        "both",
        "but",
        "came",
        "come",
        "cool",
        "could",
        "did",
        "does",
        "doing",
        "done",
        "each",
        "else",
        "even",
        "ever",
        "every",
        "explain",
        "fair",
        "feel",
        "few",
        "find",
        "first",
        "follow",
        "from",
        "get",
        "give",
        "goes",
        "going",
        "good",
        "got",
        "great",
        "had",
        "has",
        "have",
        "hear",
        "heard",
        "here",
        "hey",
        "hi",
        "idea",
        "into",
        "its",
        "just",
        "keep",
        "kind",
        "know",
        "last",
        "less",
        "like",
        "little",
        "look",
        "lot",
        "made",
        "make",
        "many",
        "maybe",
        "mean",
        "more",
        "most",
        "much",
        "must",
        "need",
        "never",
        "new",
        "next",
        "nice",
        "not",
        "now",
        "oh",
        "ohh",
        "ohhh",
        "ok",
        "okay",
        "one",
        "only",
        "other",
        "others",
        "our",
        "out",
        "over",
        "own",
        "part",
        "people",
        "please",
        "point",
        "pretty",
        "probably",
        "question",
        "quite",
        "rather",
        "really",
        "right",
        "said",
        "same",
        "say",
        "see",
        "seem",
        "share",
        "since",
        "some",
        "someone",
        "something",
        "still",
        "such",
        "sure",
        "take",
        "talk",
        "tell",
        "than",
        "thank",
        "thanks",
        "that",
        "the",
        "then",
        "there",
        "these",
        "thing",
        "think",
        "this",
        "those",
        "though",
        "thought",
        "through",
        "time",
        "today",
        "tonight",
        "told",
        "too",
        "true",
        "try",
        "two",
        "unpack",
        "until",
        "very",
        "wait",
        "want",
        "was",
        "way",
        "weekend",
        "well",
        "were",
        "which",
        "who",
        "why",
        "will",
        "without",
        "work",
        "worked",
        "working",
        "would",
        "yeah",
        "yes",
        "yet",
        "your",
        "yours",
    }
)

_TITLE_PREFIXES = frozenset({"dr", "dr.", "prof", "prof.", "mr", "mr.", "ms", "ms."})


class GraphMessage(Protocol):
    """Minimal read-only message shape accepted by graph routing and partitioning."""

    @property
    def id(self) -> str: ...

    @property
    def discussion_id(self) -> str: ...

    @property
    def sequence_number(self) -> int: ...

    @property
    def author_handle(self) -> str: ...

    @property
    def author_type(self) -> str: ...

    @property
    def content(self) -> str: ...

    @property
    def phase(self) -> str: ...

    @property
    def author_id(self) -> str | None: ...

    @property
    def thread_id(self) -> str | None: ...

    @property
    def reply_to_message_id(self) -> str | None: ...

    @property
    def conversation_scope(self) -> ConversationScope: ...

    @property
    def addressed_agent_ids(self) -> Sequence[str]: ...

    @property
    def recipient_agent_ids(self) -> Sequence[str]: ...

    @property
    def event_type(self) -> str: ...


@dataclass(frozen=True, slots=True)
class BranchRouteDecision:
    """Backend-owned graph placement and target recipients for a new message."""

    thread_id: str
    reply_to_message_id: str | None
    conversation_scope: ConversationScope
    addressed_agent_ids: tuple[str, ...]
    recipient_agent_ids: tuple[str, ...]
    event_type: str


@dataclass(frozen=True, slots=True)
class ConversationContextPartition:
    """Branch-isolated slice of discussion messages with zero cross-branch leakage."""

    discussion_id: str
    target_thread_id: str
    is_sub_branch: bool
    root_message: GraphMessage | None
    main_messages: tuple[GraphMessage, ...]
    branch_messages: tuple[GraphMessage, ...]
    parent_message: GraphMessage | None
    branch_participant_handles: tuple[str, ...]
    ancestor_messages: tuple[GraphMessage, ...] = ()


def author_id_for_handle(
    handle: str,
    *,
    author_type: str | None = None,
    handle_to_id: Mapping[str, str] | None = None,
) -> str:
    """Resolve a canonical participant handle to its stable backend author identifier."""
    normalized = handle.strip()
    lowered = normalized.lower()
    if lowered == "you":
        return "human:you"

    if handle_to_id is not None:
        if normalized in handle_to_id:
            return str(handle_to_id[normalized])
        for key, value in handle_to_id.items():
            if key.lower() == lowered:
                return str(value)

    defn = INHABITANTS_BY_HANDLE.get(normalized) or INHABITANTS_BY_HANDLE.get(lowered)
    if defn is not None:
        return str(defn.profile.agent_id)

    if author_type == "human":
        return f"human:{lowered}"
    return normalized


def handle_for_author_id(author_id: str) -> str | None:
    """Resolve a persisted backend author ID back to a handle when known."""
    cleaned = author_id.strip()
    if not cleaned:
        return None
    if cleaned.startswith("human:"):
        return cleaned.removeprefix("human:")
    try:
        agent_uuid = UUID(cleaned)
    except ValueError:
        return None
    defn = INHABITANTS_BY_ID.get(agent_uuid)
    return defn.profile.handle if defn is not None else None


def _canonical_handles(handles: Sequence[str]) -> tuple[str, ...]:
    by_lower = {handle.lower(): handle for handle in INHABITANTS_BY_HANDLE}
    ordered: list[str] = []
    seen: set[str] = set()
    for raw in handles:
        canonical = by_lower.get(raw.strip().lower())
        if canonical and canonical not in seen:
            seen.add(canonical)
            ordered.append(canonical)
    return tuple(ordered)


def _ids_for_handles(handles: Sequence[str]) -> tuple[str, ...]:
    return tuple(author_id_for_handle(handle) for handle in _canonical_handles(handles))


def _dedupe_ids(ids: Sequence[str], *, exclude: str | None = None) -> tuple[str, ...]:
    ordered: list[str] = []
    seen: set[str] = set()
    for item in ids:
        if not item or item == exclude or item in seen:
            continue
        seen.add(item)
        ordered.append(item)
    return tuple(ordered)


def _find_root_message(messages: Sequence[GraphMessage]) -> GraphMessage | None:
    for msg in messages:
        if msg.phase == "question":
            return msg
    return messages[0] if messages else None


def _effective_thread_id(msg: GraphMessage, discussion_id: str) -> str:
    return msg.thread_id or discussion_id


def _message_author_id(msg: GraphMessage) -> str:
    return msg.author_id or author_id_for_handle(msg.author_handle, author_type=msg.author_type)


def _branch_addressed_set(branch_messages: Sequence[GraphMessage]) -> set[str]:
    addressed: set[str] = set()
    for msg in branch_messages:
        addressed.update(msg.addressed_agent_ids)
    return addressed


def _branch_inhabitant_ids(branch_messages: Sequence[GraphMessage]) -> tuple[str, ...]:
    collected: list[str] = []
    for msg in branch_messages:
        collected.extend(msg.addressed_agent_ids)
        if msg.author_type == "inhabitant":
            collected.append(_message_author_id(msg))
        for recipient_id in msg.recipient_agent_ids:
            if not recipient_id.startswith("human:"):
                collected.append(recipient_id)
    return _dedupe_ids(collected)


def _handles_referenced_by_name(text: str) -> set[str]:
    """Detect bare inhabitant first-name or handle references using whole-word boundaries."""
    lowered = text.lower()
    if not lowered.strip():
        return set()
    matched: set[str] = set()
    for handle, defn in INHABITANTS_BY_HANDLE.items():
        tokens = [
            part.strip(".,")
            for part in defn.profile.display_name.lower().split()
            if part.strip(".,") not in _TITLE_PREFIXES
        ]
        aliases = {handle.lower()}
        if tokens:
            aliases.add(tokens[0])
        if any(re.search(rf"\b{re.escape(alias)}\b", lowered) for alias in aliases):
            matched.add(handle)
    return matched


def _has_broadcast_marker(text: str) -> bool:
    return any(pattern.search(text) for pattern in _BROADCAST_PATTERNS)


def substantive_topic_tokens(text: str) -> set[str]:
    """Extract normalized domain/topic tokens while ignoring conversational filler words."""
    stripped = strip_mention_tokens(text)
    normalized: set[str] = set()
    for raw in tokenize_keywords(stripped):
        norm = normalize_topic_token(raw)
        if raw in _CONVERSATIONAL_FILLER_TOKENS or norm in _CONVERSATIONAL_FILLER_TOKENS:
            continue
        if len(norm) >= 2:
            normalized.add(norm)
    return normalized


def has_topic_pivot_marker(text: str) -> bool:
    """Return True when text contains an explicit topic-switch phrase."""
    cleaned = strip_mention_tokens(text)
    return any(pattern.search(cleaned) for pattern in _TOPIC_PIVOT_PATTERNS)


def is_divergent_topic_shift(
    trigger_text: str,
    prior_messages: Sequence[object],
) -> bool:
    """Return True when ``trigger_text`` shifts away from ``prior_messages`` cleanly."""
    if not prior_messages:
        return False
    cleaned = strip_mention_tokens(trigger_text).strip()
    if not cleaned or is_acknowledgment_message(cleaned):
        return False
    if any(pattern.search(cleaned) for pattern in _CONTINUATION_PATTERNS):
        return False

    query_tokens = substantive_topic_tokens(cleaned)
    prior_tokens: set[str] = set()
    for msg in prior_messages:
        if getattr(msg, "phase", None) == "question":
            continue
        msg_content = str(getattr(msg, "content", ""))
        if msg_content:
            prior_tokens.update(substantive_topic_tokens(msg_content))

    if query_tokens & prior_tokens:
        return False
    if has_topic_pivot_marker(cleaned) or _CONTRAST_PIVOT_PREFIX_RE.match(cleaned):
        return len(query_tokens) >= 1
    return len(query_tokens) >= 3


def is_branch_topic_continuation(
    content: str,
    branch_messages: Sequence[GraphMessage],
) -> bool:
    """Return True when ``content`` continues ``branch_messages`` rather than switching topics."""
    if not branch_messages:
        return False
    cleaned = strip_mention_tokens(content)
    if not cleaned:
        return True
    if has_topic_pivot_marker(cleaned):
        return False
    if is_acknowledgment_message(cleaned):
        return True

    query_tokens = substantive_topic_tokens(cleaned)
    branch_tokens: set[str] = set()
    for msg in branch_messages:
        if msg.phase == "question":
            continue
        branch_tokens.update(substantive_topic_tokens(msg.content))

    if (
        _CONTRAST_PIVOT_PREFIX_RE.match(cleaned)
        and query_tokens
        and not (query_tokens & branch_tokens)
    ):
        return False
    if query_tokens & branch_tokens:
        return True
    if any(pattern.search(cleaned) for pattern in _CONTINUATION_PATTERNS):
        return True
    return len(query_tokens) < 3


def is_topic_switched_from_op(
    trigger_text: str,
    op_text: str,
    *,
    branch_messages: Sequence[object] = (),
) -> bool:
    """Return True when a follow-up or sub-branch has pivoted away from the OP topic."""
    cleaned = strip_mention_tokens(trigger_text)
    if not cleaned:
        return False
    if has_topic_pivot_marker(cleaned):
        return True

    op_tokens = substantive_topic_tokens(op_text)
    if not op_tokens:
        return False

    active_tokens = set(substantive_topic_tokens(cleaned))
    for msg in branch_messages:
        if getattr(msg, "phase", None) == "question":
            continue
        msg_content = str(getattr(msg, "content", ""))
        if msg_content:
            active_tokens.update(substantive_topic_tokens(msg_content))

    if active_tokens & op_tokens:
        return False
    return len(active_tokens) >= 3


def _is_branch_followup(
    content: str,
    branch_messages: Sequence[GraphMessage],
) -> bool:
    if not branch_messages or _has_broadcast_marker(content):
        return False

    branch_handles: set[str] = set()
    for agent_id in _branch_inhabitant_ids(branch_messages):
        resolved = handle_for_author_id(agent_id)
        if resolved:
            branch_handles.add(resolved)

    named_handles = _handles_referenced_by_name(content)
    if named_handles and not (named_handles <= branch_handles):
        return False

    if not is_branch_topic_continuation(content, branch_messages):
        return False

    has_human = any(msg.author_type == "human" for msg in branch_messages)
    if has_human:
        return True
    if named_handles & branch_handles:
        return True
    return any(pattern.search(content) for pattern in _CONTINUATION_PATTERNS)


def _group_sub_branches(
    messages: Sequence[GraphMessage],
    discussion_id: str,
) -> tuple[list[str], dict[str, list[GraphMessage]]]:
    """Return sub-branch thread IDs ordered from most recently active to oldest."""
    by_thread: dict[str, list[GraphMessage]] = {}
    recency_order: list[str] = []
    for msg in reversed(messages):
        tid = _effective_thread_id(msg, discussion_id)
        if tid == discussion_id:
            continue
        if tid not in by_thread:
            by_thread[tid] = []
            recency_order.append(tid)
        by_thread[tid].append(msg)
    for msgs in by_thread.values():
        msgs.reverse()
    return recency_order, by_thread


def resolve_human_comment_route(
    *,
    discussion_id: str,
    new_message_id: str,
    existing_messages: Sequence[GraphMessage],
    direct_handles: Sequence[str] = (),
    reply_to_message_id: str | None = None,
    content: str = "",
    recipient_handles: Sequence[str] = (),
    force_new_branch: bool = False,
) -> BranchRouteDecision:
    """Resolve graph placement and recipients for an incoming human comment."""
    addressed_ids = _ids_for_handles(direct_handles)
    addressed_set = set(addressed_ids)
    root = _find_root_message(existing_messages)
    root_id = root.id if root is not None else None
    msg_by_id = {msg.id: msg for msg in existing_messages}

    if reply_to_message_id is not None and reply_to_message_id in msg_by_id:
        parent = msg_by_id[reply_to_message_id]
        parent_tid = _effective_thread_id(parent, discussion_id)
        if addressed_ids:
            if parent_tid != discussion_id and not force_new_branch:
                branch_msgs = [
                    m
                    for m in existing_messages
                    if _effective_thread_id(m, discussion_id) == parent_tid
                ]
                branch_addressed = _branch_addressed_set(branch_msgs)
                branch_inhabitants = set(_branch_inhabitant_ids(branch_msgs))
                if branch_addressed == addressed_set or (
                    not branch_addressed and addressed_set <= branch_inhabitants
                ):
                    return BranchRouteDecision(
                        thread_id=parent_tid,
                        reply_to_message_id=parent.id,
                        conversation_scope="direct_mention",
                        addressed_agent_ids=addressed_ids,
                        recipient_agent_ids=addressed_ids,
                        event_type="direct_mention",
                    )
            return BranchRouteDecision(
                thread_id=new_message_id,
                reply_to_message_id=parent.id,
                conversation_scope="direct_mention",
                addressed_agent_ids=addressed_ids,
                recipient_agent_ids=addressed_ids,
                event_type="direct_mention",
            )

        if parent_tid != discussion_id:
            branch_msgs = [
                m for m in existing_messages if _effective_thread_id(m, discussion_id) == parent_tid
            ]
            return BranchRouteDecision(
                thread_id=parent_tid,
                reply_to_message_id=parent.id,
                conversation_scope="branch_reply",
                addressed_agent_ids=(),
                recipient_agent_ids=_branch_inhabitant_ids(branch_msgs),
                event_type="branch_reply",
            )
        if parent.author_type == "inhabitant" and parent.phase != "question":
            return BranchRouteDecision(
                thread_id=new_message_id,
                reply_to_message_id=parent.id,
                conversation_scope="branch_reply",
                addressed_agent_ids=(),
                recipient_agent_ids=(_message_author_id(parent),),
                event_type="branch_reply",
            )
        return BranchRouteDecision(
            thread_id=discussion_id,
            reply_to_message_id=parent.id,
            conversation_scope="general_discussion",
            addressed_agent_ids=(),
            recipient_agent_ids=_ids_for_handles(recipient_handles),
            event_type="human_comment",
        )

    recency_order, sub_branches = _group_sub_branches(existing_messages, discussion_id)
    latest_msg = existing_messages[-1] if existing_messages else None
    latest_tid = _effective_thread_id(latest_msg, discussion_id) if latest_msg else discussion_id

    if addressed_ids:
        if not force_new_branch:
            for tid in recency_order:
                branch_msgs = sub_branches[tid]
                if not is_branch_topic_continuation(content, branch_msgs):
                    continue
                branch_addressed = _branch_addressed_set(branch_msgs)
                if branch_addressed and branch_addressed == addressed_set:
                    return BranchRouteDecision(
                        thread_id=tid,
                        reply_to_message_id=branch_msgs[-1].id,
                        conversation_scope="direct_mention",
                        addressed_agent_ids=addressed_ids,
                        recipient_agent_ids=addressed_ids,
                        event_type="direct_mention",
                    )
                if (
                    tid == latest_tid
                    and not branch_addressed
                    and addressed_set <= set(_branch_inhabitant_ids(branch_msgs))
                ):
                    return BranchRouteDecision(
                        thread_id=tid,
                        reply_to_message_id=branch_msgs[-1].id,
                        conversation_scope="direct_mention",
                        addressed_agent_ids=addressed_ids,
                        recipient_agent_ids=addressed_ids,
                        event_type="direct_mention",
                    )

        return BranchRouteDecision(
            thread_id=new_message_id,
            reply_to_message_id=root_id,
            conversation_scope="direct_mention",
            addressed_agent_ids=addressed_ids,
            recipient_agent_ids=addressed_ids,
            event_type="direct_mention",
        )

    if latest_tid != discussion_id:
        branch_msgs = sub_branches[latest_tid]
        if _is_branch_followup(content, branch_msgs):
            return BranchRouteDecision(
                thread_id=latest_tid,
                reply_to_message_id=branch_msgs[-1].id,
                conversation_scope="branch_reply",
                addressed_agent_ids=(),
                recipient_agent_ids=_branch_inhabitant_ids(branch_msgs),
                event_type="branch_reply",
            )

    return BranchRouteDecision(
        thread_id=discussion_id,
        reply_to_message_id=root_id,
        conversation_scope="general_discussion",
        addressed_agent_ids=(),
        recipient_agent_ids=_ids_for_handles(recipient_handles),
        event_type="human_comment",
    )


def _infer_target_for_mention(
    messages: Sequence[GraphMessage],
    *,
    author_id: str,
) -> GraphMessage | None:
    for msg in reversed(messages):
        if msg.author_type == "human" and author_id in msg.addressed_agent_ids:
            return msg
    for msg in reversed(messages):
        if msg.author_type == "human" and msg.phase != "question":
            return msg
    return _find_root_message(messages)


def _infer_organic_target(
    messages: Sequence[GraphMessage],
    *,
    author_handle: str,
    content: str,
) -> GraphMessage | None:
    referenced = _handles_referenced_by_name(content) - {author_handle}
    if referenced:
        for msg in reversed(messages):
            if msg.author_handle in referenced and msg.phase != "question":
                return msg

    if messages:
        latest = messages[-1]
        if latest.phase != "question" and (
            latest.author_type == "human" or latest.author_handle != author_handle
        ):
            return latest

    for msg in reversed(messages):
        if msg.phase != "question" and msg.author_handle != author_handle:
            return msg
    return _find_root_message(messages)


def resolve_inhabitant_reply_route(
    *,
    discussion_id: str,
    new_message_id: str,
    author_handle: str,
    phase: str,
    existing_messages: Sequence[GraphMessage],
    target_message: GraphMessage | None = None,
    explicitly_mentioned: bool = False,
    addressed_handles: Sequence[str] = (),
    content: str = "",
) -> BranchRouteDecision:
    """Resolve graph placement and recipients for an inhabitant's Phase 1 or Phase 2 message."""
    author_id = author_id_for_handle(author_handle, author_type="inhabitant")
    addressed_ids = _ids_for_handles(addressed_handles)
    root = _find_root_message(existing_messages)
    root_id = root.id if root is not None else None

    if phase == "initial":
        return BranchRouteDecision(
            thread_id=discussion_id,
            reply_to_message_id=root_id,
            conversation_scope="general_discussion",
            addressed_agent_ids=(),
            recipient_agent_ids=(),
            event_type="initial_opinion",
        )

    target = target_message
    if target is None:
        if explicitly_mentioned:
            target = _infer_target_for_mention(existing_messages, author_id=author_id)
        else:
            target = _infer_organic_target(
                existing_messages,
                author_handle=author_handle,
                content=content,
            )

    if target is None or target.phase == "question":
        return BranchRouteDecision(
            thread_id=discussion_id,
            reply_to_message_id=target.id if target is not None else root_id,
            conversation_scope="general_discussion",
            addressed_agent_ids=addressed_ids,
            recipient_agent_ids=_dedupe_ids(addressed_ids, exclude=author_id),
            event_type="direct_reply" if explicitly_mentioned else "social_reply",
        )

    target_tid = _effective_thread_id(target, discussion_id)
    target_author_id = _message_author_id(target)
    recipients = _dedupe_ids((target_author_id, *addressed_ids), exclude=author_id)

    if explicitly_mentioned:
        return BranchRouteDecision(
            thread_id=target.thread_id or target.id,
            reply_to_message_id=target.id,
            conversation_scope="direct_mention",
            addressed_agent_ids=addressed_ids,
            recipient_agent_ids=recipients,
            event_type="direct_reply",
        )

    if target.author_type == "human":
        if target_tid != discussion_id:
            return BranchRouteDecision(
                thread_id=target_tid,
                reply_to_message_id=target.id,
                conversation_scope="branch_reply",
                addressed_agent_ids=addressed_ids,
                recipient_agent_ids=recipients,
                event_type="branch_reply",
            )
        return BranchRouteDecision(
            thread_id=discussion_id,
            reply_to_message_id=target.id,
            conversation_scope="general_discussion",
            addressed_agent_ids=addressed_ids,
            recipient_agent_ids=recipients,
            event_type="social_reply",
        )

    if target_tid == discussion_id:
        return BranchRouteDecision(
            thread_id=new_message_id,
            reply_to_message_id=target.id,
            conversation_scope="branch_reply",
            addressed_agent_ids=addressed_ids,
            recipient_agent_ids=recipients,
            event_type="branch_reply",
        )

    return BranchRouteDecision(
        thread_id=target_tid,
        reply_to_message_id=target.id,
        conversation_scope="branch_reply",
        addressed_agent_ids=addressed_ids,
        recipient_agent_ids=recipients,
        event_type="branch_reply",
    )


def partition_conversation_context(
    messages: Sequence[GraphMessage],
    *,
    thread_id: str,
    reply_to_message_id: str | None = None,
    discussion_id: str | None = None,
    include_root: bool = False,
    trigger_text: str | None = None,
) -> ConversationContextPartition:
    """Split messages into main thread and active sub-branch with zero cross-branch leakage."""
    resolved_discussion_id = (
        discussion_id or (messages[0].discussion_id if messages else "") or thread_id
    )
    target_thread_id = thread_id or resolved_discussion_id
    is_sub_branch = target_thread_id != resolved_discussion_id
    root_message = _find_root_message(messages)

    msg_by_id: dict[str, GraphMessage] = {msg.id: msg for msg in messages}
    ancestors_rev: list[GraphMessage] = []
    visited_ancestors: set[str] = set()
    cursor_id = reply_to_message_id
    active_trigger = trigger_text.strip() if trigger_text and trigger_text.strip() else ""
    for _ in range(6):
        if cursor_id is None or cursor_id in visited_ancestors:
            break
        visited_ancestors.add(cursor_id)
        candidate = msg_by_id.get(cursor_id)
        if candidate is None:
            break
        if candidate.phase != "question":
            cand_tid = _effective_thread_id(candidate, resolved_discussion_id)
            if (
                active_trigger
                and is_sub_branch
                and cand_tid != target_thread_id
                and is_divergent_topic_shift(active_trigger, (candidate,))
            ):
                break
            ancestors_rev.append(candidate)
        cursor_id = candidate.reply_to_message_id
    ancestor_messages = tuple(reversed(ancestors_rev))

    main_messages: list[GraphMessage] = []
    branch_messages: list[GraphMessage] = []
    seen_branch_ids: set[str] = set()
    if is_sub_branch:
        for anc in ancestor_messages:
            if anc.id not in seen_branch_ids:
                seen_branch_ids.add(anc.id)
                branch_messages.append(anc)

    for msg in messages:
        eff_tid = _effective_thread_id(msg, resolved_discussion_id)
        if eff_tid == resolved_discussion_id:
            if include_root or msg.phase != "question":
                main_messages.append(msg)
        elif is_sub_branch and eff_tid == target_thread_id and msg.id not in seen_branch_ids:
            seen_branch_ids.add(msg.id)
            branch_messages.append(msg)

    parent_message: GraphMessage | None = None
    if reply_to_message_id is not None:
        candidate = msg_by_id.get(reply_to_message_id)
        if candidate is not None:
            cand_tid = _effective_thread_id(candidate, resolved_discussion_id)
            if cand_tid == resolved_discussion_id or (
                is_sub_branch and (cand_tid == target_thread_id or candidate.id in seen_branch_ids)
            ):
                parent_message = candidate

    participant_source = branch_messages if is_sub_branch else main_messages
    participants: list[str] = []
    seen_handles: set[str] = set()
    for msg in participant_source:
        if msg.author_handle not in seen_handles:
            seen_handles.add(msg.author_handle)
            participants.append(msg.author_handle)
        for agent_id in (*msg.addressed_agent_ids, *msg.recipient_agent_ids):
            handle = handle_for_author_id(agent_id)
            if handle and handle not in seen_handles:
                seen_handles.add(handle)
                participants.append(handle)

    if parent_message is not None and parent_message.phase != "question":
        if parent_message.author_handle not in seen_handles:
            seen_handles.add(parent_message.author_handle)
            participants.append(parent_message.author_handle)

    return ConversationContextPartition(
        discussion_id=resolved_discussion_id,
        target_thread_id=target_thread_id,
        is_sub_branch=is_sub_branch,
        root_message=root_message,
        main_messages=tuple(main_messages),
        branch_messages=tuple(branch_messages),
        parent_message=parent_message,
        branch_participant_handles=tuple(participants),
        ancestor_messages=ancestor_messages,
    )
