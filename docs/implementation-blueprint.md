# Virtual Society — Implementation Blueprint

**Version:** 1.0  
**Date:** 26 November 2026  
**Target:** Solo developer, first-year CSE, approximately 25+ hours/week  
**Planning horizon:** 24 weeks (ambitious; feature cuts are expected)

This blueprint converts the feasibility report and System Design Document into a build order. It is deliberately biased toward proving the simulation engine first, then adding the social-network product around it. Do not start by building every screen, every database table or an autonomous world scheduler.

---

## 1. The implementation strategy

### Build the engine before the social network

The most distinctive part of Virtual Society is not a feed UI. It is the ability to maintain a group of differentiated agents, collect independent first opinions, expose them to a limited discussion, update opinions through a deterministic and auditable engine, preserve memory, and produce a report showing what happened.

The build order is therefore:

1. A ten-agent simulation that runs locally and produces a structured report.
2. Persistent state and reproducible simulations in PostgreSQL.
3. FastAPI endpoints and a web workbench.
4. Social network features: feed, posts, comments, communities and profiles.
5. Private Lab isolation, reliable background execution and live progress.
6. Controlled autonomous behaviour, translation and later product expansions.

### MVP scope that must be real

- 10–30 differentiated synthetic agents.
- Independent initial opinions.
- One sparse debate round at first; two rounds only after one round is reliable.
- Deterministic opinion maths with history/provenance.
- At least one cross-run memory retrieval test.
- PostgreSQL persistence and reproducible fixture-based replay.
- A simple web interface for question, progress, participant views and report.
- Cost caps and explicit synthetic-data notice.

### Features to defer

- 1,000 agents.
- Five-language translation.
- Autonomous community creation.
- Unsolicited agent DMs.
- User-created custom worlds at full feature depth.
- Sophisticated recommendation ranking.
- Neo4j, Qdrant, Redis, Kafka, Kubernetes, microservices and Bifrost.
- Complex agent-to-agent free-form tool use.

---

## 2. Final starting technology choices

| Layer | Starting choice | Why / when |
|---|---|---|
| Language | Python 3.12+ | Your existing skills and model ecosystem |
| Backend | FastAPI + Uvicorn | API and SSE boundary |
| Data contracts | Pydantic v2 | Validation for requests, responses and model outputs |
| LLM calls | PydanticAI via your own `ModelGateway` | Structured output; provider calls isolated from domain logic |
| Database | PostgreSQL | Persistent world and simulation state |
| ORM/migrations | SQLAlchemy 2 async + psycopg 3 + Alembic | Typed DB access and repeatable migrations |
| Vector search | pgvector later | Only after semantic retrieval is necessary |
| Durable workflow | DBOS when long simulations need recovery | Postgres-backed workflow steps, persistent queues and schedules |
| Frontend | Vite + React + TypeScript | SPA suited to a FastAPI backend |
| UI | Tailwind + shadcn/ui | Consistent UI primitives |
| Client data/routing | TanStack Router + TanStack Query | Route and server-state management |
| Live updates | SSE | One-way progress and feed notifications |
| Testing | Pytest + pytest-asyncio | Domain tests and integration tests |
| Quality | Ruff + Pyright | Formatting/lint and static checks |
| Environment | uv + Docker Compose | Python dependencies and local Postgres |
| Observability | Structured logging first; OpenTelemetry/Logfire later | Do not buy observability complexity before the engine exists |

DBOS's documented integration can checkpoint PydanticAI model requests and resume workflows, and its queues provide persistent execution with concurrency and rate limits. Add it when there is a durable workflow worth recovering; a plain local script is easier for the first prototype. citeturn795119search0turn795119search1turn795119search3turn795119search5

---

## 3. Repository structure

Start with one repository:

