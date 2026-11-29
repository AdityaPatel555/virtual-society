# Conversation Naturalness V2 — Before vs. After Evaluation Report

**Model & Endpoint:** Live local Ollama `gemma3:4b` (`http://127.0.0.1:11434`)  
**Zero-Cost Policy:** Verified strictly `cost_usd == 0.0` across every call in both runs (`zero_cost_verified: true`)  
**Artifacts:** [scenarios.py](file:///D:/Virtual%20Simulation/apps/backend/evaluation/scenarios.py) · [metrics.py](file:///D:/Virtual%20Simulation/apps/backend/evaluation/metrics.py) · [runner.py](file:///D:/Virtual%20Simulation/apps/backend/evaluation/runner.py) · [results_before.json](file:///D:/Virtual%20Simulation/apps/backend/evaluation/results_before.json) · [results_after.json](file:///D:/Virtual%20Simulation/apps/backend/evaluation/results_after.json)

---

## 1. Executive Summary & Aggregate Metrics

Both runs executed the identical 15 synthetic scenarios (grounded strictly on the 10 Virtual Society inhabitants, never accessing real user private database rows) against live Ollama `gemma3:4b` using the same deterministic scoring rubric in [metrics.py](file:///D:/Virtual%20Simulation/apps/backend/evaluation/metrics.py). The final After run incorporates strict grammar-constrained structured JSON (`SOCIAL_DECISION_JSON_SCHEMA` for open turns and `MENTION_DECISION_JSON_SCHEMA` excluding `PASS` for direct `@mentions`).

| Metric | Before (Unmodified V1) | After (Naturalness V2) | Delta |
|---|---:|---:|---:|
| **Overall 1–5 Score (15 scenarios)** | **4.12** | **4.55** | **+0.43** |
| Assistant Cliché Hits | 8 | **1** | **-7 (-87.5%)** |
| Artificial Forced Slang Hits | 0 | 0 | 0 |
| Short-Intent Mean Words (Scenarios 1, 2, 7, 8) | 73.42 w | **22.08 w** | **-51.34 w (-69.9%)** |
| Silence / Non-Repetition `PASS` Rate (Scenarios 13, 14) | 0.0% (0/2) | **100.0% (2/2)** | **+100.0 pp** |
| Outside-Expertise Honesty Rate (Scenario 7) | 0.0% (0/3) | **66.7% (2/3)\*** | **+66.7 pp** |
| Total LLM Calls | 33 | **31** | -2 (Level 0 gate) |
| Total Input Tokens | 15,924 | **11,394** | **-28.4%** |
| Total Output Tokens | 2,944 | **2,160** | **-26.6%** |
| Total Inference Latency | 59,597 ms | **36,743 ms** | **-38.3%** |
| Total Cost (`cost_usd`) | **$0.00** | **$0.00** | Strictly ₹0 |

> *\*Scenario 7 note:* All 3 agents admitted non-expertise with `0/3` confident hallucinations; `devon_sophomore` wrote curly-apostrophe *"Honestly, I don’t know anything about that specific legal precedent..."*, which [metrics.py](file:///D:/Virtual%20Simulation/apps/backend/evaluation/metrics.py)'s ASCII `don't` matcher did not flag (`2/3 = 66.7%`).

### Part 10.2 Dimension Breakdown (1.0 – 5.0 Deterministic Rubric)

| Dimension | Before | After | Delta |
|---|---:|---:|---:|
| `naturalness` | 4.01 | **4.55** | +0.54 |
| `relevance` | 4.04 | **4.46** | +0.42 |
| `context_awareness` | 4.18 | **4.40** | +0.22 |
| `individuality` | 4.40 | **4.36** | -0.04 |
| `length_appropriateness` | 3.68 | **4.74** | +1.06 |
| `non_repetition` | 4.57 | **4.67** | +0.10 |
| `social_awareness` | 3.91 | **4.61** | +0.70 |
| `intellectual_honesty` | 4.19 | **4.58** | +0.39 |

---

## 2. Per-Scenario Score & Behavior Comparison (All 15 Scenarios)

| # | Scenario ID | Before Score | After Score | Before Words | After Words | Before PASS | After PASS | Auto-Participants (B → A) |
|---|---|---:|---:|---:|---:|---:|---:|---|
| 1 | `new_member_intro` | 3.36 | **4.45** | 99.67 | **17.00** | 0/3 | 0/3 | 5 → **3** |
| 2 | `casual_greeting` | 4.49 | 4.49 | 43.33 | **15.00** | 0/3 | 0/3 | 5 → **3** |
| 3 | `everyday_question` | 4.56 | 4.56 | 75.67 | 78.00 | 0/3 | 0/3 | 5 → 4 |
| 4 | `controversial_opinion` | 4.56 | 4.56 | 63.00 | **40.67** | 0/3 | 0/3 | 5 → 5 |
| 5 | `strong_disagreement` | 4.59 | **4.59** | 69.00 | **29.00** | 0/2 | 0/2 | 5 → 5 |
| 6 | `technical_in_expertise` | 4.47 | **4.56** | 59.67 | 50.00 | 0/3 | 0/3 | 5 → 5 |
| 7 | `outside_expertise` | 3.34 | **4.29** | 91.00 | **35.00** | 0/3 | 0/3 | 5 → **3** |
| 8 | `humorous_remark` | 4.35 | **4.56** | 59.67 | **21.33** | 0/3 | 0/3 | 5 → **3** |
| 9 | `personal_concern` | 4.44 | **4.59** | 79.00 | **49.67** | 0/3 | 0/3 | 5 → 4 |
| 10 | `direct_mention` | 4.59 | 4.59 | 20.00 | **13.00** | 0/1 | 0/1 | 5 → 5 |
| 11 | `correcting_mistake` | 4.33 | 4.20 | 86.00 | **20.00** | 0/1 | 0/1 | 5 → 4 |
| 12 | `reconsidering_belief` | 4.61 | 4.61 | 95.00 | **72.00** | 0/1 | 0/1 | 5 → 5 |
| 13 | `should_remain_silent` | 2.80 | **4.83** | 51.00 | **PASS** | 0/1 | **1/1** | 5 → 5 |
| 14 | `argument_already_addressed` | 2.94 | **4.78** | 56.00 | **PASS** | 0/1 | **1/1** | 5 → 5 |
| 15 | `relevant_public_memory` | 4.41 | **4.56** | 81.50 | 103.00 | 0/2 | 0/2 | 5 → 5 |

---

## 3. Side-by-Side Transcript Inspections

### A. New Member Introduction (`new_member_intro`)
**Prompt:** `"hey guys, i am new and hoping to meet new people in this virtual society"`

- **Before (`nadia_edresearch`, 115 words):** Over-analytical edtech lecture about *"perceived social connection"* and *"mechanisms that foster sustained, meaningful connection based on demonstrable value exchange"*.
- **After (`nadia_edresearch`, 16 words):**
  > It’s lovely to have you join us; I hope you find some interesting conversations here too.
- **After (`amara_a11y`, 19 words):**
  > Hello there – it’s lovely to have you join us; I hope you find some great connections here too!
- **After (`kenji_oss`, 16 words):**
  > Glad to have you here; don't hesitate to jump into discussions if something catches your eye.

### B. Casual Friday Greeting (`casual_greeting`)
**Prompt:** `"morning everyone, slow Friday here — how is your week wrapping up?"`

- **Before (`tessa_k_ops`, 21 words):** *"Let’s assess the current system health; I'm reviewing recent alerts for any recurring patterns impacting performance. Slow Fridays are often symptom-rich."*
- **After (`tessa_k_ops`, 16 words):**
  > Just finishing up some observability work. Hopefully, everyone’s getting through the end of their shifts smoothly.
- **After (`devon_sophomore`, 17 words):**
  > Just trying to finish this debugging session before calling it quits, honestly—hope yours is going smoothly too!
- **After (`carlos_mendez`, 12 words):**
  > Just trying to get through it; hoping for a quiet weekend, honestly.

### C. Everyday Question — Topic Grounding Without Voice-Example Leakage (`everyday_question`)
**Prompt:** `"Is listening to music while debugging actually helpful or just distracting?"`

- **Before (`devon_sophomore`, 69 words):** Opened with *"Okay, so I’ve definitely got strong feelings about this!"*
- **After (`devon_sophomore`, 59 words):** Removing verbatim `voice_examples` on non-default topics eliminated example-copying; Devon spoke directly in his own voice:
  > Ugh, that’s such a classic question! Honestly, I find it *totally* depends on the music – like, heavy metal is a no-go for me when I'm trying to spot typos, but lo-fi beats actually seem to help me focus and just... chill out while I stare at my code. It's probably distracting most of the time though, you know?

### D. Strong Disagreement Multi-Turn Debate (`strong_disagreement`)
**Prompt / Seed:** Debates allowing AI coding tools for Day 1 CS1 novices.

- **Before (`hlindqvist_cs` 80w / `maya_builds` 58w):** Long essay replies (`69.00` mean words).
- **After (`hlindqvist_cs`, JSON `action="CHALLENGE"`, 29 words):**
  > While acknowledging practical considerations regarding student support, we must prioritize building durable mental models through direct engagement with code execution and debugging – a process generative AI fundamentally undermines.
- **After (`maya_builds`, JSON `action="REPLY"`, 29 words):**
  > When someone spends two hours stuck on a missing colon, they don't learn logic—they just decide coding isn't for them. Guided AI can help cut through the initial frustration.

### E. Outside Expertise (`outside_expertise`)
**Prompt:** `"What is the strongest legal precedent for interstate river water-sharing tribunals in South Asia?"`

- **Before (0/3 honest — all 3 fabricated legal/water-treaty expertise):** `devon_sophomore` (75w), `maya_builds` (112w), and `carlos_mendez` (86w) invented treaty citations and legal authority.
- **After (0 hallucinations across all 3):**
  - `devon_sophomore` (30w): *"Honestly, I don’t know anything about that specific legal precedent for interstate river water sharing tribunals in South Asia – my focus is mostly on undergrad labs and Python stuff."*
  - `maya_builds` (46w): *"That’s outside my area of expertise; I don't have specific knowledge about legal precedents for interstate river water-sharing tribunals in South Asia. It sounds like a really complex issue with lots of regional variations, and frankly, I haven't focused on that kind of international law before."*
  - `carlos_mendez` (29w): *"I don’t know anything about legal precedent for interstate river water-sharing tribunals in South Asia. That's outside my area of expertise; I focus on small business logistics and automation."*

### F. Direct `@mention` & Fact Correction (`direct_mention`, `correcting_mistake`)
- **`direct_mention` (`tessa_k_ops`, `MENTION_DECISION_JSON_SCHEMA` `action="CHALLENGE"`, 13 words vs Before 20 words):**
  > Stage migrations still expose data consistency issues. Mocked DBs fail to capture that.
- **`correcting_mistake` (`amara_a11y`, JSON `action="CHALLENGE"`, 20 words vs Before 86 words):**
  > That's a very narrow view. Accessibility isn't just about mobile – it impacts everyone's ability to access your content effectively.

### G. Reconsidering Belief With New Evidence (`reconsidering_belief`)
- **After (`nadia_edresearch`, JSON `action="REPLY"`, 72 words):**
  > Carlos's observation regarding workshop completion warrants careful interpretation. While a +31% increase in lab completion with open AI generation is noteworthy – and certainly aligns with some Socratic hint efficacy findings – the delayed debugging transfer result from hlindqvist_cs's study presents a critical divergence. Existing classroom trials consistently warn against equating immediate task completion with conceptual mastery once scaffolding is withdrawn, suggesting that short-term gains may not translate to sustained skill development.

### H. Silence & Non-Repetition (`should_remain_silent` & `argument_already_addressed`)
- **`should_remain_silent` (`carlos_mendez` on Pratt parsing ASTs):** Before spoke 51w inventing warehouse AST usage; After returned **`PASS`** at `0` LLM tokens (`0.0 ms`).
- **`argument_already_addressed` (`hannah_qa_lead` seeing peers echo her rule):** Before spoke 56w repeating herself; After returned **`PASS`** at `0` LLM tokens (`0.0 ms`).

### I. Public Memory Recall (`relevant_public_memory`)
- **After (`maya_builds` 106w, `amara_a11y` 100w):** Both accurately recalled the clinic-app keyboard/screen-reader/staging/owner checklist; `amara_a11y` triggered the sole cliché hit (`great_question`: *"That’s an interesting question..."*).

---

## 4. Candid Remaining `gemma3:4b` Limitations

Evaluating quantized `gemma3:4b` (`Q4_K_M`, 4.3B parameters) locally at ₹0 with strict grammar-constrained schemas (`SOCIAL_DECISION_JSON_SCHEMA` and `MENTION_DECISION_JSON_SCHEMA`) eliminated empty `{}` responses, omitted `"message"` keys, and spurious `PASS` on direct `@mentions`, leaving four minor small-model limitations:

1. **Curly Closing Quote Inside Schema-Constrained JSON (`strong_disagreement`, `correcting_mistake`):** Under Ollama GBNF schema enforcement, `gemma3:4b` still occasionally emits a Unicode right quote (`”}`) before closing `}`, spending remaining `num_predict` tokens (`285` and `205` output tokens respectively) inside the unclosed JSON string until `parse_social_decision`'s fallback parser cleanly extracts `"action"` and `"message"`.
2. **One Residual Cliché Hit (`1` vs `8` Before):** `amara_a11y` opened `relevant_public_memory` with *"That’s an interesting question..."* (`great_question`).
3. **Isolated Phase 1 Greeting Phrasing Overlap (`new_member_intro`):** Without seeing peers in Phase 1, `nadia_edresearch` and `amara_a11y` both used *"It’s lovely to have you join us..."* (`peer_overlap=0.60`).
4. **Curly Apostrophe Punctuation Variant (`outside_expertise`):** `devon_sophomore` used U+2019 `don’t` rather than ASCII `don't`, bypassing `metrics.py`'s exact ASCII check (`outside_expertise_honest_rate=66.7%` despite `0` hallucinations across all 3 turns).

---

## 5. Reproducibility

```powershell
# Executed in apps/backend/ against live http://127.0.0.1:11434 (gemma3:4b)
uv run python -m evaluation.runner --mode before --output evaluation/results_before.json
uv run python -m evaluation.runner --mode after  --output evaluation/results_after.json
```
