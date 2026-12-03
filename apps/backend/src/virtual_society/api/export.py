"""Safe discussion export formatters (Markdown and JSON) for participant-visible content."""

import json
import re
from datetime import UTC, datetime
from typing import Literal

from virtual_society.cognition.population import INHABITANTS_BY_HANDLE
from virtual_society.persistence.repository import DiscussionMessageRecord, DiscussionRecord

ExportFormat = Literal["md", "json"]

_EXPORT_VERSION = 1


def normalize_export_format(raw_format: Literal["md", "markdown", "json"]) -> ExportFormat:
    """Normalize accepted query format values to canonical ``md`` or ``json``."""
    return "json" if raw_format == "json" else "md"


def _author_display_name(msg: DiscussionMessageRecord) -> str:
    if msg.author_type == "human":
        return "You"
    inhabitant = INHABITANTS_BY_HANDLE.get(msg.author_handle)
    return inhabitant.profile.display_name if inhabitant is not None else msg.author_handle


def _format_author_label(msg: DiscussionMessageRecord) -> str:
    if msg.author_type == "human":
        return "You (`u/you`)"
    inhabitant = INHABITANTS_BY_HANDLE.get(msg.author_handle)
    if inhabitant is not None:
        return f"{inhabitant.profile.display_name} (`@{msg.author_handle}`)"
    return f"`@{msg.author_handle}`"


def build_export_filename(record: DiscussionRecord, fmt: ExportFormat) -> str:
    """Build an ASCII-safe, human-meaningful filename from the discussion question and ID."""
    collapsed = re.sub(r"\s+", " ", record.question).strip().lower()
    ascii_slug = re.sub(r"[^a-z0-9]+", "-", collapsed).strip("-")
    if len(ascii_slug) > 48:
        ascii_slug = ascii_slug[:48].rstrip("-")
    if not ascii_slug:
        ascii_slug = "discussion"
    short_id = re.sub(r"[^a-zA-Z0-9_-]", "", record.id)[:8] or "export"
    ext = "json" if fmt == "json" else "md"
    return f"{ascii_slug}-{short_id}.{ext}"


def format_discussion_json(
    record: DiscussionRecord,
    *,
    exported_at: datetime | None = None,
) -> str:
    """Serialize participant-visible discussion metadata and ordered messages as JSON."""
    ts = (exported_at or datetime.now(UTC)).astimezone(UTC)
    payload = {
        "export_version": _EXPORT_VERSION,
        "exported_at": ts.isoformat(),
        "discussion": {
            "id": record.id,
            "question": record.question,
            "visibility": record.visibility,
            "status": record.status,
            "created_at": record.created_at.astimezone(UTC).isoformat(),
            "updated_at": record.updated_at.astimezone(UTC).isoformat(),
            "message_count": len(record.messages),
        },
        "messages": [
            {
                "id": msg.id,
                "sequence_number": msg.sequence_number,
                "author_handle": msg.author_handle,
                "author_display_name": _author_display_name(msg),
                "author_type": msg.author_type,
                "phase": msg.phase,
                "reply_to_message_id": msg.reply_to_message_id,
                "thread_id": msg.thread_id,
                "created_at": msg.created_at.astimezone(UTC).isoformat(),
                "content": msg.content,
            }
            for msg in sorted(
                record.messages, key=lambda m: (m.sequence_number, m.created_at, m.id)
            )
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def format_discussion_markdown(
    record: DiscussionRecord,
    *,
    exported_at: datetime | None = None,
) -> str:
    """Render participant-visible discussion metadata, OP, and nested replies as Markdown."""
    ts = (exported_at or datetime.now(UTC)).astimezone(UTC)
    ordered = sorted(record.messages, key=lambda m: (m.sequence_number, m.created_at, m.id))
    question_msgs = [m for m in ordered if m.phase == "question"]
    question_ids = {m.id for m in question_msgs}
    comments = [m for m in ordered if m.phase != "question"]
    comments_by_id = {m.id: m for m in comments}

    children_by_parent: dict[str, list[DiscussionMessageRecord]] = {}
    roots: list[DiscussionMessageRecord] = []
    for msg in comments:
        parent_id = msg.reply_to_message_id
        if parent_id and parent_id != msg.id and parent_id in comments_by_id:
            children_by_parent.setdefault(parent_id, []).append(msg)
        elif parent_id and parent_id in question_ids:
            roots.append(msg)
        else:
            roots.append(msg)

    one_line_title = re.sub(r"\s+", " ", record.question).strip() or "Virtual Society Discussion"
    lines: list[str] = [
        f"# {one_line_title}",
        "",
        f"- **Discussion ID:** `{record.id}`",
        f"- **Visibility:** {record.visibility.capitalize()}",
        f"- **Status:** `{record.status}`",
        f"- **Created:** {record.created_at.astimezone(UTC).isoformat()}",
        f"- **Updated:** {record.updated_at.astimezone(UTC).isoformat()}",
        f"- **Exported:** {ts.isoformat()}",
        "",
        "## Opening Question",
        "",
        f"**You (`u/you`)** · {record.created_at.astimezone(UTC).isoformat()}",
        "",
        record.question,
        "",
        "## Conversation",
        "",
    ]

    if not roots and not comments:
        lines.append("_No responses yet._")
        return "\n".join(lines) + "\n"

    visited: set[str] = set()

    def _render_branch(node: DiscussionMessageRecord, depth: int) -> None:
        if node.id in visited:
            return
        visited.add(node.id)
        indent = "  " * depth
        parent_note = ""
        if node.reply_to_message_id and node.reply_to_message_id in comments_by_id:
            parent_msg = comments_by_id[node.reply_to_message_id]
            parent_handle = (
                "u/you" if parent_msg.author_type == "human" else f"@{parent_msg.author_handle}"
            )
            parent_note = f" (replying to `{parent_handle}`)"
        lines.append(
            f"{indent}- **{_format_author_label(node)}** · "
            f"{node.created_at.astimezone(UTC).isoformat()}{parent_note}"
        )
        lines.append("")
        content_lines = node.content.splitlines() or [""]
        for content_line in content_lines:
            lines.append(f"{indent}  > {content_line}" if content_line else f"{indent}  >")
        lines.append("")
        for child in children_by_parent.get(node.id, []):
            _render_branch(child, depth + 1)

    for root in roots:
        _render_branch(root, 0)

    # Guard against hypothetical reply cycles by appending any unvisited nodes at root level.
    for fallback_msg in comments:
        if fallback_msg.id not in visited:
            _render_branch(fallback_msg, 0)

    return "\n".join(lines).rstrip() + "\n"