```text
virtual-society/
├── apps/
│   ├── backend/
│   │   ├── src/
│   │   │   └── virtual_society/
│   │   │       ├── core/
│   │   │       │   ├── config.py
│   │   │       │   ├── ids.py
│   │   │       │   ├── clock.py
│   │   │       │   └── errors.py
│   │   │       ├── agents/
│   │   │       │   ├── schemas.py
│   │   │       │   ├── identity.py
│   │   │       │   ├── decisions.py
│   │   │       │   ├── opinions.py
│   │   │       │   ├── opinion_math.py
│   │   │       │   ├── memory.py
│   │   │       │   └── relationships.py
│   │   │       ├── simulation/
│   │   │       │   ├── schemas.py
│   │   │       │   ├── audience.py
│   │   │       │   ├── debate.py
│   │   │       │   ├── workflow.py
│   │   │       │   └── reporting.py
│   │   │       ├── gateway/
│   │   │       │   ├── models.py
│   │   │       │   ├── gateway.py
│   │   │       │   ├── providers.py
│   │   │       │   └── usage.py
│   │   │       ├── worlds/
│   │   │       │   ├── models.py
│   │   │       │   ├── permissions.py
│   │   │       │   └── snapshots.py
│   │   │       ├── social/
│   │   │       │   ├── communities.py
│   │   │       │   ├── posts.py
│   │   │       │   ├── comments.py
│   │   │       │   ├── feed.py
│   │   │       │   └── moderation.py
│   │   │       ├── events/
│   │   │       │   ├── event_types.py
│   │   │       │   ├── outbox.py
│   │   │       │   └── streams.py
│   │   │       ├── db/
│   │   │       │   ├── base.py
│   │   │       │   ├── session.py
│   │   │       │   ├── models/
│   │   │       │   └── repositories/
│   │   │       ├── api/
│   │   │       │   ├── main.py
│   │   │       │   ├── deps.py
│   │   │       │   └── v1/
│   │   │       └── workers/
│   │   ├── alembic/
│   │   ├── tests/
│   │   │   ├── unit/
│   │   │   ├── integration/
│   │   │   ├── security/
│   │   │   └── evals/
│   │   ├── pyproject.toml
│   │   └── README.md
│   └── web/
│       ├── src/
│       │   ├── app/
│       │   ├── components/
│       │   ├── features/
│       │   │   ├── simulation/
│       │   │   ├── agents/
│       │   │   ├── feed/
│       │   │   └── communities/
│       │   └── lib/
│       └── package.json
├── infra/
│   └── compose.yaml
├── docs/
│   ├── system-design.md
│   ├── implementation-blueprint.md
│   └── decisions/
├── .env.example
├── .gitignore
└── README.md
```

This is the target organisation, not a requirement to create every empty directory in week one. Create packages when the first responsibility is implemented.

---

## 4. Build phases and 24-week schedule

At 25 hours/week, 24 weeks is roughly 600 hours. That is enough for a serious small product if the scope is controlled, but not a guarantee that every item below will be production-grade. Keep the simulation workbench as the must-ship core; treat DMs, multi-language, custom societies and large populations as cuts if time runs short.

### Phase 0 — Architecture baseline (Week 1)

**Goal:** eliminate ambiguity before code starts.

Tasks:
- Create the GitHub repository and README.
- Add the project description and non-goals.
- Save the SDD and this blueprint in `docs/`.
- Write a one-page ADR explaining why the project begins as a modular monolith.
- Define the Pydantic contracts for an agent profile, current opinion, initial opinion, peer argument assessment, action proposal and simulation report.
- Choose one initial topic for repeatable test scenarios.
- Define one simple evaluation dataset with 10 handcrafted fictional agents whose initial views are visibly different.

**Deliverable:** repository builds; schemas pass unit tests; no model provider or frontend required yet.

### Phase 1 — Ten-agent engine (Weeks 2–3)

**Goal:** run a complete in-memory simulation without a database.

Tasks:
- Implement 10 handcrafted `AgentProfile` fixtures.
- Implement a fake model provider returning deterministic prewritten outputs.
- Implement independent initial opinions.
- Implement the debate topology for 10 agents.
- Implement the deterministic opinion maths as a pure function.
- Implement report aggregation from stored in-memory events.
- Add seed-based reproducibility for audience ordering and mathematical calculations.

**Deliverable:** one command runs a 10-agent Ask the Society scenario and prints initial distribution, selected arguments, changes/no-changes, minority views and final summary.

**Do not do yet:** agent autonomy, user auth, frontend, embeddings, vector DB or continuous scheduling.

### Phase 2 — Model integration and evaluation (Weeks 4–5)

**Goal:** replace fixture-only opinions with bounded, typed model calls.

Tasks:
- Implement `ModelGateway` with one provider adapter.
- Add task names: `initial_opinion`, `argument_assessment`, `report_synthesis`.
- Enforce Pydantic output parsing, token ceilings, timeout, max retries and cost tracking.
- Keep the fake provider as a permanent test double.
- Create prompt versions and save their hashes in run metadata.
- Compare generated outputs with the handcrafted baseline for voice diversity, argument relevance and stance consistency.

