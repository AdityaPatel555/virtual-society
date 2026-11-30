"""Focused live qwen3.5:9b evaluation and quality checks for acknowledgment handling."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

import virtual_society.agents.schemas  # noqa: F401
from virtual_society.api.main import create_app
from virtual_society.cognition.graph import author_id_for_handle
from virtual_society.cognition.population import INHABITANTS_BY_HANDLE
from virtual_society.gateway.prompts import (
    MENTION_DECISION_JSON_SCHEMA,
    ThreadContextMessage,
    build_social_turn_prompt,
    parse_social_decision,
)
from virtual_society.gateway.router import (
    DEFAULT_OLLAMA_MODEL,
    ModelCallRequest,
    ModelRouter,
    ModelRouterConfig,
)
from virtual_society.orchestration.discussion import DiscussionService
from virtual_society.persistence.repository import SQLiteSocietyRepository

OUT_JSON = Path(__file__).with_name("v4_ack_live_eval.json")

_RETENTION_CLICHE_RE = re.compile(
    r"\b(?:"
    r"stick\s+around|we(?:'ll| will)\s+learn|how\s+much\s+we(?:'ll| will)?\s+learn|"
    r"glad\s+you(?:'re| are)\s+here|glad\s+you\s+joined|welcome\s+to|"
    r"keep\s+coming\s+back|hang\s+around|stay\s+tuned|explore\s+together|"
    r"join\s+us\s+more|hope\s+you\s+stay"
    r")\b",
    re.IGNORECASE,
)
_FORCED_STARTER_RE = re.compile(
    r"\b(?:"
    r"what\s+about\s+you|how\s+about\s+you|tell\s+me\s+(?:about|more)|"
    r"speaking\s+of|by\s+the\s+way|have\s+you\s+ever|do\s+you\s+usually|"
    r"curious\s+(?:what|how|if)|what(?:'s| is)\s+your\s+favorite"
    r")\b",
    re.IGNORECASE,
)
_ASSISTANT_SLOP_RE = re.compile(
    r"\b(?:"
    r"great\s+question|thank\s+you\s+for\s+sharing|i\s+appreciate\s+your|"
    r"let(?:'s| us)\s+explore|as\s+an\s+ai|that(?:'s| is)\s+an\s+important\s+point"
    r")\b",
    re.IGNORECASE,
)
_SCENARIO_B_LEAK_RE = re.compile(
    r"\b(?:hatchback|car|cars|tune|tuning|tune-up|dinner|carlos)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class AckQualityReport:
    """Result of evaluating a single acknowledgment response without forced keywords."""

    passed: bool
    is_pass: bool
    reasons: tuple[str, ...]


def evaluate_acknowledgment_quality(
    reply: str | None,
    *,
    banned_stale_terms: Sequence[str] = (),
    allow_pass: bool = True,
) -> AckQualityReport:
    """Check acknowledgment naturalness: PASS allowed, grounded reaction, zero retention slop."""
    text = (reply or "").strip()
    if not text:
        if allow_pass:
            return AckQualityReport(passed=True, is_pass=True, reasons=())
        return AckQualityReport(
            passed=False, is_pass=True, reasons=("empty_reply_when_disallowed",)
        )

    reasons: list[str] = []
    lower = text.lower()
    for term in banned_stale_terms:
        if term.lower() in lower:
            reasons.append(f"stale_term_leak:{term}")
    if _RETENTION_CLICHE_RE.search(text):
        reasons.append("generic_retention_statement")
    if "?" in text or _FORCED_STARTER_RE.search(text):
        reasons.append("unrelated_question_or_forced_starter")
    if _ASSISTANT_SLOP_RE.search(text):
        reasons.append("assistant_slop")
    if "\n-" in text or "\n*" in text or len(text) > 240:
        reasons.append("excessive_length_or_formatting")
    sentences = [seg for seg in re.split(r"[.!]+(?:\s|$)", text) if seg.strip()]
    if len(sentences) > 2:
        reasons.append("more_than_two_sentences")

    return AckQualityReport(passed=not reasons, is_pass=False, reasons=tuple(reasons))


def _wait_completed(
    client: TestClient,
    discussion_id: str,
    *,
    viewer_id: str,
    timeout_seconds: float = 90.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        resp = client.get(
            f"/api/v1/discussions/{discussion_id}",
            headers={"X-Viewer-Id": viewer_id},
        )
        resp.raise_for_status()
        doc = resp.json()
        if doc["status"] in {"completed", "stopped", "paused_no_model"}:
            status_val = doc["status"]
            assert status_val == "completed", f"Discussion {discussion_id} ended as {status_val}"
            return doc
        time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for {discussion_id}")


def _run_cinnamon_ack_case(
    client: TestClient,
    repo: SQLiteSocietyRepository,
    *,
    viewer_id: str,
    ack_text: str,
) -> dict[str, Any]:
    disc_id = client.post(
        "/api/v1/discussions",
        headers={"X-Viewer-Id": viewer_id},
        json={"question": "@maya_builds hey, how are you guys today?", "visibility": "public"},
    ).json()["id"]
    _wait_completed(client, disc_id, viewer_id=viewer_id)

    now = datetime.now(UTC)
    maya_id = author_id_for_handle("maya_builds", author_type="inhabitant")
    you_id = author_id_for_handle("you", author_type="human")
    m1 = repo.append_message(
        discussion_id=disc_id,
        message_id=str(uuid4()),
        author_handle="maya_builds",
        author_type="inhabitant",
        content="Doing well! Just picked up some cinnamon sticks for an oat latte later.",
        phase="social",
        created_at=now,
        author_id=maya_id,
        thread_id=disc_id,
    )
    m2 = repo.append_message(
        discussion_id=disc_id,
        message_id=str(uuid4()),
        author_handle="you",
        author_type="human",
        content="my day is going good so far, how do we make cinnamon sticks?",
        phase="human",
        created_at=now,
        author_id=you_id,
        reply_to_message_id=m1.id,
        thread_id=str(uuid4()),
    )
    m3 = repo.append_message(
        discussion_id=disc_id,
        message_id=str(uuid4()),
        author_handle="maya_builds",
        author_type="inhabitant",
        content=(
            "They are harvested from the inner bark of Cinnamomum trees and rolled into "
            "quills as they dry in the sun."
        ),
        phase="social",
        created_at=now,
        author_id=maya_id,
        reply_to_message_id=m2.id,
        thread_id=m2.thread_id,
    )

    client.post(
        f"/api/v1/discussions/{disc_id}/comments",
        headers={"X-Viewer-Id": viewer_id},
        json={"content": ack_text, "reply_to_message_id": m3.id},
    ).raise_for_status()
    doc = _wait_completed(client, disc_id, viewer_id=viewer_id)
    after = [
        m
        for m in doc["messages"]
        if m["author_handle"] == "maya_builds" and m["sequence_number"] > m3.sequence_number
    ]
    reply_text = after[-1]["content"] if after else None
    report = evaluate_acknowledgment_quality(
        reply_text,
        banned_stale_terms=("oat latte", "latte"),
        allow_pass=True,
    )
    return {
        "input": ack_text,
        "reply": reply_text,
        "is_pass": report.is_pass,
        "passed": report.passed,
        "reasons": list(report.reasons),
    }


def _run_forced_react_samples(repo: SQLiteSocietyRepository) -> list[dict[str, Any]]:
    states = repo.load_cognitive_states()
    maya_state = states[INHABITANTS_BY_HANDLE["maya_builds"].profile.agent_id]
    msgs = [
        ThreadContextMessage(
            "maya_builds",
            "inhabitant",
            (
                "They are harvested from the inner bark of Cinnamomum trees and rolled into "
                "quills as they dry in the sun."
            ),
        ),
        ThreadContextMessage("you", "human", "@maya_builds oh lol, i didn't know about that"),
    ]
    req = ModelCallRequest(
        messages=build_social_turn_prompt(
            question="@maya_builds hey, how are you guys today?",
            topic_key="casual-greeting",
            state=maya_state,
            memories=(),
            thread_messages=msgs,
            explicitly_mentioned=True,
            allow_mention_pass=False,
            trigger_text="@maya_builds oh lol, i didn't know about that",
        ),
        visibility="public",
        task_type="mention_reply",
        agent_handle="maya_builds",
        temperature=0.65,
        max_tokens=140,
        response_format_json=True,
        response_json_schema=MENTION_DECISION_JSON_SCHEMA,
    )

    async def _collect() -> list[dict[str, Any]]:
        router = ModelRouter(
            ModelRouterConfig(
                ollama_base_url="http://127.0.0.1:11434",
                ollama_model=DEFAULT_OLLAMA_MODEL,
                ollama_timeout_seconds=90.0,
                ollama_keep_alive="10m",
            )
        )
        samples: list[dict[str, Any]] = []
        for idx in range(2):
            res = await router.generate(req)
            dec = parse_social_decision(
                res.text,
                author_handle="maya_builds",
                force_respond_on_mention=True,
            )
            report = evaluate_acknowledgment_quality(
                dec.reply,
                banned_stale_terms=("oat latte", "latte"),
                allow_pass=False,
            )
            samples.append(
                {
                    "sample": idx + 1,
                    "model": res.model,
                    "action": dec.action,
                    "reply": dec.reply,
                    "latency_ms": round(res.latency_ms, 1),
                    "passed": report.passed,
                    "reasons": list(report.reasons),
                }
            )
        return samples

    return asyncio.run(_collect())


def run_suite() -> dict[str, Any]:
    """Execute focused live qwen3.5:9b (num_ctx=4096, think=false) ack & continuity checks."""
    repo = SQLiteSocietyRepository(":memory:")
    router = ModelRouter(
        ModelRouterConfig(
            ollama_base_url="http://127.0.0.1:11434",
            ollama_model=DEFAULT_OLLAMA_MODEL,
            ollama_timeout_seconds=90.0,
            ollama_keep_alive="10m",
        )
    )
    service = DiscussionService(repository=repo, model_router=router, research_enabled=False)

    with TestClient(create_app(discussion_service=service)) as client:
        provider_status = client.get("/api/v1/providers/status").json()
        assert provider_status["active_default_model"] == DEFAULT_OLLAMA_MODEL

        case_a1 = _run_cinnamon_ack_case(
            client,
            repo,
            viewer_id="ack-eval-a1",
            ack_text="@maya_builds oh lol, i didn't know about that",
        )
        case_a2 = _run_cinnamon_ack_case(
            client,
            repo,
            viewer_id="ack-eval-a2",
            ack_text="oh lol, i didn't know about that",
        )

        # Cross-domain ack check: copper patina fact under Kenji
        d_cu = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "ack-eval-cu"},
            json={"question": "@kenji_oss hey how's your morning going?", "visibility": "public"},
        ).json()["id"]
        _wait_completed(client, d_cu, viewer_id="ack-eval-cu")
        now = datetime.now(UTC)
        kenji_id = author_id_for_handle("kenji_oss", author_type="inhabitant")
        you_id = author_id_for_handle("you", author_type="human")
        cu1 = repo.append_message(
            discussion_id=d_cu,
            message_id=str(uuid4()),
            author_handle="kenji_oss",
            author_type="inhabitant",
            content="Grabbing espresso before debugging a slow queue.",
            phase="social",
            created_at=now,
            author_id=kenji_id,
            thread_id=d_cu,
        )
        cu2 = repo.append_message(
            discussion_id=d_cu,
            message_id=str(uuid4()),
            author_handle="you",
            author_type="human",
            content="nice, why do old copper roofs turn green?",
            phase="human",
            created_at=now,
            author_id=you_id,
            reply_to_message_id=cu1.id,
            thread_id=str(uuid4()),
        )
        cu3 = repo.append_message(
            discussion_id=d_cu,
            message_id=str(uuid4()),
            author_handle="kenji_oss",
            author_type="inhabitant",
            content=(
                "Copper oxidizes outdoors over years and reacts with moisture and carbon dioxide "
                "to form a protective green carbonate patina."
            ),
            phase="social",
            created_at=now,
            author_id=kenji_id,
            reply_to_message_id=cu2.id,
            thread_id=cu2.thread_id,
        )
        client.post(
            f"/api/v1/discussions/{d_cu}/comments",
            headers={"X-Viewer-Id": "ack-eval-cu"},
            json={"content": "wait seriously, i had no idea", "reply_to_message_id": cu3.id},
        ).raise_for_status()
        doc_cu = _wait_completed(client, d_cu, viewer_id="ack-eval-cu")
        cu_after = [
            m
            for m in doc_cu["messages"]
            if m["author_handle"] == "kenji_oss" and m["sequence_number"] > cu3.sequence_number
        ]
        cu_reply = cu_after[-1]["content"] if cu_after else None
        cu_report = evaluate_acknowledgment_quality(
            cu_reply,
            banned_stale_terms=("espresso", "debugging", "slow queue"),
            allow_pass=True,
        )
        case_cu = {
            "input": "wait seriously, i had no idea",
            "reply": cu_reply,
            "is_pass": cu_report.is_pass,
            "passed": cu_report.passed,
            "reasons": list(cu_report.reasons),
        }

        # Scenario B regression check
        d_b = client.post(
            "/api/v1/discussions",
            headers={"X-Viewer-Id": "ack-eval-b"},
            json={
                "question": "@carlos_mendez what are you up to before dinner?",
                "visibility": "public",
            },
        ).json()["id"]
        doc_b1 = _wait_completed(client, d_b, viewer_id="ack-eval-b")
        carlos_msg = next(m for m in doc_b1["messages"] if m["author_handle"] == "carlos_mendez")
        client.post(
            f"/api/v1/discussions/{d_b}/comments",
            headers={"X-Viewer-Id": "ack-eval-b"},
            json={
                "content": "nice, good luck tuning that hatchback!",
                "reply_to_message_id": carlos_msg["id"],
            },
        ).raise_for_status()
        doc_b2 = _wait_completed(client, d_b, viewer_id="ack-eval-b")
        dinner_msg = [m for m in doc_b2["messages"] if m["author_handle"] == "you"][-1]
        client.post(
            f"/api/v1/discussions/{d_b}/comments",
            headers={"X-Viewer-Id": "ack-eval-b"},
            json={
                "content": "no i am working on a python project with @maya_builds",
                "reply_to_message_id": dinner_msg["id"],
            },
        ).raise_for_status()
        doc_b3 = _wait_completed(client, d_b, viewer_id="ack-eval-b")
        maya_py = [m for m in doc_b3["messages"] if m["author_handle"] == "maya_builds"][-1]
        case_b = {
            "input": "no i am working on a python project with @maya_builds",
            "reply": maya_py["content"],
            "passed": not _SCENARIO_B_LEAK_RE.search(maya_py["content"]),
        }

    forced_samples = _run_forced_react_samples(repo)
    cases = {
        "scenario_a_mentioned_ack": case_a1,
        "scenario_a_unmentioned_reply_ack": case_a2,
        "cross_domain_copper_patina_ack": case_cu,
        "scenario_b_branch_isolation": case_b,
        "forced_react_samples": forced_samples,
    }
    overall_passed = bool(
        case_a1["passed"]
        and case_a2["passed"]
        and case_cu["passed"]
        and case_b["passed"]
        and all(sample["passed"] for sample in forced_samples)
    )
    summary: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "model": DEFAULT_OLLAMA_MODEL,
        "ollama_config": {"num_ctx": 4096, "think": False},
        "overall_passed": overall_passed,
        "cases": cases,
    }
    OUT_JSON.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    result = run_suite()
    print(json.dumps(result, indent=2))
    assert result["overall_passed"], "Acknowledgment live quality check failed"
