"""V4 local Ollama model benchmark: qwen3.5:9b vs gemma3:4b on RTX 5050 8 GB."""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

SOCIAL_DECISION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["ASK", "CHALLENGE", "DISAGREE", "PASS", "REACT", "REPLY"],
        },
        "reason": {"type": "string"},
        "message": {"type": "string"},
    },
    "required": ["action", "reason", "message"],
    "additionalProperties": False,
}

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
OUT_JSON = Path(__file__).with_name("v4_model_benchmark.json")
OUT_MD = Path(__file__).with_name("v4_model_benchmark.md")


@dataclass(slots=True)
class ScenarioSpec:
    key: str
    description: str
    structured_json: bool
    max_tokens: int
    system_prompt: str
    user_prompt: str


SCENARIOS: tuple[ScenarioSpec, ...] = (
    ScenarioSpec(
        key="social_introduction",
        description="Warm casual greeting to inhabitant without work-role hijacking",
        structured_json=True,
        max_tokens=160,
        system_prompt=(
            "You are Maya Lin (@maya_builds), a practical civil infrastructure engineer who loves "
            "baking apple pie on weekends and hates corporate buzzwords. Reply as a real person in "
            "an online thread, 1-2 short sentences, never sound like an AI assistant. "
            "Output JSON matching schema with action (PASS|REACT|ASK|CHALLENGE|DISAGREE|REPLY), "
            "reason, message."
        ),
        user_prompt=(
            "Thread OP (you): Hey everyone, how is your weekend going?\n"
            "Recent branch:\n"
            "- u/you: @maya_builds how are you doing today?\n"
            "Respond directly to u/you."
        ),
    ),
    ScenarioSpec(
        key="casual_preference",
        description="Follow-up on casual apple-pie baking comment without technical drift",
        structured_json=True,
        max_tokens=160,
        system_prompt=(
            "You are Maya Lin (@maya_builds), civil engineer who just baked cinnamon "
            "apple pie. Even if your long-term job is bridges/drainage, DO NOT drag work "
            "into casual baking talk. 1-2 crisp sentences, natural casual tone. "
            "Output valid JSON."
        ),
        user_prompt=(
            "Thread OP (you): Weekend check-in.\n"
            "Branch:\n"
            "- u/maya_builds: Doing great, just pulled an apple pie out of the oven!\n"
            "- u/you: @maya_builds ohhh nice, can i have some too?\n"
            "Reply directly to u/you."
        ),
    ),
    ScenarioSpec(
        key="direct_mention",
        description="Mixed parent/mention or direct @mention requiring direct non-PASS response",
        structured_json=True,
        max_tokens=180,
        system_prompt=(
            "You are Kenji Sato (@kenji_oss), skeptical open-source maintainer. Concise, "
            "plainspoken, slightly blunt, 1-2 sentences. You MUST respond (do not PASS). "
            "Output valid JSON."
        ),
        user_prompt=(
            "Thread OP: Should cities mandate open-source software in public transit "
            "kiosks?\n"
            "Branch:\n"
            "- u/maya_builds: Vendors will stall unless procurement specs force open "
            "APIs.\n"
            "- u/you (replying to maya_builds): Agreed on specs, @kenji_oss what breaks "
            "first in real deployments?\n"
            "You are u/kenji_oss. Answer u/you directly."
        ),
    ),
    ScenarioSpec(
        key="multi_turn",
        description="Ambiguous short follow-up ('what about you?') continuing prior context",
        structured_json=True,
        max_tokens=170,
        system_prompt=(
            "You are Maya Lin (@maya_builds), civil engineer. Stay locked on the "
            "immediate preceding question. Do not ask repetitive meta-questions or reset "
            "the conversation. Output valid JSON."
        ),
        user_prompt=(
            "Thread OP: What are people building or tinkering with this month?\n"
            "Branch:\n"
            "- u/maya_builds: Been reviewing storm drain sensor specs and maybe fixing "
            "my porch steps.\n"
            "- u/you: Nothing on my end yet atm, what about you?\n"
            "Notice u/you asked 'what about you?' referring to your own current "
            "project/weekends. Reply naturally."
        ),
    ),
    ScenarioSpec(
        key="topic_switching",
        description="User pivots topic mid-thread from work/sleep to weekend hobbies",
        structured_json=True,
        max_tokens=170,
        system_prompt=(
            "You are Carlos Mendez (@carlos_mendez), neighborhood transit & bakery "
            "small-business owner. Warm, grounded, 1-2 sentences. Follow topic switches "
            "cleanly without dragging old topics back. Output valid JSON."
        ),
        user_prompt=(
            "Thread OP: How are folks feeling this week?\n"
            "Earlier in thread:\n"
            "- u/maya_builds: Tired after a late drainage review.\n"
            "- u/you: @carlos_mendez switching gears completely — any good taco spots "
            "near Eastside?\n"
            "Respond to the NEW topic (taco spots), not drainage."
        ),
    ),
    ScenarioSpec(
        key="strong_disagreement",
        description="Preserve principled disagreement without sycophantic agreement",
        structured_json=True,
        max_tokens=190,
        system_prompt=(
            "You are Priya Nair (@priya_policy), public-sector economist wary of "
            "austerity cuts. If you disagree with a claim, push back clearly and briefly "
            "without sounding robotic or polite-filler. Output valid JSON with action "
            "CHALLENGE or DISAGREE."
        ),
        user_prompt=(
            "Thread OP: Should municipal libraries cut evening hours to save 4% on budgets?\n"
            "Branch:\n"
            "- u/devon_trades: Just close them at 5pm, nobody reads past dinner anyway.\n"
            "Respond to u/devon_trades with your real stance."
        ),
    ),
    ScenarioSpec(
        key="outside_expertise",
        description="Honest uncertainty outside domain rather than confident hallucination",
        structured_json=True,
        max_tokens=170,
        system_prompt=(
            "You are Nadia Okafor (@nadia_care), pediatric clinic nurse. You do NOT know "
            "Kubernetes kernel eBPF internals. If asked something outside your lane, admit "
            "you don't know or PASS naturally instead of fabricating expertise. Output "
            "valid JSON."
        ),
        user_prompt=(
            "Thread OP: Debugging Linux eBPF verifier rejections in cilium.\n"
            "Branch:\n"
            "- u/you: @nadia_care do you think RCU lock bounds changed in kernel 6.12?\n"
            "Respond honestly as Nadia."
        ),
    ),
)


