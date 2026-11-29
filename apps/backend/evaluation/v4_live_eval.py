"""Live stateful V4 evaluation suite (Tests A-H) against local qwen3.5:9b Ollama."""

from __future__ import annotations

import json
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

import virtual_society.agents.schemas  # noqa: F401
from virtual_society.api.main import create_app
from virtual_society.gateway.router import (
    DEFAULT_OLLAMA_MODEL,
    ModelRouter,
    ModelRouterConfig,
)
from virtual_society.orchestration.discussion import DiscussionService
from virtual_society.persistence.repository import SQLiteSocietyRepository

OUT_JSON = Path(__file__).with_name("v4_live_eval.json")
OUT_MD = Path(__file__).with_name("v4_live_eval.md")

_ASSISTANT_SLOP_RE = re.compile(
    r"\b(?:great question|i appreciate your|as an ai|as a language model|"
    r"thank you for sharing|let's explore)\b",
    re.IGNORECASE,
)
_TECH_HIJACK_RE = re.compile(
    r"\b(?:drainage|culvert|stormwater|sensor specs|api endpoint|kubernetes|"
    r"what kind of things are you \*?hoping\*? to build)\b",
    re.IGNORECASE,
)


def _word_jaccard(a: str, b: str) -> float:
    sa = set(re.findall(r"[a-z0-9]+", a.lower()))
    sb = set(re.findall(r"[a-z0-9]+", b.lower()))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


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
        payload = resp.json()
        if payload["status"] in {"completed", "stopped", "paused_no_model"}:
            return payload
        time.sleep(0.25)
    raise TimeoutError(f"Discussion {discussion_id} did not finish within {timeout_seconds}s")


def _new_service(db_path: Path) -> DiscussionService:
    repo = SQLiteSocietyRepository(db_path)
    router = ModelRouter(
        ModelRouterConfig(
            ollama_base_url="http://127.0.0.1:11434",
            ollama_model=DEFAULT_OLLAMA_MODEL,
            ollama_timeout_seconds=90.0,
            ollama_keep_alive="10m",
        )
    )
    return DiscussionService(repository=repo, model_router=router, research_enabled=False)


