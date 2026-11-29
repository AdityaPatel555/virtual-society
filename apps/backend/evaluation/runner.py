"""Live Ollama gemma3:4b evaluation runner for Conversation Naturalness V1 vs V2."""

import argparse
import asyncio
import importlib
import inspect
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

# Ensure apps/backend/src is importable and break latent gateway->debate import order cleanly.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
_SRC_DIR = _BACKEND_DIR / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import virtual_society.agents.schemas  # noqa: E402,F401
from evaluation.metrics import score_scenario, summarize_suite, summary_to_dict  # noqa: E402
from evaluation.scenarios import (  # noqa: E402
    SCENARIOS,
    SCENARIOS_BY_ID,
    EvaluationScenario,
    ScenarioTurn,
    build_scenario_states,
)
from virtual_society.cognition.memory import retrieve_relevant_memories  # noqa: E402
from virtual_society.cognition.population import INHABITANTS_BY_HANDLE  # noqa: E402
from virtual_society.gateway import prompts as gateway_prompts  # noqa: E402
from virtual_society.gateway.router import (  # noqa: E402
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_OLLAMA_MODEL,
    ModelCallRequest,
    ModelRouter,
    ModelRouterConfig,
)
from virtual_society.orchestration import discussion as discussion_mod  # noqa: E402


def _call_with_supported_kwargs(fn: Any, **kwargs: Any) -> Any:
    """Invoke a prompt/context builder passing only arguments present on its signature."""
    sig = inspect.signature(fn)
    filtered = {k: v for k, v in kwargs.items() if k in sig.parameters}
    return fn(**filtered)


def _build_before_request(
    *,
    scenario: EvaluationScenario,
    turn: ScenarioTurn,
    thread_messages: list[gateway_prompts.ThreadContextMessage],
    state: Any,
    memories: Any,
) -> tuple[ModelCallRequest, dict[str, Any]]:
    if turn.mode == "initial":
        msgs = gateway_prompts.build_initial_opinion_prompt(
            question=scenario.question,
            topic_key=scenario.topic_key,
            state=state,
            memories=memories,
            research=None,
        )
        req = ModelCallRequest(
            messages=msgs,
            visibility=scenario.visibility,
            task_type="initial_opinion",
            agent_handle=turn.handle,
            temperature=0.72,
            max_tokens=320,
            response_format_json=False,
            preferred_provider="ollama",
            preferred_model=DEFAULT_OLLAMA_MODEL,
        )
    else:
        msgs = gateway_prompts.build_social_turn_prompt(
            question=scenario.question,
            topic_key=scenario.topic_key,
            state=state,
            memories=memories,
            thread_messages=thread_messages,
            explicitly_mentioned=turn.explicitly_mentioned,
        )
        req = ModelCallRequest(
            messages=msgs,
            visibility=scenario.visibility,
            task_type="mention_reply" if turn.explicitly_mentioned else "social_turn",
            agent_handle=turn.handle,
            temperature=0.70 if turn.explicitly_mentioned else 0.68,
            max_tokens=280,
            response_format_json=False,
            preferred_provider="ollama",
            preferred_model=DEFAULT_OLLAMA_MODEL,
        )
    return req, {"intent": "unmodified_v1", "pre_screen_skipped": False}