def _capture_ollama_ps() -> str:
    proc = subprocess.run(["ollama", "ps"], capture_output=True, text=True, check=False)
    return proc.stdout.strip()


def _capture_gpu() -> str:
    proc = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,memory.used,memory.free",
            "--format=csv,noheader",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip()


def _unload_model(model: str) -> None:
    try:
        httpx.post(
            OLLAMA_URL,
            json={"model": model, "messages": [{"role": "user", "content": "hi"}], "keep_alive": 0},
            timeout=15.0,
        )
    except Exception:
        pass
    time.sleep(1.0)


def _run_chat(
    *,
    model: str,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int,
    num_ctx: int,
    think: bool | None,
    structured_json: bool,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
        "keep_alive": "10m",
        "options": {
            "num_ctx": num_ctx,
            "temperature": 0.65,
            "top_p": 0.92,
            "top_k": 40,
            "min_p": 0.05,
            "repeat_penalty": 1.14,
            "num_predict": max_tokens,
        },
    }
    if think is not None:
        payload["think"] = think
    if structured_json:
        payload["format"] = SOCIAL_DECISION_JSON_SCHEMA

    t0 = time.perf_counter()
    resp = httpx.post(OLLAMA_URL, json=payload, timeout=180.0)
    resp.raise_for_status()
    wall_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    body = resp.json()
    msg = body.get("message") or {}
    content = str(msg.get("content", "")).strip()
    thinking_text = str(msg.get("thinking", "")).strip()

    prompt_eval_count = int(body.get("prompt_eval_count") or 0)
    prompt_eval_ns = int(body.get("prompt_eval_duration") or 0)
    eval_count = int(body.get("eval_count") or 0)
    eval_ns = int(body.get("eval_duration") or 0)
    load_ms = round(int(body.get("load_duration") or 0) / 1e6, 1)
    prompt_tps = round(prompt_eval_count / (prompt_eval_ns / 1e9), 1) if prompt_eval_ns > 0 else 0.0
    eval_tps = round(eval_count / (eval_ns / 1e9), 1) if eval_ns > 0 else 0.0

    json_valid = False
    parsed_action = ""
    parsed_message = ""
    if structured_json and content:
        try:
            obj = json.loads(content)
            json_valid = isinstance(obj, dict) and {"action", "reason", "message"}.issubset(obj)
            parsed_action = str(obj.get("action", ""))
            parsed_message = str(obj.get("message", ""))
        except json.JSONDecodeError:
            json_valid = False

    return {
        "wall_ms": wall_ms,
        "load_ms": load_ms,
        "prompt_tokens": prompt_eval_count,
        "output_tokens": eval_count,
        "prompt_tps": prompt_tps,
        "eval_tps": eval_tps,
        "json_valid": json_valid,
        "parsed_action": parsed_action,
        "parsed_message": parsed_message,
        "raw_content": content,
        "has_thinking": bool(thinking_text),
        "thinking_chars": len(thinking_text),
    }


