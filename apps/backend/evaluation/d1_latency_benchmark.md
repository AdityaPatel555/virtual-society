# D1 Local Discussion Latency Benchmark Report

- **Generated (UTC):** `2026-12-03T14:23:58.235827+00:00`
- **Model:** `qwen3.5:9b`
- **Ollama Version:** `0.40.19`
- **Python Version:** `3.12.15`
- **OS / CPU:** `Windows-11-10.0.26300-SP0` / `Intel64 Family 6 Model 186 Stepping 2, GenuineIntel`
- **System RAM (GB):** `23.64`
- **GPU (Initial -> Post-Benchmark):** `NVIDIA GeForce RTX 5050 Laptop GPU, 8151 MiB, 786 MiB, 7125 MiB` -> `NVIDIA GeForce RTX 5050 Laptop GPU, 8151 MiB, 7082 MiB, 829 MiB`
- **Generation Settings:** `num_ctx=4096`, `think=False` (`qwen3*`), `top_p=0.92`, `top_k=40`, `min_p=0.05`, `repeat_penalty=1.16`, `keep_alive=15m`
- **Database Isolation:** Disposable per-trial temporary SQLite files (`tempfile.TemporaryDirectory SQLite per trial`)

## Cold vs Warm Sequential Summary

| Suite | Trials | Phase 1 Median (ms) | Phase 1 IQR (ms) | Total Median (ms) | Total IQR (ms) | Failures |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Cold sequential (unloaded) | 1 | 22129.1 | - | 38853.8 | - | 0 |
| Warm sequential (`c=1`) | 5 | 14206.0 | 1451.4 | 26117.7 | 2769.6 | 0 |
| Warm bounded Phase 1 (`c=2`) | 5 | 12263.7 | 1510.2 | 22708.4 | 15458.0 | 0 |

## Concurrency Evaluation Decision

- **Decision:** `retain_sequential_execution`
- **Phase 1 median speedup (`c=2` vs `c=1`):** `13.67%`
- **Phase 1 max tail (`c=1` vs `c=2`):** `14417.5 ms` -> `16277.7 ms`
- **Per-call mean latency (`c=1` vs `c=2`):** `2259.08 ms` -> `3338.63 ms` (`1.48x`)
- **Rationale:** Retain existing sequential execution (`c=1`) when bounded `c=2` fails to deliver >=15% median speedup without tail regression, per-call GPU contention (>1.35x slower per request), or higher VRAM saturation.
- **Ollama `ps` snapshot after runs:** `[{"name": "qwen3.5:9b", "model": "qwen3.5:9b", "size": 5606337412, "digest": "56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90", "details": {"parent_model": "", "format": "gguf", "family": "qwen35", "families": ["qwen35"], "parameter_size": "9.0B", "quantization_level": "Q4_K_M"}, "expires_at": "2026-12-03T20:08:58.0999196+05:30", "size_vram": 5606337412, "context_length": 4096, "runner": "llamacpp"}]`

## Per-Trial Measurements

| Trial | Mode | c | Status | Participants | Replies (P1/P2) | Phase 1 (ms) | Phase 2 (ms) | Total (ms) | Tokens (in/out) | Mean Call (ms) |
| --- | --- | ---: | --- | ---: | --- | ---: | ---: | ---: | --- | ---: |
| cold-1 | cold_sequential | 1 | `completed` | 5 | 5/6 | 22129.1 | 16724.7 | 38853.8 | 9550/1211 | 3229.1 |
| warm-seq-1 | warm_sequential | 1 | `completed` | 5 | 5/4 | 14417.5 | 11700.1 | 26117.7 | 8320/1011 | 2365.7 |
| warm-seq-2 | warm_sequential | 1 | `completed` | 5 | 5/0 | 14206.0 | 4490.2 | 18696.2 | 4915/666 | 2327.9 |
| warm-seq-3 | warm_sequential | 1 | `completed` | 5 | 5/3 | 14404.1 | 14262.3 | 28666.5 | 10195/1091 | 2197.7 |
| warm-seq-4 | warm_sequential | 1 | `completed` | 4 | 4/3 | 11159.9 | 12626.1 | 23786.0 | 7256/924 | 2370.0 |
| warm-seq-5 | warm_sequential | 1 | `completed` | 5 | 5/3 | 12952.7 | 13602.9 | 26555.6 | 9710/980 | 2034.1 |
| warm-conc2-1 | warm_phase1_c2 | 2 | `completed` | 5 | 5/5 | 16277.7 | 20163.0 | 36440.6 | 10869/1335 | 3746.2 |
| warm-conc2-2 | warm_phase1_c2 | 2 | `completed` | 5 | 5/0 | 12225.8 | 3830.6 | 16056.4 | 4716/563 | 3118.1 |
| warm-conc2-3 | warm_phase1_c2 | 2 | `completed` | 5 | 5/6 | 13736.0 | 18074.0 | 31810.0 | 10018/1238 | 3217.1 |
| warm-conc2-4 | warm_phase1_c2 | 2 | `completed` | 4 | 4/3 | 11623.9 | 11084.6 | 22708.4 | 6338/877 | 3448.9 |
| warm-conc2-5 | warm_phase1_c2 | 2 | `completed` | 5 | 5/0 | 12263.7 | 4088.2 | 16351.9 | 4505/615 | 3163.0 |
