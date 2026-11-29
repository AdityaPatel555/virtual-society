# Conversation Intelligence V3 — 15-Scenario Live Evaluation Report

- **Model:** `gemma3:4b` (`http://127.0.0.1:11434`)
- **Zero-Cost Policy:** `cost_usd == 0.0` (`zero_cost_verified=True`)
- **Scenarios Passed:** `15/15`
- **Total LLM Calls:** `115` (PASS decisions: `12`)
- **Tokens & Latency:** `69089` in / `10344` out, `183217.36 ms`

| # | Scenario | Visibility | Scope | Calls | PASS | Passed |
|---|---|---|---|---:|---:|---|
| 1 | `v3_01_exclusive_direct_mention` | `public` | `direct_mention` | 1 | 0 | PASS |
| 2 | `v3_02_direct_question_followup` | `public` | `general_discussion` | 8 | 0 | PASS |
| 3 | `v3_03_multi_mention_isolation` | `public` | `direct_mention` | 2 | 0 | PASS |
| 4 | `v3_04_general_public_broadcast` | `public` | `general_discussion` | 7 | 0 | PASS |
| 5 | `v3_05_casual_preference_cat_dog` | `public` | `general_discussion` | 4 | 0 | PASS |
| 6 | `v3_06_casual_preference_weekend_drink` | `public` | `general_discussion` | 4 | 0 | PASS |
| 7 | `v3_07_two_isolated_branches` | `public` | `general_discussion` | 20 | 7 | PASS |
| 8 | `v3_08_branch_continuation_no_mention` | `public` | `general_discussion` | 9 | 0 | PASS |
| 9 | `v3_09_branch_continuation_readdress` | `public` | `general_discussion` | 15 | 2 | PASS |
| 10 | `v3_10_inhabitant_challenge_branch` | `public` | `general_discussion` | 12 | 1 | PASS |
| 11 | `v3_11_passing_mention_broadcast` | `public` | `general_discussion` | 13 | 1 | PASS |
| 12 | `v3_12_bare_name_and_email_non_mention` | `public` | `general_discussion` | 8 | 1 | PASS |
| 13 | `v3_13_outside_expertise_direct_mention` | `public` | `direct_mention` | 1 | 0 | PASS |
| 14 | `v3_14_private_multi_branch_isolation` | `private` | `general_discussion` | 10 | 0 | PASS |
| 15 | `v3_15_public_memory_callback_branch` | `public` | `direct_mention` | 1 | 0 | PASS |