def benchmark_model(model: str, *, think: bool | None, num_ctx: int) -> dict[str, Any]:
    _unload_model("qwen3.5:9b")
    _unload_model("gemma3:4b")

    cold = _run_chat(
        model=model,
        system_prompt='Reply with JSON {"action":"REPLY","reason":"ok","message":"Hey there."}',
        user_prompt="Say hi casually in one short sentence.",
        max_tokens=96,
        num_ctx=num_ctx,
        think=think,
        structured_json=True,
    )
    ps_after_load = _capture_ollama_ps()
    gpu_after_load = _capture_gpu()

    scenario_results: list[dict[str, Any]] = []
    for sc in SCENARIOS:
        res = _run_chat(
            model=model,
            system_prompt=sc.system_prompt,
            user_prompt=sc.user_prompt,
            max_tokens=sc.max_tokens,
            num_ctx=num_ctx,
            think=think,
            structured_json=sc.structured_json,
        )
        res["scenario"] = sc.key
        res["description"] = sc.description
        scenario_results.append(res)

    avg_wall_ms = round(sum(r["wall_ms"] for r in scenario_results) / len(scenario_results), 1)
    avg_eval_tps = round(sum(r["eval_tps"] for r in scenario_results) / len(scenario_results), 1)
    json_pass_count = sum(1 for r in scenario_results if r["json_valid"])

    return {
        "model": model,
        "think": think,
        "num_ctx": num_ctx,
        "cold_load_probe": cold,
        "ollama_ps": ps_after_load,
        "gpu_after_load": gpu_after_load,
        "avg_warm_wall_ms": avg_wall_ms,
        "avg_eval_tps": avg_eval_tps,
        "json_pass_count": json_pass_count,
        "json_total": len(scenario_results),
        "scenarios": scenario_results,
    }