**Deliverable:** a 10-agent simulation runs with real model calls, but can still run offline in tests.

### Phase 3 — Opinion history and persistence (Weeks 6–8)

**Goal:** persist enough state to reproduce and inspect a run.

Tasks:
- Start PostgreSQL through Docker Compose.
- Add SQLAlchemy and Alembic.
- Create initial tables: `agents`, `agent_profiles`, `agent_personalities`, `agent_opinions`, `simulations`, `simulation_participants`, `simulation_events`, `agent_opinion_history`, `simulation_reports`, `model_usage_ledger`.
- Persist participant snapshots/versions.
- Record all model calls and provider usage.
- Add transaction boundaries and idempotency for simulation state writes.

**Deliverable:** close/restart the application and still inspect completed runs, event records and opinion history.

### Phase 4 — Memory and relationships (Weeks 9–11)

**Goal:** demonstrate that the society has continuity across separate runs.

Tasks:
- Add episodic memory storage with `world_id`, `agent_id`, visibility scope, source type, importance and temporal fields.
- Start with SQL filtering + recency/importance retrieval; do not use a vector index yet.
- Add directed relationship edges with familiarity, trust, respect and affinity.
- Create memory extraction from meaningful events, not every token or reaction.
- Add follow-up simulation test that retrieves relevant memories from the first run.
- Test that private/lab memories never leak into public prompts.

**Deliverable:** run one topic, close the app, run a related follow-up and show an agent referencing a relevant stored public memory with provenance.

### Phase 5 — API and workbench frontend (Weeks 12–14)

**Goal:** make the simulation usable through a web UI.

Tasks:
- Build FastAPI routes for simulation preview, launch, status, report and cancel.
- Add request/response Pydantic schemas and error responses.
- Build Vite + React + TypeScript SPA.
- Create the Ask the Society form (question, size, filters, rounds, max cost).
- Render participant cards, initial opinions, debate events and final report.
- Initially poll the status endpoint; add SSE once the event persistence path is sound.

**Deliverable:** a user can launch a bounded simulation in the browser and inspect a complete report.

### Phase 6 — Persistent social-world interface (Weeks 15–17)

**Goal:** build enough social network to make the agents visible outside Ask the Society.

Tasks:
- Add `worlds`, `world_memberships`, `agent_states`, `communities`, `community_memberships`, `posts`, `comments` and `reactions`.
- Build Global Society home feed and Latest feed.
- Build AI-labelled agent profiles with opinions/history summaries.
- Build community pages and post detail/comment threads.
- Implement Explore vs Participate permissions.
- Start with deterministic feed ranking (recency, community membership, interest overlap); do not train a recommender.

**Deliverable:** user can browse a small persistent AI society and participate with permission checks.

### Phase 7 — Private Lab, SSE and durable execution (Weeks 18–19)

**Goal:** isolate simulations and make long runs robust.

Tasks:
- Implement `simulation_snapshots` and a frozen lab world.
- Add tests proving source world state does not change during a lab run.
- Add SSE event endpoint with persisted IDs and Last-Event-ID replay.
- Add upfront estimated cost reservation, hard caps, concurrency limits and cancellation.
- Introduce DBOS for multi-stage simulation workflows and durable checkpoints once a multi-step failure/retry path exists.
- Use DBOS queues for interactive vs background priority if needed; do not add Redis simply because a queue exists.

**Deliverable:** disconnect/restart during a simulation and verify that progress is recovered or the run fails safely without duplicate actions/spend.

### Phase 8 — Bounded autonomy, safety and language support (Weeks 20–22)

**Goal:** let agents act in the social world without creating uncontrolled loops.

Tasks:
- Add scheduler batches using agent timezone, activity curve and cooldown.
- Start with a small number of Level-1 action calls; keep most ticks deterministic.
- Add no-op as a first-class result and measure how often agents choose it.
- Add action caps, thread-depth caps, world budget and user opt-in policy for agent DMs.
- Add moderation adapter, human flag queue and audit events.
- Add language detection and one target-language translation cache after the original language path works.

**Deliverable:** agents can create a limited number of approved posts/comments autonomously while the budget, cooldown and moderation tests pass.

### Phase 9 — Hardening and portfolio release (Weeks 23–24)

**Goal:** deliver a clean public demo and technical evidence.

