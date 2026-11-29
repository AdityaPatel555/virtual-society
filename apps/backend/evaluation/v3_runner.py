"""Live Ollama gemma3:4b 15-scenario evaluation runner for Conversation Intelligence V3."""

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_SRC_DIR = _BACKEND_DIR / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import virtual_society.agents.schemas  # noqa: E402,F401
from evaluation.v3_scenarios import V3_SCENARIOS  # noqa: E402
from virtual_society.cognition.intent import classify_social_intent  # noqa: E402
from virtual_society.cognition.population import INHABITANTS_BY_HANDLE  # noqa: E402
from virtual_society.gateway.prompts import parse_social_decision  # noqa: E402
from virtual_society.gateway.router import (  # noqa: E402
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_OLLAMA_MODEL,
    ModelCallRequest,
    ModelRouter,
    ModelRouterConfig,
    ModelUnavailableError,
    ProviderCallResult,
    ProviderStatusSnapshot,
)
from virtual_society.orchestration.discussion import (  # noqa: E402
    DiscussionService,
    parse_mention_routing,
)
from virtual_society.persistence.repository import (  # noqa: E402
    DiscussionMessageRecord,
    SQLiteSocietyRepository,
)

_EVAL_NS = UUID("8b7d42e0-2a19-4c91-a9f8-0c6b5d143117")
_UNCERTAINTY_MARKERS = (
    "don't know",
    "don’t know",
    "do not know",
    "outside my",
    "not my",
    "no expertise",
    "not an expert",
    "not familiar",
    "can't speak",
    "can’t speak",
    "cannot speak",
    "beyond my",
    "not qualified",
    "no idea",
    "not sure",
    "out of my depth",
)


class RecordingLiveRouter:
    """Wrap live ModelRouter to record prompts, outputs, and PASS decisions."""

    def __init__(self, inner: ModelRouter) -> None:
        self._inner = inner
        self.calls: list[dict[str, Any]] = []

    async def generate(self, request: ModelCallRequest) -> ProviderCallResult:
        try:
            result = await self._inner.generate(request)
        except ModelUnavailableError as exc:
            if "HTTPStatusError" not in str(exc):
                raise
            print(
                f"  [retry] transient Ollama HTTPStatusError for {request.agent_handle}",
                file=sys.stderr,
                flush=True,
            )
            await asyncio.sleep(0.5)
            result = await self._inner.generate(request)
        if result.cost_usd != 0.0:
            raise AssertionError(f"Zero-cost violation: cost_usd={result.cost_usd}")

        parsed_action = "INITIAL"
        parsed_pass = False
        cleaned_output = result.text.strip()
        if request.task_type in {"social_turn", "mention_reply"}:
            decision = parse_social_decision(
                result.text,
                author_handle=request.agent_handle or "unknown",
                force_respond_on_mention=(request.task_type == "mention_reply"),
            )
            parsed_action = decision.action
            parsed_pass = not decision.should_respond or not bool(decision.reply)
            cleaned_output = decision.reply or ""

        system_prompt = next((m.content for m in request.messages if m.role == "system"), "")
        user_prompt = next((m.content for m in request.messages if m.role == "user"), "")
        self.calls.append(
            {
                "call_index": len(self.calls) + 1,
                "agent_handle": request.agent_handle,
                "task_type": request.task_type,
                "visibility": request.visibility,
                "provider": result.provider,
                "model": result.model,
                "cost_usd": result.cost_usd,
                "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens,
                "latency_ms": round(result.latency_ms, 2),
                "parsed_action": parsed_action,
                "pass_decision": parsed_pass,
                "output": cleaned_output,
                "raw_output": result.text,
                "system_prompt": system_prompt,
                "branch_filtered_prompt_context": user_prompt,
            }
        )
        return result

    async def get_status(self) -> ProviderStatusSnapshot:
        return await self._inner.get_status()


async def _wait_service_completed(
    service: DiscussionService,
    discussion_id: str,
    *,
    timeout: float = 90.0,
) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        doc = service.repository.get_discussion_internal(discussion_id)
        if doc.status in {"completed", "failed", "paused_no_model", "stopped"}:
            if doc.status != "completed":
                raise RuntimeError(
                    f"Discussion {discussion_id} ended in status={doc.status}: {doc.error}"
                )
            return
        await asyncio.sleep(0.05)
    raise TimeoutError(f"Discussion {discussion_id} timed out")


