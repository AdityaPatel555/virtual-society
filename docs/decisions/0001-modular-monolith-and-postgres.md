# ADR 0001: Modular Monolith, PostgreSQL, Backend-First Simulation, and Selective LLM Inference

- **Status:** Accepted
- **Date:** 2026-11-27
- **Primary Sources:**
  - `docs/system-design.md` (Sections 1, 2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 18, 19)
  - `docs/implementation-blueprint.md` (Sections 1, 2, 3, 4, 7, 9, 11, 12, 14, 16)

---

## Context

Virtual Society is a persistent multi-agent social simulation platform whose flagship feature is **Ask the Society**: selecting an audience of clearly disclosed fictional AI inhabitants, collecting independent initial opinions, running a bounded sparse debate, updating opinions through deterministic and auditable logic, and producing a structured report.

Because this project is built incrementally by a solo developer, early architectural choices must keep local setup simple, avoid operational sprawl, keep simulation outputs reproducible and cost-bounded, and leave clean seams for future scale only when real measurements justify it.

---

## Decisions

### 1. Start with a Python Modular Monolith (Not Microservices)

We organize the backend as a single Python codebase under `apps/backend/src/virtual_society/` with strict internal domain packages planned for later milestones (`worlds`, `agents`, `social`, `simulation`, `gateway`, `events`) plus supporting packages (`api`, `db`, `workers`, `core`), as specified in `docs/system-design.md` (§§3–5) and `docs/implementation-blueprint.md` (§§2–3).

- **Why:** A solo developer does not benefit from managing network boundaries, distributed deployments, Kubernetes, or service meshes across six small domains (`system-design.md` §2.1, §2.2, §3 Principle 1, §18). API requests and optional background workers can still run as separate processes later while sharing the same Python modules and database (`system-design.md` §3 Principle 1, §4.1).
- **What this avoids now:** Microservices, Kubernetes, and Kafka.
- **When to revisit:** When independent scaling or separate team ownership becomes necessary (`system-design.md` §3.1).

### 2. Use PostgreSQL as the Primary System of Record

PostgreSQL will store all durable world state, identities, opinions, history provenance, memories, directed relationships, simulation progress, transactional outbox events, SSE replay logs, and model usage accounting (`system-design.md` §3 Principle 2, §11.1–11.3; `implementation-blueprint.md` §§2, 9).

- **Why:**
  - **Strong relational integrity and world isolation:** World-scoped tables use `world_id NOT NULL`, composite `(world_id, id)` foreign keys, and PostgreSQL Row-Level Security (`FORCE ROW LEVEL SECURITY` with transaction-local `SET LOCAL`) to enforce strict isolation between Global Society, Custom Societies, and Private Laboratories (`system-design.md` §3 Principle 6, §11.4).
  - **One operational store before adding specialized services:** Transactional `outbox_events` and persisted SSE events (`Last-Event-ID`) avoid adding Redis or a separate broker on day one; relational directed edges avoid Neo4j; SQL metadata/keyword/recency/importance retrieval avoids a separate vector database; and DBOS (when added later for multi-step crash recovery) checkpoints directly in PostgreSQL (`system-design.md` §3.1, §7.1, §8, §12.3–12.4; `implementation-blueprint.md` §§2, 11, 16).
- **What this avoids now:** SQLite in production, Redis, Celery, Neo4j, Qdrant, and premature `pgvector` indexes.
- **When to revisit:** Add `pgvector` only when paraphrase/cross-language recall tests show SQL retrieval is insufficient (`system-design.md` §7.1, §11.5); evaluate Redis or Neo4j only when measured benchmarks prove PostgreSQL is a bottleneck (`system-design.md` §3 Principle 9, §3.1).

### 3. Follow a Lean, Backend-First Simulation Architecture

We prioritize building and verifying a **10-agent local simulation engine** before building social feeds, autonomous background loops, or polished frontend screens (`system-design.md` §§1, 16–19; `implementation-blueprint.md` §§1, 4, 5, 14).

- **Why:** The hardest engineering problems in Virtual Society are simulation fidelity, preventing persona collapse and sycophantic consensus, enforcing world/memory privacy boundaries, and proving deterministic opinion updates (`system-design.md` §1.1, §3 Principles 5 & 7, §9, §18; `implementation-blueprint.md` §1). A social feed UI cannot compensate for a weak or non-reproducible simulation engine.
- **How this works in practice:**
  - Opinion updates live in pure, deterministic Python math (`implementation-blueprint.md` §7) with clamped per-round movement and immutable provenance records (`system-design.md` §9.2–9.3).
  - Database tables and dependencies (`SQLAlchemy`, `Alembic`, `PydanticAI`, `DBOS`, `shadcn/ui`) are added incrementally in the phase that actually needs them rather than installed on day one (`system-design.md` §11.2; `implementation-blueprint.md` §§3–4, 9).

### 4. Use Selective Rather Than Continuous LLM Inference

Stored inhabitants are **not** run on a continuous timer that sends LLM calls for every agent (`system-design.md` §1, §2.2, §3 Principles 3 & 4, §13.4).

- **Why:** Continuous per-agent LLM loops cause cost runaway, spam loops, and unscalable concurrency (`system-design.md` §1, §18; `implementation-blueprint.md` §12.6, §14). Separating stored population from eligible agents, active decision cycles, and concurrent model requests is the most important cost and scalability decision in the system (`system-design.md` §1).
- **How this works in practice:**
  - **Tiered task levels (Levels 0–3):** Routine mechanics (sleep/wake curves, cooldowns, eligibility, ranking, `do_nothing` no-ops) stay at Level 0 (deterministic Python/SQL, zero LLM calls). Fast models (Level 1), stronger reasoning models (Level 2), and synthesis models (Level 3) are invoked selectively (`system-design.md` §6.3–6.4).
  - **LLMs propose; code disposes:** Models return constrained structured outputs (such as `AgentDecision` or `ArgumentAssessment`), while application code validates permissions, world boundaries, moderation, and budgets before changing state (`system-design.md` §3 Principle 4, §6.5, §14.1).
  - **Sparse debate & central `ModelGateway`:** Simulations use sparse debate pods instead of all-to-all messaging (`system-design.md` §10.2) and route all model requests through a single gateway enforcing token limits, timeouts, retries, upfront budget reservation, and cost accounting (`system-design.md` §13.1–13.2).

---

## Consequences

- **Positive:** Simple local onboarding (`uv` + `pnpm` + optional Docker Compose PostgreSQL), zero wasted infrastructure setup, clear module boundaries, predictable costs, and strong testability with fake providers before calling live models.
- **Trade-offs:** Deferring Redis, vector databases, and microservices means horizontal multi-instance scaling and deep semantic retrieval will require deliberate additions later—guided by measured tests and benchmarks rather than guesswork.