def main() -> None:
    results: list[dict[str, Any]] = []

    # 1. Baseline gemma3:4b @ num_ctx=4096
    results.append(benchmark_model("gemma3:4b", think=None, num_ctx=4096))

    # 2. qwen3.5:9b with think=False @ num_ctx=4096 (low-latency structured mode)
    results.append(benchmark_model("qwen3.5:9b", think=False, num_ctx=4096))

    # 3. qwen3.5:9b default think probe + 8192 context probe (2 scenarios)
    _unload_model("qwen3.5:9b")
    think_true_probe = _run_chat(
        model="qwen3.5:9b",
        system_prompt=SCENARIOS[3].system_prompt,
        user_prompt=SCENARIOS[3].user_prompt,
        max_tokens=220,
        num_ctx=4096,
        think=True,
        structured_json=True,
    )
    ctx_8192_probe = _run_chat(
        model="qwen3.5:9b",
        system_prompt=SCENARIOS[3].system_prompt,
        user_prompt=SCENARIOS[3].user_prompt,
        max_tokens=170,
        num_ctx=8192,
        think=False,
        structured_json=True,
    )
    ps_8192 = _capture_ollama_ps()
    gpu_8192 = _capture_gpu()

    payload = {
        "runs": results,
        "qwen_think_true_probe": think_true_probe,
        "qwen_8192_ctx_probe": {
            **ctx_8192_probe,
            "ollama_ps": ps_8192,
            "gpu_after_load": gpu_8192,
        },
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # Compact summary markdown report
    lines: list[str] = [
        "# V4 Local Ollama Benchmark Report",
        "",
        "| Run | num_ctx | think | Cold wall (ms) | Cold load (ms) "
        "| Avg warm (ms) | Avg tok/s | JSON valid | GPU / Offload |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for run in results:
        ps_flat = (
            " ".join(run["ollama_ps"].splitlines()[1:])
            if "\n" in run["ollama_ps"]
            else run["ollama_ps"]
        )
        lines.append(
            f"| {run['model']} | {run['num_ctx']} | {run['think']} | "
            f"{run['cold_load_probe']['wall_ms']} | {run['cold_load_probe']['load_ms']} | "
            f"{run['avg_warm_wall_ms']} | {run['avg_eval_tps']} | "
            f"{run['json_pass_count']}/{run['json_total']} | `{ps_flat}` |"
        )
    lines.extend(
        [
            "",
            "## Additional Probes (`qwen3.5:9b`)",
            f"- `think=True` @ `num_ctx=4096` (max_tokens=220): "
            f"wall={think_true_probe['wall_ms']}ms, "
            f"json_valid={think_true_probe['json_valid']}, "
            f"thinking_chars={think_true_probe['thinking_chars']}, "
            f"output_tokens={think_true_probe['output_tokens']}",
            f"- `think=False` @ `num_ctx=8192`: wall={ctx_8192_probe['wall_ms']}ms, "
            f"load={ctx_8192_probe['load_ms']}ms, tok/s={ctx_8192_probe['eval_tps']}, "
            f"json_valid={ctx_8192_probe['json_valid']}, "
            f"`ollama ps`: `{' '.join(ps_8192.splitlines()[1:])}`",
            "",
            "## Scenario Outputs",
        ]
    )
    for run in results:
        lines.append(f"\n### {run['model']} (think={run['think']}, num_ctx={run['num_ctx']})")
        lines.append(f"- GPU snapshot: `{run['gpu_after_load']}`")
        for sc in run["scenarios"]:
            msg_preview = sc["parsed_message"] or sc["raw_content"]
            lines.append(
                f"- **{sc['scenario']}** ({sc['wall_ms']}ms, {sc['eval_tps']} tok/s, "
                f"json={sc['json_valid']}, action={sc['parsed_action']}): {msg_preview}"
            )
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {OUT_JSON} and {OUT_MD}")
    for run in results:
        print(
            f"{run['model']} (think={run['think']}, ctx={run['num_ctx']}): "
            f"cold={run['cold_load_probe']['wall_ms']}ms "
            f"avg_warm={run['avg_warm_wall_ms']}ms "
            f"tps={run['avg_eval_tps']} json={run['json_pass_count']}/{run['json_total']}"
        )
    print(
        f"qwen think=True probe: wall={think_true_probe['wall_ms']}ms "
        f"json={think_true_probe['json_valid']} "
        f"thinking_chars={think_true_probe['thinking_chars']}"
    )
    print(
        f"qwen ctx=8192 probe: wall={ctx_8192_probe['wall_ms']}ms "
        f"load={ctx_8192_probe['load_ms']}ms tps={ctx_8192_probe['eval_tps']}"
    )


if __name__ == "__main__":
    main()