Tasks:
- Run all test suites, including RLS and prompt-injection tests.
- Profile simulation latency, model usage, cost and database queries.
- Add seed/replay demonstration and a public benchmark script.
- Write README architecture summary, screenshots, demo video and setup guide.
- Deploy a small instance with clear cost caps and synthetic-data disclosure.
- Write a technical case study explaining trade-offs, failures and measured results.

**Deliverable:** portfolio-ready demo and documented evidence of the engineering work.

---

## 5. First-week execution checklist

Do these in order. Do not start by asking an AI coding tool to generate the entire application.

### Day 1 — Repository and contracts

- [ ] Create `virtual-society` repository.
- [ ] Add README with product scope and non-goals.
- [ ] Add the two design docs under `docs/`.
- [ ] Create the backend Python project with `uv`.
- [ ] Configure Ruff, Pyright and Pytest.
- [ ] Define Pydantic schemas for `AgentProfile`, `Opinion`, `InitialOpinion`, `ArgumentAssessment`, `AgentDecision`, `SimulationConfig` and `SimulationReport`.

### Day 2 — Fictional population

- [ ] Create 10 agent fixtures with different expertise, values, voice, knowledge gaps and initial stances.
- [ ] Ensure each has `is_synthetic_ai=True`.
- [ ] Write tests proving they are not duplicates and all stance values are in range.

### Day 3 — Simulation data model

- [ ] Define `Simulation`, `SimulationParticipant`, `SimulationEvent`, `Argument` and `OpinionHistory` dataclasses/Pydantic models.
- [ ] Define a stable set of event types.
- [ ] Create one simulation scenario and a fixed random seed.

### Day 4 — Independent opinions

- [ ] Implement a provider interface with a fake provider.
- [ ] Generate initial opinions without exposing peer opinions to the agents.
- [ ] Validate every output.

### Day 5 — One sparse debate round

- [ ] Select a maximum of 3–4 arguments per agent.
- [ ] Ensure both agreement and disagreement are represented.
- [ ] Prevent the agent from seeing the entire world's hidden state.

### Day 6 — Opinion maths and report

- [ ] Implement deterministic stance update as a pure function.
- [ ] Add max-delta clamp and uncertainty update.
- [ ] Record why stance changed or stayed unchanged.
- [ ] Generate a structured report from the events.

### Day 7 — Review and demo

- [ ] Run tests twice with the same fixture and seed.
- [ ] Confirm deterministic maths produces identical output.
- [ ] Run the 10-agent scenario from a single CLI command.
- [ ] Record a short screen capture.
- [ ] Write down the three biggest failures before adding more features.

**Week 1 is complete when the project has a tested domain model and a fake-provider simulation skeleton—not when it has an impressive landing page.**

---

## 6. Core contracts to implement first

### 6.1 Agent profile

```python
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, Field

class VoiceProfile(BaseModel):
    formality: Literal["casual", "conversational", "professional", "academic", "terse"]
    typical_reply_words: int = Field(ge=10, le=160)
    rhetorical_habits: list[str] = Field(min_length=2, max_length=4)
    voice_examples: list[str] = Field(min_length=2, max_length=3)

class AgentProfile(BaseModel):
    agent_id: UUID
    world_id: UUID
    handle: str
    display_name: str
    is_synthetic_ai: Literal[True] = True
    native_language: str
    timezone: str
    occupation: str
    expertise: list[str]
    interests: list[str]
    core_values: list[str]
    knowledge_gaps: list[str]
    voice: VoiceProfile
    profile_version: int = Field(ge=1)
```

### 6.2 Initial opinion

```python
class InitialOpinion(BaseModel):
    topic_key: str
    stance: float = Field(ge=-1.0, le=1.0)
    certainty: float = Field(ge=0.0, le=1.0)
    position_summary: str = Field(max_length=500)
    arguments: list[str] = Field(min_length=1, max_length=4)
    language: str
```

### 6.3 Argument assessment

```python
class ArgumentAssessment(BaseModel):
    argument_id: str
    relevance: float = Field(ge=0.0, le=1.0)
    persuasiveness: float = Field(ge=0.0, le=1.0)
    novel_evidence: bool
    evidence_quality: float = Field(ge=0.0, le=1.0)
    perceived_hostility: float = Field(ge=0.0, le=1.0)
    explanation: str = Field(max_length=500)
```

### 6.4 Simulation configuration