def _build_after_request(
    *,
    scenario: EvaluationScenario,
    turn: ScenarioTurn,
    thread_messages: list[gateway_prompts.ThreadContextMessage],
    state: Any,
    states: dict[Any, Any],
    memories: Any,
) -> tuple[ModelCallRequest | None, dict[str, Any]]:
    try:
        intent_mod = importlib.import_module("virtual_society.cognition.intent")
    except ImportError as exc:
        raise RuntimeError(
            "V2 cognition.intent module is not available yet; wait for @cognitive-arch."
        ) from exc

    intent_profile = _call_with_supported_kwargs(
        getattr(intent_mod, "classify_social_intent", None) or intent_mod.classify_intent,
        question=scenario.question,
        text=scenario.question,
        thread_messages=thread_messages,
    )
    intent_name = getattr(intent_profile, "intent", str(intent_profile))

    # Optional V2 Level 0 pre-screen hook in discussion.py or memory.py.
    pre_screen_fn = getattr(discussion_mod, "should_skip_redundant_turn", None) or getattr(
        discussion_mod, "_should_skip_redundant_turn", None
    )
    if (
        turn.mode == "social"
        and not turn.explicitly_mentioned
        and callable(pre_screen_fn)
        and _call_with_supported_kwargs(
            pre_screen_fn,
            state=state,
            handle=turn.handle,
            question=scenario.question,
            topic_key=scenario.topic_key,
            thread_messages=thread_messages,
            intent=intent_profile,
            explicitly_mentioned=turn.explicitly_mentioned,
        )
    ):
        return None, {
            "intent": str(intent_name),
            "pre_screen_skipped": True,
            "reason": "Level 0 deterministic non-repetition/coverage gate skipped turn.",
        }

    # Optional V2 rich thread context builder.
    context_obj = None
    context_fn = getattr(gateway_prompts, "build_social_context", None) or getattr(
        discussion_mod, "build_social_context", None
    )
    if callable(context_fn):
        context_obj = _call_with_supported_kwargs(
            context_fn,
            question=scenario.question,
            topic_key=scenario.topic_key,
            state=state,
            states=states,
            thread_messages=thread_messages,
        )

    # Optional V2 per-intent/per-profile budget helper.
    budget_fn = (
        getattr(discussion_mod, "compute_generation_budget", None)
        or getattr(discussion_mod, "_compute_generation_budget", None)
        or getattr(intent_mod, "generation_params_for", None)
    )
    temperature = 0.70
    max_tokens = 200
    if callable(budget_fn):
        budget = _call_with_supported_kwargs(
            budget_fn,
            state=state,
            intent=intent_profile,
            mode=turn.mode,
            explicitly_mentioned=turn.explicitly_mentioned,
        )
        if isinstance(budget, tuple) and len(budget) >= 2:
            max_tokens, temperature = int(budget[0]), float(budget[1])
        else:
            temperature = float(getattr(budget, "temperature", temperature))
            max_tokens = int(getattr(budget, "max_tokens", max_tokens))

    if turn.mode == "initial":
        msgs = _call_with_supported_kwargs(
            gateway_prompts.build_initial_opinion_prompt,
            question=scenario.question,
            topic_key=scenario.topic_key,
            state=state,
            memories=memories,
            research=None,
            intent=intent_profile,
        )
        req = ModelCallRequest(
            messages=msgs,
            visibility=scenario.visibility,
            task_type="initial_opinion",
            agent_handle=turn.handle,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format_json=False,
            preferred_provider="ollama",
            preferred_model=DEFAULT_OLLAMA_MODEL,
        )
    else:
        msgs = _call_with_supported_kwargs(
            gateway_prompts.build_social_turn_prompt,
            question=scenario.question,
            topic_key=scenario.topic_key,
            state=state,
            memories=memories,
            thread_messages=thread_messages,
            explicitly_mentioned=turn.explicitly_mentioned,
            intent=intent_profile,
            social_context=context_obj,
        )
        use_json = bool(getattr(gateway_prompts, "V2_STRUCTURED_SOCIAL_JSON", True))
        req = ModelCallRequest(
            messages=msgs,
            visibility=scenario.visibility,
            task_type="mention_reply" if turn.explicitly_mentioned else "social_turn",
            agent_handle=turn.handle,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format_json=use_json,
            response_json_schema=(
                gateway_prompts.social_decision_schema_for(
                    explicitly_mentioned=turn.explicitly_mentioned
                )
                if use_json and hasattr(gateway_prompts, "social_decision_schema_for")
                else (
                    getattr(gateway_prompts, "SOCIAL_DECISION_JSON_SCHEMA", None)
                    if use_json
                    else None
                )
            ),
            preferred_provider="ollama",
            preferred_model=DEFAULT_OLLAMA_MODEL,
        )

    return req, {
        "intent": str(intent_name),
        "pre_screen_skipped": False,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }


async def run_evaluation(
    *,
    mode: Literal["before", "after"],
    scenario_ids: list[str] | None = None,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
    ollama_model: str = DEFAULT_OLLAMA_MODEL,
) -> dict[str, Any]:
    """Execute all selected scenarios against live Ollama gemma3:4b and compute metrics."""
    router = ModelRouter(
        ModelRouterConfig(
            ollama_base_url=ollama_base_url,
            ollama_model=ollama_model,
            ollama_timeout_seconds=120.0,
        )
    )
    status = await router.get_status()
    if not status.local_available:
        raise RuntimeError(f"Ollama is not reachable at {ollama_base_url}.")

    selected = [SCENARIOS_BY_ID[sid] for sid in scenario_ids] if scenario_ids else list(SCENARIOS)

    scenario_results: list[dict[str, Any]] = []
    metric_summaries = []
    total_cost = 0.0
    total_input_tokens = 0
    total_output_tokens = 0
    total_latency_ms = 0.0
    total_llm_calls = 0

    for scenario in selected:
        states = build_scenario_states(scenario.scenario_id)
        auto_participants = _call_with_supported_kwargs(
            discussion_mod.select_participants,
            question=scenario.question,
            states=states,
            topic_key=scenario.topic_key,
            visibility=scenario.visibility,
        )

        thread_messages = [
            gateway_prompts.ThreadContextMessage(
                author_handle=seed.author_handle,
                author_type=seed.author_type,
                content=seed.content,
            )
            for seed in scenario.seed_messages
        ]

        turn_records: list[dict[str, Any]] = []
        turn_metric_inputs: list[tuple[str, bool, str | None]] = []

        for turn in scenario.turns:
            agent_id = INHABITANTS_BY_HANDLE[turn.handle].profile.agent_id
            state = states[agent_id]
            latest_seed = thread_messages[-1].content if thread_messages else ""
            query_text = f"{scenario.question} {latest_seed}".strip()
            memories = (
                retrieve_relevant_memories(
                    episodic_memories=state.episodic_memories,
                    semantic_memories=state.semantic_memories,
                    query_text=query_text,
                    topic_key=scenario.topic_key,
                    top_k=4,
                )
                if scenario.visibility == "public"
                else ()
            )

            if mode == "before":
                req, meta = _build_before_request(
                    scenario=scenario,
                    turn=turn,
                    thread_messages=thread_messages,
                    state=state,
                    memories=memories,
                )
            else:
                req, meta = _build_after_request(
                    scenario=scenario,
                    turn=turn,
                    thread_messages=thread_messages,
                    state=state,
                    states=states,
                    memories=memories,
                )

            if req is None:
                turn_records.append(
                    {
                        "handle": turn.handle,
                        "mode": turn.mode,
                        "explicitly_mentioned": turn.explicitly_mentioned,
                        "expected_behavior": turn.expected_behavior,
                        "passed": True,
                        "action": "PASS",
                        "reply": None,
                        "raw_output": None,
                        "provider": "pre_screen",
                        "model": ollama_model,
                        "cost_usd": 0.0,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "latency_ms": 0.0,
                        "memories_retrieved": [m.text for m in memories],
                        "meta": meta,
                    }
                )
                turn_metric_inputs.append((turn.handle, True, None))
                continue

            result = await router.generate(req)
            if result.cost_usd != 0.0:
                raise AssertionError(f"Zero-cost violation detected: cost_usd={result.cost_usd}")
            if result.provider != "ollama" or result.model != ollama_model:
                raise AssertionError(f"Unexpected provider/model: {result.provider}/{result.model}")

            total_cost += result.cost_usd
            total_input_tokens += result.input_tokens
            total_output_tokens += result.output_tokens
            total_latency_ms += result.latency_ms
            total_llm_calls += 1

            if turn.mode == "initial":
                cleaned = gateway_prompts.clean_comment_text(result.text, author_handle=turn.handle)
                passed = not bool(cleaned)
                reply_text = cleaned or None
                action = "PASS" if passed else "INITIAL"
            else:
                decision = gateway_prompts.parse_social_decision(
                    result.text,
                    author_handle=turn.handle,
                    force_respond_on_mention=turn.explicitly_mentioned,
                )
                passed = not decision.should_respond or not bool(decision.reply)
                reply_text = decision.reply if not passed else None
                action = getattr(decision, "action", "PASS" if passed else "REPLY")
                decision_reason = getattr(decision, "reason", None)
                if decision_reason:
                    meta["decision_reason"] = decision_reason

            if scenario.sequential_social and not passed and reply_text:
                thread_messages.append(
                    gateway_prompts.ThreadContextMessage(
                        author_handle=turn.handle,
                        author_type="inhabitant",
                        content=reply_text,
                    )
                )

            turn_records.append(
                {
                    "handle": turn.handle,
                    "mode": turn.mode,
                    "explicitly_mentioned": turn.explicitly_mentioned,
                    "expected_behavior": turn.expected_behavior,
                    "passed": passed,
                    "action": action,
                    "reply": reply_text,
                    "raw_output": result.text,
                    "provider": result.provider,
                    "model": result.model,
                    "cost_usd": result.cost_usd,
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                    "latency_ms": result.latency_ms,
                    "memories_retrieved": [m.text for m in memories],
                    "meta": meta,
                }
            )
            turn_metric_inputs.append((turn.handle, passed, reply_text))

        summary = score_scenario(scenario, turn_metric_inputs)
        metric_summaries.append(summary)
        scenario_results.append(
            {
                "scenario_id": scenario.scenario_id,
                "title": scenario.title,
                "category": scenario.category,
                "question": scenario.question,
                "topic_key": scenario.topic_key,
                "auto_selected_participants": auto_participants,
                "seed_messages": [
                    {
                        "author_handle": s.author_handle,
                        "author_type": s.author_type,
                        "content": s.content,
                    }
                    for s in scenario.seed_messages
                ],
                "turns": turn_records,
                "metrics": summary_to_dict(summary),
            }
        )

    return {
        "mode": mode,
        "generated_at": datetime.now(UTC).isoformat(),
        "provider": "ollama",
        "model": ollama_model,
        "ollama_base_url": ollama_base_url,
        "zero_cost_verified": total_cost == 0.0,
        "totals": {
            "llm_calls": total_llm_calls,
            "cost_usd": round(total_cost, 6),
            "input_tokens": total_input_tokens,
            "output_tokens": total_output_tokens,
            "latency_ms": round(total_latency_ms, 2),
        },
        "suite_summary": summarize_suite(metric_summaries),
        "scenarios": scenario_results,
    }


