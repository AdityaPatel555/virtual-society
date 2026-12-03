"""D1 reproducible local Ollama latency benchmark (cold vs warm, sequential vs concurrency=2)."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import json
import os
import platform
import statistics
import subprocess
import tempfile
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from virtual_society.cognition.population import INHABITANTS_BY_HANDLE
from virtual_society.gateway.router import (
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_OLLAMA_MODEL,
    ModelCallRequest,
    ModelRouter,
    ModelRouterConfig,
)
from virtual_society.orchestration.discussion import DiscussionService
from virtual_society.persistence.repository import SQLiteSocietyRepository

OUT_JSON = Path(__file__).with_name("d1_latency_benchmark.json")
OUT_MD = Path(__file__).with_name("d1_latency_benchmark.md")

COLD_QUESTION = (
    "Should mid-sized cities replace aging diesel transit buses with battery-electric buses now "
    "or invest first in dedicated bus lanes and protected rail corridors?"
)

WARM_QUESTIONS: tuple[str, ...] = (
    "When a fast-growing team keeps shipping regressions on Friday evenings, should leadership "
    "freeze releases before weekends or fix staging parity and automated rollback first?",
    "Do mandatory code-style linters meaningfully reduce maintenance burden in volunteer "
    "open-source projects, or do they discourage first-time contributors?",
    "If public schools issue tablets to every eighth grader, should offline textbooks stay "
    "required alongside digital assignments?",
    "Are local neighborhood bakeries better off extending evening hours for commuters or focusing "
    "strictly on high-margin morning production?",
    "When hiring early-career systems engineers, do live debugging exercises tell you more than "
    "take-home architecture projects?",
)


@dataclass(slots=True)
class TrialMetrics:
    label: str
    mode: str
    trial_index: int
    concurrency: int
    question: str
    status: str
    participants_count: int
    initial_responses: int
    social_responses: int
    total_responses: int
    model_calls_ok: int
    model_calls_failed: int
    phase1_ms: float
    phase2_ms: float
    total_ms: float
    input_tokens: int
    output_tokens: int
    mean_call_ms: float
    median_call_ms: float
    error: str | None = None


def compute_summary_stats(values: Sequence[float]) -> dict[str, float | int]:
    """Compute count, min, max, mean, median, stdev, and IQR cleanly for repeated trials."""
    if not values:
        return {
            "count": 0,
            "min_ms": 0.0,
            "max_ms": 0.0,
            "mean_ms": 0.0,
            "median_ms": 0.0,
            "stdev_ms": 0.0,
            "iqr_ms": 0.0,
        }
    ordered = sorted(float(v) for v in values)
    n = len(ordered)
    median = statistics.median(ordered)
    mean = statistics.fmean(ordered)
    stdev = statistics.stdev(ordered) if n >= 2 else 0.0
    if n >= 4:
        q = statistics.quantiles(ordered, n=4, method="inclusive")
        iqr = q[2] - q[0]
    else:
        iqr = ordered[-1] - ordered[0]
    return {
        "count": n,
        "min_ms": round(ordered[0], 2),
        "max_ms": round(ordered[-1], 2),
        "mean_ms": round(mean, 2),
        "median_ms": round(median, 2),
        "stdev_ms": round(stdev, 2),
        "iqr_ms": round(iqr, 2),
    }


def _total_ram_gb() -> float | None:
    if os.name == "nt":

        class _MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        mem = _MemoryStatusEx()
        mem.dwLength = ctypes.sizeof(_MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):  # type: ignore[attr-defined]
            return round(mem.ullTotalPhys / (1024**3), 2)
    return None


def _nvidia_smi_snapshot() -> str:
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.used,memory.free",
                "--format=csv,noheader",
            ],
            text=True,
            timeout=5,
        )
        return out.strip()
    except Exception as exc:
        return f"unavailable ({exc})"


def _collect_ollama_metadata(base_url: str, model_name: str) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "base_url": base_url,
        "configured_model": model_name,
        "ollama_version": "unknown",
        "model_details": None,
        "ps_snapshot": [],
    }
    with httpx.Client(timeout=5.0) as client:
        try:
            ver_resp = client.get(f"{base_url}/api/version")
            if ver_resp.status_code == 200:
                meta["ollama_version"] = ver_resp.json().get("version", "unknown")
        except Exception:
            pass
        try:
            tags_resp = client.get(f"{base_url}/api/tags")
            if tags_resp.status_code == 200:
                for entry in tags_resp.json().get("models", []):
                    if isinstance(entry, dict) and entry.get("name") == model_name:
                        meta["model_details"] = {
                            "name": entry.get("name"),
                            "digest": entry.get("digest"),
                            "size_bytes": entry.get("size"),
                            "details": entry.get("details"),
                        }
                        break
        except Exception:
            pass
        try:
            ps_resp = client.get(f"{base_url}/api/ps")
            if ps_resp.status_code == 200:
                meta["ps_snapshot"] = ps_resp.json().get("models", [])
        except Exception:
            pass
    return meta


def unload_ollama_model(base_url: str, model_name: str) -> bool:
    """Unload any warm resident weights for ``model_name`` so cold load latency is genuine."""
    with httpx.Client(timeout=15.0) as client:
        try:
            client.post(
                f"{base_url}/api/generate",
                json={"model": model_name, "keep_alive": 0},
            )
            for _ in range(20):
                ps_resp = client.get(f"{base_url}/api/ps")
                if ps_resp.status_code == 200:
                    loaded = [
                        m.get("name")
                        for m in ps_resp.json().get("models", [])
                        if isinstance(m, dict)
                    ]
                    if model_name not in loaded:
                        return True
                time.sleep(0.15)
        except Exception:
            return False
    return False


class _BenchmarkRepo(SQLiteSocietyRepository):
    """Repository subclass recording exact Phase 1 -> Phase 2 boundary timestamps cleanly."""

    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        self.phase1_finished_monotonic: float | None = None

    def update_discussion_state(
        self,
        discussion_id: str,
        *,
        execution_state: Any = None,
        update_execution_state: bool = False,
        **kwargs: Any,
    ) -> None:
        super().update_discussion_state(
            discussion_id,
            execution_state=execution_state,
            update_execution_state=update_execution_state,
            **kwargs,
        )
        if (
            self.phase1_finished_monotonic is None
            and update_execution_state
            and execution_state is not None
            and getattr(execution_state, "phase", None) in {"social", "finalizing"}
        ):
            self.phase1_finished_monotonic = time.perf_counter()


class _BoundedPhase1Service(DiscussionService):
    """Benchmark-only service variant testing bounded Semaphore(N) concurrency in Phase 1."""

    def __init__(
        self,
        *,
        repository: SQLiteSocietyRepository,
        model_router: ModelRouter,
        phase1_concurrency: int = 2,
    ) -> None:
        super().__init__(
            repository=repository,
            model_router=model_router,
            research_enabled=False,
        )
        self._phase1_concurrency = max(1, phase1_concurrency)

    async def _run_full_discussion(
        self,
        discussion_id: str,
        stop_event: asyncio.Event,
    ) -> None:
        if self._phase1_concurrency <= 1:
            await super()._run_full_discussion(discussion_id, stop_event)
            return

        # Re-use exact production prompt prep & routing while testing bounded Phase 1 calls.
        from uuid import uuid4

        from virtual_society.cognition.graph import (
            BranchRouteDecision,
            author_id_for_handle,
            resolve_inhabitant_reply_route,
        )
        from virtual_society.cognition.intent import (
            classify_social_intent,
            generation_params_for,
        )
        from virtual_society.gateway.prompts import build_initial_opinion_prompt, clean_comment_text
        from virtual_society.orchestration.discussion import _MAX_SOCIAL_TURNS, parse_mentions
        from virtual_society.persistence.repository import DiscussionExecutionState

        record = self._repo.get_discussion_internal(discussion_id)
        states = self._repo.load_cognitive_states()
        intent = classify_social_intent(record.question)
        root_msg = record.messages[0] if record.messages else None
        root_is_direct_mention = (
            root_msg is not None and root_msg.conversation_scope == "direct_mention"
        )
        exec_state = record.execution_state or DiscussionExecutionState(
            mode="full", phase="initial"
        )

        if exec_state.phase == "initial":
            already_initial = {
                msg.author_handle for msg in record.messages if msg.phase == "initial"
            } | set(exec_state.completed_initial_handles)
            pending_initial = [h for h in record.participants if h not in already_initial]

            isolated_prompts: list[tuple[str, ModelCallRequest]] = []
            for handle in pending_initial:
                defn = INHABITANTS_BY_HANDLE[handle]
                state = states[defn.profile.agent_id]
                memories = self._retrieve_public_memories_for_agent(
                    state,
                    query_text=record.question,
                    topic_key=record.topic_key,
                    intent=intent,
                    exclude_discussion_id=record.id,
                )
                prompt_messages = build_initial_opinion_prompt(
                    question=record.question,
                    topic_key=record.topic_key,
                    state=state,
                    memories=memories,
                    research=None,
                    intent=intent,
                )
                budget = generation_params_for(state, intent=intent, mode="initial")
                isolated_prompts.append(
                    (
                        handle,
                        ModelCallRequest(
                            messages=prompt_messages,
                            visibility=record.visibility,
                            task_type="initial_opinion",
                            agent_handle=handle,
                            temperature=budget.temperature,
                            max_tokens=budget.max_tokens,
                            response_format_json=False,
                        ),
                    )
                )

            sem = asyncio.Semaphore(self._phase1_concurrency)

            async def _run_one(h: str, req: ModelCallRequest) -> tuple[str, str]:
                async with sem:
                    if stop_event.is_set() or self._is_deleted(discussion_id):
                        return h, ""
                    await self._set_typing(discussion_id, h, True)
                    try:
                        text = await self._invoke_and_record(
                            discussion_id=discussion_id,
                            agent_handle=h,
                            task_type="initial_opinion",
                            request=req,
                        )
                        return h, text
                    finally:
                        await self._set_typing(discussion_id, h, False)

            results = await asyncio.gather(
                *(_run_one(h, req) for h, req in isolated_prompts),
            )
            for handle, raw_text in results:
                if stop_event.is_set():
                    return
                cleaned = clean_comment_text(raw_text, author_handle=handle)
                completed_initial = list(exec_state.completed_initial_handles)
                if handle not in completed_initial:
                    completed_initial.append(handle)
                exec_state = exec_state.model_copy(
                    update={"completed_initial_handles": completed_initial}
                )
                if cleaned:
                    latest_record = self._repo.get_discussion_internal(discussion_id)
                    reply_id = str(uuid4())
                    if root_is_direct_mention and root_msg is not None:
                        route = BranchRouteDecision(
                            thread_id=discussion_id,
                            reply_to_message_id=root_msg.id,
                            conversation_scope="direct_mention",
                            addressed_agent_ids=tuple(
                                author_id_for_handle(h, author_type="inhabitant")
                                for h in parse_mentions(cleaned)
                            ),
                            recipient_agent_ids=(author_id_for_handle("you", author_type="human"),),
                            event_type="direct_reply",
                        )
                    else:
                        route = resolve_inhabitant_reply_route(
                            discussion_id=discussion_id,
                            new_message_id=reply_id,
                            author_handle=handle,
                            phase="initial",
                            existing_messages=latest_record.messages,
                            content=cleaned,
                        )
                    self._append_and_broadcast_message(
                        discussion_id=discussion_id,
                        author_handle=handle,
                        content=cleaned,
                        phase="initial",
                        message_id=reply_id,
                        route=route,
                        visibility=latest_record.visibility,
                        execution_state=exec_state,
                        update_execution_state=True,
                    )
                else:
                    self._update_execution_checkpoint(discussion_id, exec_state)

            should_run_social = (
                not root_is_direct_mention
                and intent.allow_social_phase
                and intent.max_social_turns > 0
            )
            exec_state = exec_state.model_copy(
                update={"phase": "social" if should_run_social else "finalizing"}
            )
            self._update_execution_checkpoint(discussion_id, exec_state)

        if (
            exec_state.phase == "social"
            and not root_is_direct_mention
            and intent.allow_social_phase
            and intent.max_social_turns > 0
        ):
            exec_state = await self._run_social_rounds(
                discussion_id=discussion_id,
                stop_event=stop_event,
                states=states,
                max_turns=min(_MAX_SOCIAL_TURNS, intent.max_social_turns),
                intent=intent,
                exec_state=exec_state,
            )
            if stop_event.is_set():
                return
            exec_state = exec_state.model_copy(update={"phase": "finalizing"})
            self._update_execution_checkpoint(discussion_id, exec_state)

        if stop_event.is_set() or self._is_deleted(discussion_id):
            return
        await self._finalize_completed(discussion_id, states)


async def _run_single_trial(
    *,
    label: str,
    mode: str,
    trial_index: int,
    question: str,
    base_url: str,
    model_name: str,
    concurrency: int,
    timeout_seconds: float,
) -> TrialMetrics:
    with tempfile.TemporaryDirectory(prefix="vs-bench-") as tmp_dir:
        db_path = Path(tmp_dir) / "bench.db"
        repo = _BenchmarkRepo(db_path)
        router = ModelRouter(
            ModelRouterConfig(
                ollama_base_url=base_url,
                ollama_model=model_name,
                ollama_timeout_seconds=timeout_seconds,
                ollama_keep_alive="15m",
            )
        )
        if concurrency > 1:
            service: DiscussionService = _BoundedPhase1Service(
                repository=repo,
                model_router=router,
                phase1_concurrency=concurrency,
            )
        else:
            service = DiscussionService(
                repository=repo,
                model_router=router,
                research_enabled=False,
            )

        started = time.perf_counter()
        rec = await service.create_discussion(
            creator_id="bench-viewer",
            question=question,
            visibility="private",
        )

        deadline = started + 240.0
        final_record = rec
        while time.perf_counter() < deadline:
            current = service.get_discussion(rec.id, viewer_id="bench-viewer")
            if current.status in {"completed", "stopped", "paused_no_model", "failed"}:
                final_record = current
                break
            await asyncio.sleep(0.05)

        finished = time.perf_counter()
        await service.shutdown()

        total_ms = round((finished - started) * 1000.0, 2)
        p1_end = repo.phase1_finished_monotonic or finished
        phase1_ms = round((p1_end - started) * 1000.0, 2)
        phase2_ms = round(max(0.0, finished - p1_end) * 1000.0, 2)

        initial_responses = sum(1 for m in final_record.messages if m.phase == "initial")
        social_responses = sum(1 for m in final_record.messages if m.phase == "social")
        ledger_rows = repo._conn.execute(
            """
            SELECT input_tokens, output_tokens, latency_ms, status
            FROM model_usage_ledger
            WHERE discussion_id = ?
            """,
            (rec.id,),
        ).fetchall()
        repo.close()

        call_latencies = [float(r["latency_ms"]) for r in ledger_rows if r["status"] == "ok"]
        failed_calls = sum(1 for r in ledger_rows if r["status"] != "ok")
        ok_calls = len(call_latencies)
        in_toks = sum(int(r["input_tokens"]) for r in ledger_rows)
        out_toks = sum(int(r["output_tokens"]) for r in ledger_rows)

        return TrialMetrics(
            label=label,
            mode=mode,
            trial_index=trial_index,
            concurrency=concurrency,
            question=question,
            status=final_record.status,
            participants_count=len(final_record.participants),
            initial_responses=initial_responses,
            social_responses=social_responses,
            total_responses=initial_responses + social_responses,
            model_calls_ok=ok_calls,
            model_calls_failed=failed_calls,
            phase1_ms=phase1_ms,
            phase2_ms=phase2_ms,
            total_ms=total_ms,
            input_tokens=in_toks,
            output_tokens=out_toks,
            mean_call_ms=round(statistics.fmean(call_latencies), 2) if call_latencies else 0.0,
            median_call_ms=round(statistics.median(call_latencies), 2) if call_latencies else 0.0,
            error=final_record.error,
        )


def decide_concurrency_outcome(
    sequential_trials: Sequence[TrialMetrics],
    concurrent_trials: Sequence[TrialMetrics],
) -> dict[str, Any]:
    """Evaluate empirical sequential vs bounded-concurrency timings to decide on optimization."""
    seq_ok = [t for t in sequential_trials if t.status == "completed" and t.model_calls_failed == 0]
    conc_ok = [
        t for t in concurrent_trials if t.status == "completed" and t.model_calls_failed == 0
    ]
    seq_p1 = compute_summary_stats([t.phase1_ms for t in seq_ok])
    conc_p1 = compute_summary_stats([t.phase1_ms for t in conc_ok])
    seq_tot = compute_summary_stats([t.total_ms for t in seq_ok])
    conc_tot = compute_summary_stats([t.total_ms for t in conc_ok])

    seq_med_p1 = float(seq_p1["median_ms"])
    conc_med_p1 = float(conc_p1["median_ms"])
    seq_max_p1 = float(seq_p1["max_ms"])
    conc_max_p1 = float(conc_p1["max_ms"])
    speedup_pct = (
        round(((seq_med_p1 - conc_med_p1) / seq_med_p1) * 100.0, 2) if seq_med_p1 > 0 else 0.0
    )
    seq_call_mean = round(statistics.fmean([t.mean_call_ms for t in seq_ok]), 2) if seq_ok else 0.0
    conc_call_mean = (
        round(statistics.fmean([t.mean_call_ms for t in conc_ok]), 2) if conc_ok else 0.0
    )
    call_latency_ratio = round(conc_call_mean / seq_call_mean, 2) if seq_call_mean > 0 else 1.0
    conc_failures = len(concurrent_trials) - len(conc_ok)
    seq_failures = len(sequential_trials) - len(seq_ok)

    # Require meaningful (>=15%) Phase 1 speedup without worst-case tail regression,
    # severe per-call contention (>1.35x slower per request), or added failures.
    no_tail_regression = conc_max_p1 <= seq_max_p1
    no_severe_contention = call_latency_ratio <= 1.35
    should_adopt = (
        bool(seq_ok)
        and bool(conc_ok)
        and conc_failures <= seq_failures
        and speedup_pct >= 15.0
        and no_tail_regression
        and no_severe_contention
    )
    return {
        "sequential_phase1": seq_p1,
        "concurrent_phase1": conc_p1,
        "sequential_total": seq_tot,
        "concurrent_total": conc_tot,
        "phase1_median_change_pct": speedup_pct,
        "sequential_mean_call_ms": seq_call_mean,
        "concurrent_mean_call_ms": conc_call_mean,
        "per_call_latency_ratio": call_latency_ratio,
        "no_tail_regression": no_tail_regression,
        "no_severe_contention": no_severe_contention,
        "sequential_failures": seq_failures,
        "concurrent_failures": conc_failures,
        "adopt_concurrency": should_adopt,
        "decision": "adopt_bounded_phase1_concurrency_2"
        if should_adopt
        else "retain_sequential_execution",
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    """Format benchmark JSON payload into a reproducible Markdown analysis document."""
    env = report["environment"]
    ollama_meta = env["ollama"]
    decision = report["concurrency_evaluation"]
    lines: list[str] = [
        "# D1 Local Discussion Latency Benchmark Report",
        "",
        f"- **Generated (UTC):** `{report['generated_at']}`",
        f"- **Model:** `{ollama_meta['configured_model']}`",
        f"- **Ollama Version:** `{ollama_meta['ollama_version']}`",
        f"- **Python Version:** `{env['python_version']}`",
        f"- **OS / CPU:** `{env['platform']}` / `{env['processor']}`",
        f"- **System RAM (GB):** `{env['ram_gb']}`",
        f"- **GPU (Initial -> Post-Benchmark):** `{env['gpu_before']}` -> `{env['gpu_after']}`",
        "- **Generation Settings:** `num_ctx=4096`, `think=False` (`qwen3*`), "
        "`top_p=0.92`, `top_k=40`, `min_p=0.05`, `repeat_penalty=1.16`, `keep_alive=15m`",
        (
            "- **Database Isolation:** Disposable per-trial temporary SQLite files "
            f"(`{env['db_isolation']}`)"
        ),
        "",
        "## Cold vs Warm Sequential Summary",
        "",
        (
            "| Suite | Trials | Phase 1 Median (ms) | Phase 1 IQR (ms) | Total Median (ms) "
            "| Total IQR (ms) | Failures |"
        ),
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    cold = report["cold_trial"]
    lines.append(
        f"| Cold sequential (unloaded) | 1 | {cold['phase1_ms']:.1f} | - | "
        f"{cold['total_ms']:.1f} | - | {cold['model_calls_failed']} |"
    )
    seq_p1 = decision["sequential_phase1"]
    seq_tot = decision["sequential_total"]
    conc_p1 = decision["concurrent_phase1"]
    conc_tot = decision["concurrent_total"]
    lines.append(
        f"| Warm sequential (`c=1`) | {seq_tot['count']} | {seq_p1['median_ms']:.1f} | "
        f"{seq_p1['iqr_ms']:.1f} | {seq_tot['median_ms']:.1f} | {seq_tot['iqr_ms']:.1f} | "
        f"{decision['sequential_failures']} |"
    )
    lines.append(
        f"| Warm bounded Phase 1 (`c=2`) | {conc_tot['count']} | {conc_p1['median_ms']:.1f} | "
        f"{conc_p1['iqr_ms']:.1f} | {conc_tot['median_ms']:.1f} | {conc_tot['iqr_ms']:.1f} | "
        f"{decision['concurrent_failures']} |"
    )
    lines.extend(
        [
            "",
            "## Concurrency Evaluation Decision",
            "",
            f"- **Decision:** `{decision['decision']}`",
            (
                "- **Phase 1 median speedup (`c=2` vs `c=1`):** "
                f"`{decision['phase1_median_change_pct']}%`"
            ),
            (
                "- **Phase 1 max tail (`c=1` vs `c=2`):** "
                f"`{seq_p1['max_ms']:.1f} ms` -> `{conc_p1['max_ms']:.1f} ms`"
            ),
            (
                "- **Per-call mean latency (`c=1` vs `c=2`):** "
                f"`{decision['sequential_mean_call_ms']} ms` -> "
                f"`{decision['concurrent_mean_call_ms']} ms` "
                f"(`{decision['per_call_latency_ratio']}x`)"
            ),
            (
                "- **Rationale:** Retain existing sequential execution (`c=1`) when bounded "
                "`c=2` fails to deliver >=15% median speedup without tail regression, "
                "per-call GPU contention (>1.35x slower per request), or higher VRAM saturation."
            ),
            (
                "- **Ollama `ps` snapshot after runs:** "
                f"`{json.dumps(env['ollama_after']['ps_snapshot'])}`"
            ),
            "",
            "## Per-Trial Measurements",
            "",
            (
                "| Trial | Mode | c | Status | Participants | Replies (P1/P2) "
                "| Phase 1 (ms) | Phase 2 (ms) | Total (ms) | Tokens (in/out) | Mean Call (ms) |"
            ),
            "| --- | --- | ---: | --- | ---: | --- | ---: | ---: | ---: | --- | ---: |",
        ]
    )
    for t in [cold, *report["warm_sequential_trials"], *report["warm_concurrent_trials"]]:
        lines.append(
            f"| {t['label']} | {t['mode']} | {t['concurrency']} | `{t['status']}` | "
            f"{t['participants_count']} | {t['initial_responses']}/{t['social_responses']} | "
            f"{t['phase1_ms']:.1f} | {t['phase2_ms']:.1f} | {t['total_ms']:.1f} | "
            f"{t['input_tokens']}/{t['output_tokens']} | {t['mean_call_ms']:.1f} |"
        )
    return "\n".join(lines) + "\n"


async def run_benchmark(*, warm_trials: int = 5) -> dict[str, Any]:
    cfg = ModelRouterConfig.from_env()
    base_url = cfg.ollama_base_url or DEFAULT_OLLAMA_BASE_URL
    model_name = cfg.ollama_model or DEFAULT_OLLAMA_MODEL

    gpu_before = _nvidia_smi_snapshot()
    ollama_meta = _collect_ollama_metadata(base_url, model_name)
    unload_ollama_model(base_url, model_name)

    cold_metric = await _run_single_trial(
        label="cold-1",
        mode="cold_sequential",
        trial_index=0,
        question=COLD_QUESTION,
        base_url=base_url,
        model_name=model_name,
        concurrency=1,
        timeout_seconds=120.0,
    )

    warm_seq: list[TrialMetrics] = []
    for idx in range(warm_trials):
        q = WARM_QUESTIONS[idx % len(WARM_QUESTIONS)]
        metric = await _run_single_trial(
            label=f"warm-seq-{idx + 1}",
            mode="warm_sequential",
            trial_index=idx + 1,
            question=q,
            base_url=base_url,
            model_name=model_name,
            concurrency=1,
            timeout_seconds=90.0,
        )
        warm_seq.append(metric)

    warm_conc: list[TrialMetrics] = []
    for idx in range(warm_trials):
        q = WARM_QUESTIONS[idx % len(WARM_QUESTIONS)]
        metric = await _run_single_trial(
            label=f"warm-conc2-{idx + 1}",
            mode="warm_phase1_c2",
            trial_index=idx + 1,
            question=q,
            base_url=base_url,
            model_name=model_name,
            concurrency=2,
            timeout_seconds=90.0,
        )
        warm_conc.append(metric)

    gpu_after = _nvidia_smi_snapshot()
    ollama_after = _collect_ollama_metadata(base_url, model_name)
    decision = decide_concurrency_outcome(warm_seq, warm_conc)

    report: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "environment": {
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "processor": platform.processor(),
            "ram_gb": _total_ram_gb(),
            "gpu_before": gpu_before,
            "gpu_after": gpu_after,
            "db_isolation": "tempfile.TemporaryDirectory SQLite per trial",
            "ollama": ollama_meta,
            "ollama_after": ollama_after,
        },
        "cold_trial": asdict(cold_metric),
        "warm_sequential_trials": [asdict(m) for m in warm_seq],
        "warm_concurrent_trials": [asdict(m) for m in warm_conc],
        "concurrency_evaluation": decision,
    }
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")
    OUT_MD.write_text(render_markdown_report(report), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run D1 local Ollama latency benchmark.")
    parser.add_argument("--warm-trials", type=int, default=5)
    args = parser.parse_args()
    report = asyncio.run(run_benchmark(warm_trials=max(1, args.warm_trials)))
    print(f"Wrote benchmark report to {OUT_MD} and {OUT_JSON}")
    print(f"Concurrency decision: {report['concurrency_evaluation']['decision']}")


if __name__ == "__main__":
    main()