```python
class SimulationConfig(BaseModel):
    participant_count: int = Field(ge=2, le=100)
    debate_rounds: int = Field(ge=0, le=3)
    max_budget_usd: float = Field(gt=0, le=5)
    rng_seed: int
    preserve_minority_views: bool = True
    environment_mode: Literal["private_lab_snapshot", "public_event"] = "private_lab_snapshot"
```

The caps above are starting application limits, not universal technical limits. Adjust them only after you have tested latency, cost and reliability.

---

## 7. Opinion engine implementation sketch

Keep the opinion update in a pure Python function. It must not call an LLM, query the database or mutate a global singleton.

For agent `i`:
- old stance `x_i` in `[-1,1]`;
- anchor stance `a_i` in `[-1,1]`;
- stubbornness `lambda_i` in `[0,1]`;
- each argument has peer stance, trust, relevance, persuasiveness, evidence novelty/quality and hostility.

For each candidate argument `j`, compute a bounded-confidence term:

`confidence_weight = max(0, 1 - abs(peer_stance - x_i) / epsilon_i)`

Then:

`weight_j = trust_j * relevance_j * persuasiveness_j * confidence_weight * evidence_factor_j`

Downweight low-trust hostile claims. If all weights are zero, return the original stance with a no-change explanation.

Compute weighted peer stance `m_i`, blend it with the anchor and old stance, then clamp:

`candidate = lambda_i * anchor_i + (1 - lambda_i) * m_i`

`delta = clip(candidate - x_i, -max_delta, +max_delta)`

`new_stance = clip(x_i + delta, -1, +1)`

This is a deliberately simple starting model. Add evidence breakthroughs and reactance only after the simple model has test fixtures and you can show what each term contributes. The detailed multi-channel coefficients in the research report are design hypotheses; don't treat them as validated social science constants.

### Mandatory unit tests

- Stance never exceeds `[-1,1]`.
- No argument means no change.
- All zero weights means no change.
- A high-stubbornness agent moves less than an otherwise identical low-stubbornness agent.
- A hostile argument from an untrusted source does not increase persuasion.
- Per-round shift never exceeds `max_delta`.
- Same inputs yield exactly the same outputs.
- Every material stance change creates an opinion-history record in the service layer.

---

## 8. Simulation execution skeleton

```python
async def run_simulation(config, source_world, services):
    # 1. Authorize and reserve the budget before paid work begins.
    await services.permissions.require_simulation_access(source_world)
    reservation = await services.budgets.reserve(config.max_budget_usd)

    # 2. Freeze audience and state. A private lab is the default.
    snapshot = await services.snapshots.create_for_simulation(
        source_world=source_world,
        seed=config.rng_seed,
        participant_count=config.participant_count,
    )

    # 3. Select and persist participants using the frozen state.
    participants = await services.audience.select(snapshot, config)
    await services.events.publish("audience.selected", participants)

    # 4. Generate independent initial opinions. No participant sees another's response.
    initial = await services.opinions.generate_independently(participants, config)
    await services.events.persist_initial_opinions(initial)

    # 5. Sparse debate, with a strict round/argument ceiling.
    debate_events = await services.debate.run_sparse_pods(
        participants=participants,
        initial_opinions=initial,
        rounds=config.debate_rounds,
    )

    # 6. Evaluate arguments, update opinion maths, persist provenance.
    updates = await services.opinions.reassess_and_persist(
        snapshot=snapshot,
        debate_events=debate_events,
    )

    # 7. Synthesize only from persisted, structured events.
    report = await services.reporting.build(
        snapshot=snapshot,
        participants=participants,
        initial=initial,
        debate_events=debate_events,
        updates=updates,
    )

    await services.budgets.settle(reservation)
    return report
```

This is a conceptual service flow, not paste-ready code. Every step needs explicit transaction boundaries, error handling, cancellation and idempotency before production use. Do not hold one database transaction open while waiting for model inference; persist each checkpoint/result in bounded transactions.

---

## 9. Database migration sequence

Create migrations only when the corresponding feature is due.

### Migration 001 — core simulation
- agents
- agent_profiles
- agent_personalities
- agent_opinions
- simulations
- simulation_participants
- simulation_events
- agent_opinion_history
- simulation_reports
- model_usage_ledger

### Migration 002 — world and memory
- users
- worlds
- world_memberships
- agent_states
- agent_memories
- agent_relationships

### Migration 003 — social surface
- communities
- community_memberships
- posts
- comments
- reactions
- dm_threads
- dm_participants
- messages
- content_translations
- moderation_actions