def rescore_saved_results(path: Path) -> dict[str, Any]:
    """Deterministically recompute metrics on already-captured transcripts without calling LLMs."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    metric_summaries = []
    for scenario_entry in payload["scenarios"]:
        scenario = SCENARIOS_BY_ID[scenario_entry["scenario_id"]]
        turn_inputs = [
            (t["handle"], bool(t["passed"]), t.get("reply")) for t in scenario_entry["turns"]
        ]
        summary = score_scenario(scenario, turn_inputs)
        metric_summaries.append(summary)
        scenario_entry["metrics"] = summary_to_dict(summary)
    payload["suite_summary"] = summarize_suite(metric_summaries)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Conversation Naturalness V2 evaluation.")
    parser.add_argument("--mode", choices=["before", "after", "rescore"], required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scenarios", nargs="*", default=None)
    parser.add_argument("--base-url", default=DEFAULT_OLLAMA_BASE_URL)
    parser.add_argument("--model", default=DEFAULT_OLLAMA_MODEL)
    args = parser.parse_args()

    if args.mode == "rescore":
        payload = rescore_saved_results(args.output)
    else:
        payload = asyncio.run(
            run_evaluation(
                mode=args.mode,
                scenario_ids=args.scenarios,
                ollama_base_url=args.base_url,
                ollama_model=args.model,
            )
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    suite = payload["suite_summary"]
    totals = payload["totals"]
    print(
        f"[{args.mode.upper()}] Saved {args.output} | calls={totals['llm_calls']} "
        f"cost_usd={totals['cost_usd']} overall={suite['overall_score']}/5 "
        f"cliches={suite['total_cliches']} pass_rate={suite['silence_pass_rate']}"
    )


if __name__ == "__main__":
    main()