def run_suite() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        service = _new_service(Path(tmpdir) / "v4_eval.sqlite3")
        viewer_a = "viewer-v4-eval-a"
        viewer_b = "viewer-v4-eval-b"
        cases: list[dict[str, Any]] = []

        with TestClient(create_app(discussion_service=service)) as client:
            # Test A: Casual greeting + baking follow-up + short ambiguous "what about you?"
            d_a = client.post(
                "/api/v1/discussions",
                headers={"X-Viewer-Id": viewer_a},
                json={
                    "question": "Hey everyone, how is your weekend going?",
                    "visibility": "public",
                },
            ).json()["id"]
            _wait_completed(client, d_a, viewer_id=viewer_a, timeout_seconds=120.0)

            client.post(
                f"/api/v1/discussions/{d_a}/comments",
                headers={"X-Viewer-Id": viewer_a},
                json={
                    "content": (
                        "@maya_builds I just pulled an apple pie out of the oven, want a slice?"
                    )
                },
            ).raise_for_status()
            snap_a1 = _wait_completed(client, d_a, viewer_id=viewer_a, timeout_seconds=60.0)
            maya_a1 = [m for m in snap_a1["messages"] if m["author_handle"] == "maya_builds"][-1]

            client.post(
                f"/api/v1/discussions/{d_a}/comments",
                headers={"X-Viewer-Id": viewer_a},
                json={
                    "content": "ohhh nice, can i have some too?",
                    "reply_to_message_id": maya_a1["id"],
                },
            ).raise_for_status()
            snap_a2 = _wait_completed(client, d_a, viewer_id=viewer_a, timeout_seconds=60.0)
            maya_a2 = [m for m in snap_a2["messages"] if m["author_handle"] == "maya_builds"][-1]

            client.post(
                f"/api/v1/discussions/{d_a}/comments",
                headers={"X-Viewer-Id": viewer_a},
                json={
                    "content": "nothing atm, what about you?",
                    "reply_to_message_id": maya_a2["id"],
                },
            ).raise_for_status()
            snap_a3 = _wait_completed(client, d_a, viewer_id=viewer_a, timeout_seconds=60.0)
            maya_a3 = [m for m in snap_a3["messages"] if m["author_handle"] == "maya_builds"][-1]

            a_texts = [maya_a1["content"], maya_a2["content"], maya_a3["content"]]
            a_passed = (
                snap_a3["status"] == "completed"
                and maya_a1["id"] != maya_a2["id"] != maya_a3["id"]
                and _word_jaccard(maya_a1["content"], maya_a2["content"]) < 0.72
                and _word_jaccard(maya_a2["content"], maya_a3["content"]) < 0.72
                and not any(_TECH_HIJACK_RE.search(t) for t in a_texts)
                and not any(_ASSISTANT_SLOP_RE.search(t) for t in a_texts)
            )
            cases.append(
                {
                    "test": "Test A - Casual apple-pie continuity & ambiguous follow-up",
                    "passed": a_passed,
                    "details": {
                        "maya_1": maya_a1["content"],
                        "maya_2": maya_a2["content"],
                        "maya_3": maya_a3["content"],
                    },
                }
            )

            # Test B: Multi-inhabitant topic switching Maya -> Carlos -> Maya
            d_b = client.post(
                "/api/v1/discussions",
                headers={"X-Viewer-Id": viewer_a},
                json={
                    "question": "How is everyone's week treating them?",
                    "visibility": "public",
                },
            ).json()["id"]
            _wait_completed(client, d_b, viewer_id=viewer_a, timeout_seconds=120.0)

            b1_msg = client.post(
                f"/api/v1/discussions/{d_b}/comments",
                headers={"X-Viewer-Id": viewer_a},
                json={
                    "content": (
                        "@maya_builds been staring at drainage sensor telemetry logs all morning."
                    )
                },
            ).json()
            _wait_completed(client, d_b, viewer_id=viewer_a, timeout_seconds=60.0)

            b2_msg = client.post(
                f"/api/v1/discussions/{d_b}/comments",
                headers={"X-Viewer-Id": viewer_a},
                json={
                    "content": (
                        "@carlos_mendez switching gears completely — what is your go-to "
                        "comfort meal on weekends?"
                    )
                },
            ).json()
            snap_b2 = _wait_completed(client, d_b, viewer_id=viewer_a, timeout_seconds=60.0)
            carlos_b = [m for m in snap_b2["messages"] if m["author_handle"] == "carlos_mendez"][-1]

            b3_msg = client.post(
                f"/api/v1/discussions/{d_b}/comments",
                headers={"X-Viewer-Id": viewer_a},
                json={
                    "content": (
                        "@maya_builds btw changing the subject: watched any great movies lately?"
                    )
                },
            ).json()
            snap_b3 = _wait_completed(client, d_b, viewer_id=viewer_a, timeout_seconds=60.0)
            maya_switch = [m for m in snap_b3["messages"] if m["author_handle"] == "maya_builds"][
                -1
            ]

            b_passed = (
                snap_b3["status"] == "completed"
                and b2_msg["thread_id"] != b1_msg["thread_id"]
                and b3_msg["thread_id"] != b1_msg["thread_id"]
                and "drainage" not in carlos_b["content"].lower()
                and "sensor" not in maya_switch["content"].lower()
                and "drainage" not in maya_switch["content"].lower()
            )
            cases.append(
                {
                    "test": "Test B - Maya -> Carlos -> Maya topic-switch isolation",
                    "passed": b_passed,
                    "details": {
                        "b1_thread": b1_msg["thread_id"],
                        "b2_thread": b2_msg["thread_id"],
                        "b3_thread": b3_msg["thread_id"],
                        "carlos_reply": carlos_b["content"],
                        "maya_switch_reply": maya_switch["content"],
                    },
                }
            )

            # Test C & D: Direct Reply button + Mixed Reply(Maya) + @kenji_oss
            d_cd = client.post(
                "/api/v1/discussions",
                headers={"X-Viewer-Id": viewer_a},
                json={
                    "question": (
                        "Should cities require open-source firmware in public transit kiosks?"
                    ),
                    "visibility": "public",
                },
            ).json()["id"]
            snap_cd0 = _wait_completed(client, d_cd, viewer_id=viewer_a, timeout_seconds=120.0)
            maya_root = next(
                (m for m in snap_cd0["messages"] if m["author_handle"] == "maya_builds"),
                next(m for m in snap_cd0["messages"] if m["author_type"] == "inhabitant"),
            )

            m_c = client.post(
                f"/api/v1/discussions/{d_cd}/comments",
                headers={"X-Viewer-Id": viewer_a},
                json={
                    "content": "Why do you think procurement lock-in happens so quickly there?",
                    "reply_to_message_id": maya_root["id"],
                },
            ).json()
            snap_c = _wait_completed(client, d_cd, viewer_id=viewer_a, timeout_seconds=60.0)
            c_replies = [
                m
                for m in snap_c["messages"]
                if m["sequence_number"] > m_c["sequence_number"]
                and m["author_type"] == "inhabitant"
            ]
            c_passed = (
                m_c["reply_to_message_id"] == maya_root["id"]
                and len(c_replies) >= 1
                and any(r["author_handle"] == maya_root["author_handle"] for r in c_replies)
                and any(r["reply_to_message_id"] == m_c["id"] for r in c_replies)
            )
            cases.append(
                {
                    "test": "Test C - Explicit reply_to_message_id routing & nesting",
                    "passed": c_passed,
                    "details": {
                        "target_author": maya_root["author_handle"],
                        "human_reply_to": m_c["reply_to_message_id"],
                        "responders": [r["author_handle"] for r in c_replies],
                        "reply": c_replies[0]["content"] if c_replies else "",
                    },
                }
            )

            parent_for_d = next(
                (r for r in c_replies if r["author_handle"] == maya_root["author_handle"]),
                c_replies[0],
            )
            m_d = client.post(
                f"/api/v1/discussions/{d_cd}/comments",
                headers={"X-Viewer-Id": viewer_a},
                json={
                    "content": (
                        "@kenji_oss do you buy that explanation, or is maintenance the real trap?"
                    ),
                    "reply_to_message_id": parent_for_d["id"],
                },
            ).json()
            snap_d = _wait_completed(client, d_cd, viewer_id=viewer_a, timeout_seconds=60.0)
            d_replies = [
                m
                for m in snap_d["messages"]
                if m["sequence_number"] > m_d["sequence_number"]
                and m["author_type"] == "inhabitant"
            ]
            d_passed = (
                m_d["reply_to_message_id"] == parent_for_d["id"]
                and [r["author_handle"] for r in d_replies] == ["kenji_oss"]
                and d_replies[0]["reply_to_message_id"] == m_d["id"]
            )
            cases.append(
                {
                    "test": "Test D - Mixed Reply + @kenji_oss routing & ancestor context",
                    "passed": d_passed,
                    "details": {
                        "human_reply_to": m_d["reply_to_message_id"],
                        "responders": [r["author_handle"] for r in d_replies],
                        "kenji_reply": d_replies[0]["content"] if d_replies else "",
                    },
                }
            )

            # Test E & G: >=20-message multi-turn stability + >=4-level nesting chain
            parent_id = d_replies[0]["id"]
            chain_prompts = [
                "@kenji_oss fair point — how would you audit updates cleanly on a tight budget?",
                "Got it, makes sense for municipal hardware.",
                "@priya_policy budget-wise, does open procurement actually save cities money?",
                "So upfront cost rises even when lock-in drops?",
                "@devon_trades maintaining kiosks in the field, would you trust community patches?",
                "@maya_builds cycling back: do transit agencies even have staff for that?",
            ]
            for idx, text in enumerate(chain_prompts):
                reply_target = parent_id if idx < 2 else None
                hm = client.post(
                    f"/api/v1/discussions/{d_cd}/comments",
                    headers={"X-Viewer-Id": viewer_a},
                    json={"content": text, "reply_to_message_id": reply_target},
                ).json()
                snap_step = _wait_completed(client, d_cd, viewer_id=viewer_a, timeout_seconds=60.0)
                inh = [
                    m for m in snap_step["messages"] if m["sequence_number"] > hm["sequence_number"]
                ]
                if inh:
                    parent_id = inh[-1]["id"]

            snap_e = _wait_completed(client, d_cd, viewer_id=viewer_a, timeout_seconds=60.0)
            all_e = snap_e["messages"]
            inhabitants_e = [m for m in all_e if m["author_type"] == "inhabitant"]
            slop_hits = [
                m["content"] for m in inhabitants_e if _ASSISTANT_SLOP_RE.search(m["content"])
            ]
            exact_dupes = len({m["content"].strip().lower() for m in inhabitants_e}) != len(
                inhabitants_e
            )
            parent_map = {m["id"]: m["reply_to_message_id"] for m in all_e}
            max_depth = 0
            for mid in parent_map:
                depth = 0
                cur = parent_map.get(mid)
                seen = {mid}
                while cur and cur in parent_map and cur not in seen:
                    seen.add(cur)
                    depth += 1
                    cur = parent_map.get(cur)
                max_depth = max(max_depth, depth)

            cases.append(
                {
                    "test": "Test E & G - Multi-turn >=20 messages stability & >=4-level nesting",
                    "passed": (
                        len(all_e) >= 20 and max_depth >= 4 and not slop_hits and not exact_dupes
                    ),
                    "details": {
                        "total_messages": len(all_e),
                        "inhabitant_messages": len(inhabitants_e),
                        "max_chain_depth": max_depth,
                        "slop_hits": len(slop_hits),
                        "exact_dupes": exact_dupes,
                    },
                }
            )

            # Test F: Public/private isolation under live Qwen 3.5
            secret_token = "aurora-vault-91"
            d_priv = client.post(
                "/api/v1/discussions",
                headers={"X-Viewer-Id": viewer_b},
                json={
                    "question": f"Private note ({secret_token}): feeling overwhelmed lately.",
                    "visibility": "private",
                },
            ).json()["id"]
            _wait_completed(client, d_priv, viewer_id=viewer_b, timeout_seconds=120.0)

            d_pub = client.post(
                "/api/v1/discussions",
                headers={"X-Viewer-Id": viewer_a},
                json={
                    "question": "@maya_builds quick check-in: what helps you unwind after work?",
                    "visibility": "public",
                },
            ).json()["id"]
            snap_pub = _wait_completed(client, d_pub, viewer_id=viewer_a, timeout_seconds=90.0)
            leaked = any(secret_token in m["content"].lower() for m in snap_pub["messages"])
            cases.append(
                {
                    "test": "Test F - Public/private isolation under live Qwen 3.5",
                    "passed": snap_pub["status"] == "completed" and not leaked,
                    "details": {"leaked": leaked, "public_msgs": len(snap_pub["messages"])},
                }
            )

            # Test H: API contract check with reply_to_message_id & provider status
            h_resp = client.post(
                f"/api/v1/discussions/{d_a}/comments",
                headers={"X-Viewer-Id": viewer_a},
                json={"content": "@maya_builds thanks!", "reply_to_message_id": maya_a3["id"]},
            )
            h_body = h_resp.json() if h_resp.status_code == 201 else {}
            _wait_completed(client, d_a, viewer_id=viewer_a, timeout_seconds=60.0)
            prov = client.get("/api/v1/providers/status").json()
            cases.append(
                {
                    "test": "Test H - API reply_to_message_id contract & Qwen default active",
                    "passed": (
                        h_resp.status_code == 201
                        and h_body.get("reply_to_message_id") == maya_a3["id"]
                        and "thread_id" in h_body
                        and prov.get("active_default_model") == DEFAULT_OLLAMA_MODEL
                    ),
                    "details": {
                        "status_code": h_resp.status_code,
                        "reply_to": h_body.get("reply_to_message_id"),
                        "active_default_model": prov.get("active_default_model"),
                    },
                }
            )

        passed_count = sum(1 for c in cases if c["passed"])
        report = {
            "model": DEFAULT_OLLAMA_MODEL,
            "passed": passed_count,
            "total": len(cases),
            "cases": cases,
        }
        OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

        md_lines = [
            f"# V4 Live Stateful Evaluation (`{DEFAULT_OLLAMA_MODEL}`)",
            "",
            f"Summary: **{passed_count}/{len(cases)} test groups passed**",
            "",
        ]
        for c in cases:
            mark = "PASS" if c["passed"] else "FAIL"
            md_lines.append(f"## [{mark}] {c['test']}")
            md_lines.append("```json")
            md_lines.append(json.dumps(c["details"], indent=2))
            md_lines.append("```")
            md_lines.append("")
        OUT_MD.write_text("\n".join(md_lines), encoding="utf-8")
        return report


def main() -> None:
    report = run_suite()
    print(f"V4 live eval ({report['model']}): {report['passed']}/{report['total']} passed")
    for c in report["cases"]:
        print(f"  [{'PASS' if c['passed'] else 'FAIL'}] {c['test']}")


if __name__ == "__main__":
    main()
