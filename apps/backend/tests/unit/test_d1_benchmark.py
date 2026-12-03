"""Unit tests for D1 benchmark statistics, decision logic, and Markdown report rendering."""

from evaluation.d1_latency_benchmark import (
    TrialMetrics,
    compute_summary_stats,
    decide_concurrency_outcome,
    render_markdown_report,
)


def _make_trial(
    *,
    label: str,
    mode: str,
    concurrency: int,
    phase1_ms: float,
    total_ms: float,
    status: str = "completed",
    failed: int = 0,
) -> TrialMetrics:
    return TrialMetrics(
        label=label,
        mode=mode,
        trial_index=1,
        concurrency=concurrency,
        question="Test topic",
        status=status,
        participants_count=3,
        initial_responses=3,
        social_responses=2,
        total_responses=5,
        model_calls_ok=5 if failed == 0 else 4,
        model_calls_failed=failed,
        phase1_ms=phase1_ms,
        phase2_ms=total_ms - phase1_ms,
        total_ms=total_ms,
        input_tokens=400,
        output_tokens=200,
        mean_call_ms=phase1_ms / 3.0,
        median_call_ms=phase1_ms / 3.0,
    )


def test_compute_summary_stats_handles_empty_and_spread() -> None:
    """Summary stats accurately compute median, mean, min, max, stdev, and IQR."""
    assert compute_summary_stats([])["count"] == 0
    stats = compute_summary_stats([1000.0, 1200.0, 1100.0, 1500.0, 1300.0])
    assert stats["count"] == 5
    assert stats["min_ms"] == 1000.0
    assert stats["max_ms"] == 1500.0
    assert stats["median_ms"] == 1200.0
    assert stats["mean_ms"] == 1220.0
    assert stats["iqr_ms"] == 200.0


def test_decide_concurrency_outcome_retains_sequential_unless_meaningful_and_reliable() -> None:
    """Decision rule retains sequential when speedup <10% or failures appear."""
    seq = [
        _make_trial(label=f"s{i}", mode="seq", concurrency=1, phase1_ms=6000.0, total_ms=10000.0)
        for i in range(5)
    ]
    conc_same = [
        _make_trial(label=f"c{i}", mode="conc", concurrency=2, phase1_ms=5900.0, total_ms=9900.0)
        for i in range(5)
    ]
    res_same = decide_concurrency_outcome(seq, conc_same)
    assert res_same["adopt_concurrency"] is False
    assert res_same["decision"] == "retain_sequential_execution"

    conc_faster_but_failed = [
        _make_trial(
            label="c0",
            mode="conc",
            concurrency=2,
            phase1_ms=4000.0,
            total_ms=7000.0,
            status="paused_no_model",
            failed=1,
        ),
        *[
            _make_trial(
                label=f"c{i}", mode="conc", concurrency=2, phase1_ms=4000.0, total_ms=7000.0
            )
            for i in range(1, 5)
        ],
    ]
    res_fail = decide_concurrency_outcome(seq, conc_faster_but_failed)
    assert res_fail["adopt_concurrency"] is False

    conc_clean_win = [
        _make_trial(label=f"c{i}", mode="conc", concurrency=2, phase1_ms=4200.0, total_ms=7800.0)
        for i in range(5)
    ]
    res_win = decide_concurrency_outcome(seq, conc_clean_win)
    assert res_win["adopt_concurrency"] is True
    assert res_win["decision"] == "adopt_bounded_phase1_concurrency_2"


def test_render_markdown_report_contains_required_metadata_and_tables() -> None:
    """Report renderer produces structured tables for cold, warm sequential, and c=2 trials."""
    from dataclasses import asdict

    cold = _make_trial(
        label="cold-1", mode="cold", concurrency=1, phase1_ms=9000.0, total_ms=14000.0
    )
    seq = [_make_trial(label="s1", mode="seq", concurrency=1, phase1_ms=6000.0, total_ms=10000.0)]
    conc = [_make_trial(label="c1", mode="conc", concurrency=2, phase1_ms=5950.0, total_ms=9950.0)]
    report = {
        "generated_at": "2026-12-03T14:20:00+00:00",
        "environment": {
            "python_version": "3.12.15",
            "platform": "Windows-11",
            "processor": "Intel Core",
            "ram_gb": 23.64,
            "gpu_before": "RTX 5050, 8151 MiB",
            "gpu_after": "RTX 5050, 8151 MiB",
            "db_isolation": "tempfile",
            "ollama": {"configured_model": "qwen3.5:9b", "ollama_version": "0.40.19"},
            "ollama_after": {"ps_snapshot": []},
        },
        "cold_trial": asdict(cold),
        "warm_sequential_trials": [asdict(t) for t in seq],
        "warm_concurrent_trials": [asdict(t) for t in conc],
        "concurrency_evaluation": decide_concurrency_outcome(seq, conc),
    }
    md = render_markdown_report(report)
    assert "D1 Local Discussion Latency Benchmark Report" in md
    assert "qwen3.5:9b" in md
    assert "retain_sequential_execution" in md
    assert "cold-1" in md
