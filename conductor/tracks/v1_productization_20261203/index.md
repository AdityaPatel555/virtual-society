# Track: Virtual Society V1.0 Productization (`v1_productization_20261203`)

## Objective

Move Virtual Society from a well-tested local prototype to a polished, reliable, local-first, single-user V1.0 product for Windows—preserving existing cognition, memory, threading, personality behavior, zero-paid-inference guarantees, and the minimalist Society Lobby / Reddit-like discussion UI.

## Preserved Product Decisions

- **Local-first & single-user:** SQLite remains the primary database; no multi-user authentication or hosted deployment scope in V1.0.
- **Population:** The ten existing fictional inhabitants in `cognition/population.py` remain the initial population.
- **Zero-paid-inference:** Local Ollama inference remains the default; no paid endpoints or mandatory subscriptions.
- **Private-mode boundary:** Private discussions must never reach cloud providers without explicit user consent (`VIRTUAL_SOCIETY_ALLOW_CLOUD_PRIVATE=true`).
- **UI continuity:** Preserve the minimalist monochrome Society Lobby (`HomePage.tsx`) and nested-thread discussion interface (`DiscussionPage.tsx`).

## Milestones

| Milestone | Focus | Status |
|---|---|---|
| **Milestone A** | Reliability and Privacy (+ CI frontend unit tests) | `[x]` Completed |
| **Milestone B** | Essential User Workflows | `[x]` Completed |
| **Milestone C** | Production-Ready Local Runtime (Windows-first) | `[x]` Completed |
| **Milestone D** | Performance and Transparency | `[ ]` Pending |

## Status

- **State:** In Progress (`[~]`)
- **Started:** 2026-12-03
- **Spec:** [spec.md](./spec.md)
- **Plan:** [plan.md](./plan.md)