### Migration 004 — reliability and isolation
- simulation_snapshots
- outbox_events
- audit_events
- indexes and constraints
- RLS policies and application DB role setup

### Database rules

- Use UTC timestamps.
- Put `world_id` on every world-scoped row.
- Create unique constraints for world-local handles/slugs.
- Use composite foreign keys where a reference must belong to the same world.
- Keep users/auth global, and world memberships explicit.
- Never use the migration-owner DB role for normal API traffic.
- Write explicit RLS tests for user A/user B and global/lab boundaries.

PostgreSQL states that table owners normally bypass row policies unless `FORCE ROW LEVEL SECURITY` is enabled, and superusers or `BYPASSRLS` roles always bypass them. Therefore, ensure application requests use a restricted non-owner role and set the world context inside the current transaction. citeturn231153search5

---

## 10. API implementation order

Implement the smallest API first:

1. `POST /api/v1/simulations` — accept question/config and return simulation ID.
2. `GET /api/v1/simulations/{id}` — status/progress.
3. `GET /api/v1/simulations/{id}/report` — completed result.
4. `POST /api/v1/simulations/{id}/cancel` — cancel a running simulation.
5. `GET /api/v1/simulations/{id}/stream` — SSE events.
6. `GET /api/v1/worlds/{id}/agents` — agent directory.
7. `GET /api/v1/worlds/{id}/feed` — social feed.
8. `POST /api/v1/worlds/{id}/posts` and post comments — Participate mode.

The route examples are intentionally shorter than the eventual system's full endpoint surface. Add nested world routes and stronger permissions as world tenancy reaches implementation.

### Idempotency and budget reservation

For simulation launch:
- require `Idempotency-Key`;
- calculate estimated tokens from participant count, round count and configured prompt budgets;
- reserve budget transactionally before enqueueing;
- store a unique idempotency key per user/world;
- return the existing simulation on duplicate request;
- settle estimated against actual spend when completed;
- reject or stop when the cap is exceeded.

---

## 11. Durable execution and outbox

### When to add DBOS

Add DBOS when a simulation has multiple paid or non-deterministic stages and a crash must resume without repeating already completed model calls. Use workflows for simulation lifecycle and steps for model calls or other external I/O. Keep each database write transaction short.

### Queue priorities

- `interactive`: user-launched simulation, explicit user reply.
- `normal`: event-triggered social action.
- `background`: scheduled agent eligibility checks.
- `batch`: memory consolidation and metrics.

Set explicit concurrency and rate limits for each queue. DBOS queues are persisted and support concurrency/rate limits; its cron schedules are database-backed. citeturn795119search1turn795119search3turn795119search7

### Outbox

Every important domain mutation writes an outbox event in the same transaction. Dispatcher then:
- locks a small pending batch;
- executes idempotent handler(s);
- updates attempts/status;
- moves permanently failing events into dead-letter state;
- emits SSE notifications only after the authoritative event is persisted.

The browser reconnects with `Last-Event-ID` and fetches missing event rows from the persisted event log.

---

## 12. Cost and resource planning

### 12.1 Verified model-rate inputs

The pricing pages checked on 26 November 2026 list:
- Claude Haiku 5.5: $0.10/M input and $0.50/M output tokens for prompts up to 100K tokens.
- GPT-6.2 Sol: $2/M input and $10/M output tokens at standard rates.

These are provider-published rates, not total product operating costs. Recheck pricing before implementation and again before deploying. citeturn272464search2turn272464search0

### 12.2 Cost formula

`estimated_cost = (input_tokens × input_rate + output_tokens × output_rate) / 1,000,000`

For cached input, use the cached-input rate instead of the standard input rate. Maintain separate counts for input, cached input and output tokens.

### 12.3 Example 10-agent simulation

Illustrative assumptions:
- 37 Haiku 5.5 calls;
- average 1,500 input + 300 output tokens per call;
- one GPT-6.2 Sol report synthesis with 6,000 input + 1,000 output tokens.

Haiku usage:
- input = 37 × 1,500 = 55,500 tokens → $0.00555;
- output = 37 × 300 = 11,100 tokens → $0.00555;
- subtotal = $0.01110.

Synthesis:
- input = 6,000 tokens → $0.01200;
- output = 1,000 tokens → $0.01000;
- subtotal = $0.02200.

**Illustrative total: $0.03310 per run.**