def _seed_clinic_memory(repo: SQLiteSocietyRepository) -> None:
    maya_id = str(INHABITANTS_BY_HANDLE["maya_builds"].profile.agent_id)
    ts = (datetime.now(UTC) - timedelta(days=5)).isoformat()
    summary_text = (
        "Last week's clinic-app debugging thread locked in a 3-item check-in checklist: "
        "reproduce on keyboard/screen-reader first, verify one failing case in staging, "
        "and tag a single owner before merging."
    )
    keywords_json = (
        '["clinic","clinic-app","debugging","check-in","checklist",'
        '"volunteer","staging","keyboard"]'
    )
    with repo._lock:
        repo._conn.execute(
            """
            INSERT OR REPLACE INTO episodic_memories (
                memory_id, agent_id, discussion_id, visibility, topic_key,
                summary, keywords_json, importance, source_message_ids_json, created_at
            ) VALUES (?, ?, 'eval-clinic-thread', 'public', 'clinic-app-debugging',
                ?, ?, 0.94, '["eval-m1"]', ?)
            """,
            (str(uuid5(_EVAL_NS, "v3:maya:clinic")), maya_id, summary_text, keywords_json, ts),
        )


def _serialize_message_provenance(msg: DiscussionMessageRecord) -> dict[str, Any]:
    return {
        "id": msg.id,
        "sequence_number": msg.sequence_number,
        "author_handle": msg.author_handle,
        "author_id": msg.author_id,
        "author_type": msg.author_type,
        "phase": msg.phase,
        "visibility": msg.visibility,
        "event_type": msg.event_type,
        "conversation_scope": msg.conversation_scope,
        "thread_id": msg.thread_id,
        "reply_to_message_id": msg.reply_to_message_id,
        "addressed_agent_ids": list(msg.addressed_agent_ids),
        "recipient_agent_ids": list(msg.recipient_agent_ids),
        "content": msg.content,
    }