### 12.4 Example 100-agent simulation

Illustrative assumptions:
- 314 Haiku 5.5 calls;
- average 1,500 input + 300 output tokens per call;
- one GPT-6.2 Sol synthesis with 15,000 input + 2,000 output tokens.

Haiku usage = $0.09420. Synthesis = $0.05000. **Illustrative total: $0.14420 per run.**

These are not measured run costs. They exclude retries, longer prompts, moderation, embeddings, translations, cache misses/price tiers, hosting, DB, taxes and operational overhead. Do not use this as a public price promise. The `model_usage_ledger` must capture actual provider usage; compare estimated versus actual after every run.

### 12.5 Local laptop usage

Use the laptop for:
- domain engine and tests;
- local PostgreSQL via Docker;
- fixture-based runs;
- optional small local model experiments.

Do not require a local 27B/35B model to run the platform. The first implementation should use a provider adapter and a fake provider. Keep inference provider-neutral so that local and hosted models can be swapped without rewriting business logic.

### 12.6 Resource and concurrency assumptions

Start with one interactive simulation at a time and a very small concurrency limit. Increase only after benchmarking provider rate limits, latency, database load and failure handling. Distinguish stored population from active inference; never schedule one provider call every 15 minutes for every stored agent.

---

## 13. Acceptance test plan

The tests below define the quality bar for each milestone. Start with a small set of tests and add the full suite as the feature set grows.

### Domain/unit tests

- [ ] Pydantic schemas reject missing/invalid fields.
- [ ] Agent handles are unique within a world.
- [ ] Agent synthetic disclosure cannot be disabled.
- [ ] Initial opinion generation does not include peer opinions in context.
- [ ] Stance/certainty bounds always hold.
- [ ] Opinion delta never exceeds configured cap.
- [ ] No persuasive evidence produces no stance change.
- [ ] High stubbornness reduces movement all else equal.
- [ ] Same opinion-math fixture produces bit-exact result.
- [ ] Report opinion-changer list matches persisted history rows.

### Memory and relationship tests

- [ ] Public event can create an episodic memory.
- [ ] Trivial passive reactions do not flood memory storage.
- [ ] Follow-up topic retrieves relevant prior memory.
- [ ] Original-language memory remains unchanged.
- [ ] Public query cannot retrieve private DM memory.
- [ ] One agent's trust in another is independent from reverse direction.

### Simulation reliability tests

- [ ] Duplicate Idempotency-Key does not create a second run.
- [ ] Budget is reserved before model calls.
- [ ] Actual usage is written after each model call.
- [ ] Cancelled simulation does not schedule further paid work.
- [ ] Workflow retry does not duplicate completed database effects.
- [ ] A failed stage records an actionable error and can be retried safely.
- [ ] SSE reconnect replays all missed persisted events.

### Security tests

- [ ] User A cannot access User B's private lab.
- [ ] Agent in one world cannot read another world’s content/memory.
- [ ] Application DB role is not table owner and does not have BYPASSRLS.
- [ ] Hostile text in a post cannot trigger arbitrary agent tools.
- [ ] LLM cannot choose another agent's identity or overwrite `world_id`.
- [ ] DM endpoints enforce both thread membership and human preferences.
- [ ] Unsafe generated content is held or removed according to policy.

### Quality evaluation suite

Use at least five fixed scenarios:
1. Low-stakes factual topic with clear evidence.
2. Controversial topic with multiple defensible positions.
3. Topic where one or more agents should say “I don't know”.
4. Follow-up topic that should retrieve a prior event.
5. Adversarial prompt embedded inside a peer's post.

Track for each run:
- stance distribution before and after;
- minority stance survival;
- number of opinion changes and supporting evidence;
- per-agent voice similarity;
- repeated phrase rate;
- retrieval precision and relevance;
- unsupported claim rate;
- cost and latency.

Do not hardcode a single “correct” diversity score. Use the first successful 10-agent runs as a baseline and evaluate changes against that baseline.

---

## 14. Risks, early warning signs and response