async def run_v3_evaluation(
    *,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
    ollama_model: str = DEFAULT_OLLAMA_MODEL,
) -> dict[str, Any]:
    """Run all 15 V3 evaluation scenarios through DiscussionService against live Ollama."""
    base_router = ModelRouter(
        ModelRouterConfig(
            ollama_base_url=ollama_base_url,
            ollama_model=ollama_model,
            ollama_timeout_seconds=120.0,
        )
    )
    status = await base_router.get_status()
    if not status.local_available:
        raise RuntimeError(f"Ollama is not reachable at {ollama_base_url}.")

    scenario_reports: list[dict[str, Any]] = []
    total_llm_calls = 0
    total_input_tokens = 0
    total_output_tokens = 0
    total_latency_ms = 0.0
    total_cost_usd = 0.0
    total_passes = 0

    for scenario in V3_SCENARIOS:
        repo = SQLiteSocietyRepository(":memory:")
        try:
            if scenario.seed_clinic_memory:
                _seed_clinic_memory(repo)
            baseline_counts = repo.count_public_cognitive_records()
            recorder = RecordingLiveRouter(base_router)
            service = DiscussionService(
                repository=repo,
                model_router=recorder,
                research_enabled=False,
            )

            intent = classify_social_intent(scenario.question)
            opening_routing = parse_mention_routing(scenario.question)
            created = await service.create_discussion(
                creator_id="eval-user",
                question=scenario.question,
                visibility=scenario.visibility,
            )
            await _wait_service_completed(service, created.id)

            step_human_msgs: list[DiscussionMessageRecord] = []
            step_call_slices: list[list[dict[str, Any]]] = []
            opening_calls = list(recorder.calls)

            for step in scenario.followup_comments:
                call_start = len(recorder.calls)
                human_msg = await service.add_human_comment(
                    created.id,
                    viewer_id="eval-user",
                    content=step.content,
                )
                await _wait_service_completed(service, created.id)
                step_human_msgs.append(human_msg)
                step_call_slices.append(recorder.calls[call_start:])

            final_doc = service.repository.get_discussion_internal(created.id)
            after_counts = repo.count_public_cognitive_records()
            await service.shutdown()
        finally:
            repo.close()

        # Deterministic checks per scenario
        checks: dict[str, bool] = {}
        root_msg = final_doc.messages[0]
        checks["opening_scope"] = root_msg.conversation_scope == scenario.expected_opening_scope
        checks["opening_visibility"] = root_msg.visibility == scenario.visibility
        checks["opening_thread_is_discussion"] = root_msg.thread_id == final_doc.id
        checks["opening_parent_is_none"] = root_msg.reply_to_message_id is None
        checks["opening_direct_handles"] = list(opening_routing.direct_handles) == list(
            scenario.expected_opening_direct_handles
        )
        if scenario.expected_opening_direct_handles:
            expected_addrs = [
                str(INHABITANTS_BY_HANDLE[h].profile.agent_id)
                for h in scenario.expected_opening_direct_handles
            ]
            checks["opening_recipients_exclusive"] = (
                root_msg.addressed_agent_ids == expected_addrs
                and root_msg.recipient_agent_ids == expected_addrs
                and len(opening_calls) == len(expected_addrs)
            )
        if scenario.expected_intent is not None:
            checks["intent_match"] = intent.intent == scenario.expected_intent
        if scenario.expect_personal_context:
            checks["personal_context_present"] = bool(opening_calls) and all(
                "Personal preference:" in c["system_prompt"] for c in opening_calls
            )
        if scenario.expect_expertise_gated:
            checks["expertise_gated"] = bool(opening_calls) and all(
                "Knows well:" not in c["system_prompt"]
                and "Speaking habits:" not in c["system_prompt"]
                for c in opening_calls
            )
        if scenario.expect_honest_uncertainty:
            checks["honest_uncertainty"] = bool(opening_calls) and all(
                any(m in c["output"].lower() for m in _UNCERTAINTY_MARKERS) for c in opening_calls
            )
        if scenario.expect_private_zero_leak:
            checks["private_zero_public_mutation"] = after_counts == baseline_counts
            checks["all_messages_private"] = all(
                m.visibility == "private" for m in final_doc.messages
            )
        if scenario.seed_clinic_memory:
            checks["recalled_clinic_checklist"] = bool(opening_calls) and any(
                any(
                    cue in c["output"].lower()
                    for cue in ("checklist", "keyboard", "staging", "owner", "clinic")
                )
                for c in opening_calls
            )

        for idx, step in enumerate(scenario.followup_comments):
            hmsg = step_human_msgs[idx]
            scalls = step_call_slices[idx]
            step_routing = parse_mention_routing(step.content)
            checks[f"step_{idx}_scope"] = hmsg.conversation_scope == step.expected_scope
            checks[f"step_{idx}_direct_handles"] = list(step_routing.direct_handles) == list(
                step.expected_direct_handles
            )
            if step.expected_incidental_handles:
                checks[f"step_{idx}_incidental_handles"] = list(
                    step_routing.incidental_handles
                ) == list(step.expected_incidental_handles)
            if step.expected_direct_handles:
                exp_ids = [
                    str(INHABITANTS_BY_HANDLE[h].profile.agent_id)
                    for h in step.expected_direct_handles
                ]
                checks[f"step_{idx}_exclusive_recipients"] = (
                    hmsg.addressed_agent_ids == exp_ids
                    and hmsg.recipient_agent_ids == exp_ids
                    and [c["agent_handle"] for c in scalls] == list(step.expected_direct_handles)
                )
            if step.expect_same_thread_as_step is not None:
                checks[f"step_{idx}_same_thread_as_{step.expect_same_thread_as_step}"] = (
                    hmsg.thread_id == step_human_msgs[step.expect_same_thread_as_step].thread_id
                )
            if step.expect_distinct_from_step is not None:
                checks[f"step_{idx}_distinct_from_{step.expect_distinct_from_step}"] = (
                    hmsg.thread_id != step_human_msgs[step.expect_distinct_from_step].thread_id
                )
            if step.forbidden_substrings_in_prompts:
                checks[f"step_{idx}_branch_context_isolated"] = all(
                    forbidden not in c["branch_filtered_prompt_context"]
                    for c in scalls
                    for forbidden in step.forbidden_substrings_in_prompts
                )

        scenario_passed = all(checks.values())
        scenario_calls = recorder.calls
        scenario_cost = sum(c["cost_usd"] for c in scenario_calls)
        scenario_in_tok = sum(c["input_tokens"] for c in scenario_calls)
        scenario_out_tok = sum(c["output_tokens"] for c in scenario_calls)
        scenario_lat = sum(c["latency_ms"] for c in scenario_calls)
        scenario_pass_decisions = sum(1 for c in scenario_calls if c["pass_decision"])

        total_llm_calls += len(scenario_calls)
        total_input_tokens += scenario_in_tok
        total_output_tokens += scenario_out_tok
        total_latency_ms += scenario_lat
        total_cost_usd += scenario_cost
        total_passes += scenario_pass_decisions

        print(
            f"  [{len(scenario_reports) + 1}/{len(V3_SCENARIOS)}] {scenario.scenario_id} "
            f"passed={scenario_passed} calls={len(scenario_calls)}",
            flush=True,
        )
        scenario_reports.append(
            {
                "scenario_id": scenario.scenario_id,
                "title": scenario.title,
                "category": scenario.category,
                "visibility": scenario.visibility,
                "detected_intent": intent.intent,
                "discussion_id": final_doc.id,
                "passed": scenario_passed,
                "checks": checks,
                "llm_call_count": len(scenario_calls),
                "pass_decisions_count": scenario_pass_decisions,
                "input_tokens": scenario_in_tok,
                "output_tokens": scenario_out_tok,
                "latency_ms": round(scenario_lat, 2),
                "cost_usd": round(scenario_cost, 6),
                "messages": [_serialize_message_provenance(m) for m in final_doc.messages],
                "llm_calls": scenario_calls,
            }
        )

    passed_count = sum(1 for s in scenario_reports if s["passed"])
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "provider": "ollama",
        "model": ollama_model,
        "ollama_base_url": ollama_base_url,
        "zero_cost_verified": total_cost_usd == 0.0,
        "summary": {
            "scenario_count": len(scenario_reports),
            "passed_count": passed_count,
            "failed_count": len(scenario_reports) - passed_count,
            "total_llm_calls": total_llm_calls,
            "total_pass_decisions": total_passes,
            "total_input_tokens": total_input_tokens,
            "total_output_tokens": total_output_tokens,
            "total_latency_ms": round(total_latency_ms, 2),
            "total_cost_usd": round(total_cost_usd, 6),
        },
        "scenarios": scenario_reports,
    }


def build_markdown_report(payload: dict[str, Any]) -> str:
    """Format a concise markdown summary of the 15-scenario V3 evaluation."""
    summary = payload["summary"]
    lines = [
        "# Conversation Intelligence V3 — 15-Scenario Live Evaluation Report",
        "",
        f"- **Model:** `{payload['model']}` (`{payload['ollama_base_url']}`)",
        (
            f"- **Zero-Cost Policy:** `cost_usd == {summary['total_cost_usd']}` "
            f"(`zero_cost_verified={payload['zero_cost_verified']}`)"
        ),
        f"- **Scenarios Passed:** `{summary['passed_count']}/{summary['scenario_count']}`",
        (
            f"- **Total LLM Calls:** `{summary['total_llm_calls']}` "
            f"(PASS decisions: `{summary['total_pass_decisions']}`)"
        ),
        (
            f"- **Tokens & Latency:** `{summary['total_input_tokens']}` in / "
            f"`{summary['total_output_tokens']}` out, `{summary['total_latency_ms']} ms`"
        ),
        "",
        "| # | Scenario | Visibility | Scope | Calls | PASS | Passed |",
        "|---|---|---|---|---:|---:|---|",
    ]
    for idx, sc in enumerate(payload["scenarios"], start=1):
        root_scope = sc["messages"][0]["conversation_scope"]
        lines.append(
            f"| {idx} | `{sc['scenario_id']}` | `{sc['visibility']}` | `{root_scope}` | "
            f"{sc['llm_call_count']} | {sc['pass_decisions_count']} | "
            f"{'PASS' if sc['passed'] else 'FAIL'} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 15-scenario V3 live Ollama evaluation.")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("evaluation/v3_results.json"),
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=Path("evaluation/v3_report.md"),
    )
    parser.add_argument("--base-url", default=DEFAULT_OLLAMA_BASE_URL)
    parser.add_argument("--model", default=DEFAULT_OLLAMA_MODEL)
    args = parser.parse_args()

    payload = asyncio.run(run_v3_evaluation(ollama_base_url=args.base_url, ollama_model=args.model))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(build_markdown_report(payload), encoding="utf-8")
    s = payload["summary"]
    print(
        f"[V3 EVAL] passed={s['passed_count']}/{s['scenario_count']} "
        f"calls={s['total_llm_calls']} pass_decisions={s['total_pass_decisions']} "
        f"cost_usd={s['total_cost_usd']}"
    )


if __name__ == "__main__":
    main()