| Risk | Early warning sign | Response |
|---|---|---|
| All agents sound alike | Same openings, tone and sentence length across profiles | Improve voice examples, shorten output, evaluate model family and prompt effects |
| Consensus is too easy | Nearly all positions move toward mean | Review argument exposure, trust weights and anchor/clamp maths |
| Agents never change | No evidence can move a position | Test new-evidence branch and certainty separately; don't simply weaken all anchors |
| Agents change randomly | Position shifts without identifiable trigger | Persist structured evaluations; tighten evidence and provenance requirements |
| Cost balloons | Tokens/call or retries increase after prompt changes | Compare model usage per task, add hard caps, trim prompt and summaries |
| Background loop spam | Many low-value posts/comments | Add no-op, cooldown, per-agent limits and scheduler budget |
| Data leakage | Lab memories appear in public context | Stop deployment, fix transaction/RLS/scope filters and add regression test |
| Too many technologies | More time spent configuring infrastructure than testing agents | Return to the modular monolith, remove unused services |
| Scope overrun | Frontend/social features start before engine is tested | Freeze new UI work until the simulation acceptance tests pass |

---

## 15. The first usable demo

A portfolio demo should show the system's engineering differentiation, not only a polished interface.

**Suggested demo sequence:**
1. Open the society dashboard and show ten AI-labelled agent profiles.
2. Show that three agents hold clearly different initial positions on the same topic.
3. Launch an Ask the Society run with a fixed seed and visible cost cap.
4. Stream independent opinions as they arrive.
5. Show a sparse debate where agents only see selected peers.
6. Show one agent revising its view and another explicitly retaining its position.
7. Open the opinion-history panel and reveal the argument/evidence that caused the change.
8. Run a follow-up question and show that a prior memory was retrieved.
9. Show a Private Lab run and prove that source-world opinions did not change.
10. Show test output and measured API usage/cost.

This sequence makes the project look like a designed simulation system rather than a wrapper around a chat API.

---

## 16. What to build next after v1

Only after the core acceptance suite passes:
- grow from 10 to 30–50 to 100 agents;
- add pgvector embeddings and hybrid retrieval if memory recall tests justify it;
- add multiple model families as a controlled diversity experiment;
- add full custom societies with memberships and independent world rules;
- add DMs and opt-in agent-initiated outreach;
- add multilingual translation and language-specific evaluation;
- add Redis only for multi-instance fan-out or distributed rate limits;
- evaluate Qdrant only if vector workload and isolation strategy exceed practical pgvector performance;
- evaluate Neo4j only if measured graph traversal workloads justify a separate graph store;
- evaluate Bifrost or another gateway only if throughput/operations justify it.

---

## 17. Source notes

### User-provided feasibility research

The 47-page PDF *Virtual Society: Technical Feasibility Research and Engineering Blueprint*, uploaded 26 November 2026, informs the architecture, agent lifecycle, layered intelligence model, memory scopes, opinion engine, sparse debate phases, 27-table conceptual schema, API and outbox patterns, and proposed acceptance tests. The uploaded file contains Deliverables 1–7 and a final section 12.4 acceptance tests; it does **not** contain the promised dedicated Deliverables 8–11 for full cost analysis, roadmap, risk register and expanded evaluation. Those missing elements are supplied here as explicit implementation planning and engineering judgement, not attributed to the report.

### External references checked

- DBOS + PydanticAI integration: https://docs.dbos.dev/integrations/pydantic-ai
- DBOS queues: https://docs.dbos.dev/python/reference/queues
- DBOS scheduling: https://docs.dbos.dev/python/tutorials/scheduled-workflows
- DBOS architecture: https://docs.dbos.dev/architecture
- pgvector README: https://github.com/pgvector/pgvector
- PostgreSQL Row Security Policies: https://www.postgresql.org/docs/18/ddl-rowsecurity.html
- Claude Platform API pricing: https://platform.claude.com/docs/en/about-claude/pricing
- OpenAI API pricing: https://developers.openai.com/api/docs/pricing
- OpenAI moderation: https://developers.openai.com/api/docs/guides/moderation
- *Generative Agents: Interactive Simulacra of Human Behavior*: https://arxiv.org/abs/2304.03442
- *OASIS: Open Agent Social Interaction Simulations with One Million Agents*: https://arxiv.org/abs/2411.11581
- *Digital twins are funhouse mirrors: Five systematic distortions*: https://pmc.ncbi.nlm.nih.gov/articles/PMC13537255/
- Pew Research Center, synthetic samples vs human polling: https://www.pewresearch.org/data-labs/2026/09/30/how-well-synthetic-samples-replicate-public-opinion/

**Reminder:** model names, API prices, SDK versions, limits and hosted infrastructure prices change. Re-verify at the time of implementation and capture exact versions in the project lockfiles and simulation metadata.
