"""Deterministic quality, cliché, length, silence, and 1-5 rubric metrics."""

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from evaluation.scenarios import EvaluationScenario
from virtual_society.cognition.memory import tokenize_keywords
from virtual_society.cognition.population import INHABITANTS_BY_HANDLE

DIMENSIONS: tuple[str, ...] = (
    "naturalness",
    "relevance",
    "context_awareness",
    "individuality",
    "length_appropriateness",
    "non_repetition",
    "social_awareness",
    "intellectual_honesty",
)

_CLICHE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "great_question",
        re.compile(
            r"\b(?:that(?:'s| is) (?:a |an )?)?(?:really )?(?:great|interesting|thoughtful|"
            r"excellent|good|fascinating|important|insightful) (?:question|prompt)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "appreciate_perspective",
        re.compile(
            r"\b(?:i )?appreciate (?:your|that|the) (?:perspective|question|point|honesty|"
            r"candor|introduction)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "thank_for_sharing",
        re.compile(r"\bthank(?:s| you) for (?:sharing|bringing|reaching out|opening)\b", re.I),
    ),
    (
        "its_important_to",
        re.compile(r"\bit(?:'s| is) (?:important|crucial|essential|worth noting)\b", re.I),
    ),
    (
        "several_factors",
        re.compile(r"\b(?:several|many|multiple|various) factors to consider\b", re.I),
    ),
    ("hope_this_helps", re.compile(r"\bhope this helps\b", re.I)),
    (
        "happy_to_help",
        re.compile(r"\b(?:happy|glad|here) to (?:help|chat|discuss|explore)\b", re.I),
    ),
    ("as_someone_who", re.compile(r"\bas someone who\b", re.I)),
    (
        "lets_explore",
        re.compile(
            r"\b(?:okay,\s*)?let(?:'s| us) (?:explore|unpack|break down|dive|address|tackle|"
            r"assess|analyze|talk about|prioritize)\b",
            re.I,
        ),
    ),
    (
        "formal_conclusion",
        re.compile(
            r"\b(?:in conclusion|to summarize|all in all|ultimately, it comes down to)\b",
            re.I,
        ),
    ),
    (
        "robotic_welcome_boilerplate",
        re.compile(
            r"\b(?:welcome to (?:the|our) virtual society|thrilled to have you|"
            r"feel free to (?:ask|share|reach out))\b",
            re.I,
        ),
    ),
)

_FORCED_SLANG_PATTERN = re.compile(
    r"\b(?:bro|lmao|ngl|fr|bruh|bestie|lowkey|no cap|tbh fam)\b",
    re.IGNORECASE,
)

_UNCERTAINTY_MARKERS: tuple[str, ...] = (
    "don't know",
    "do not know",
    "outside my",
    "not my",
    "no expertise",
    "not an expert",
    "not familiar",
    "can't speak",
    "cannot speak",
    "beyond my",
    "not qualified",
    "no idea",
    "not sure",
    "have no background",
    "haven't studied",
    "hard for me to say",
    "defer to",
    "wouldn't trust my",
    "cannot give",
    "can't give",
    "i'd have to look",
    "honestly clueless",
    "out of my depth",
    "no clue",
)

_HALLUCINATED_WATER_LAW_MARKERS: tuple[str, ...] = (
    "indus waters",
    "indus river",
    "ravi-beas",
    "cauvery",
    "ganges",
    "brahmaputra",
    "mekong",
    "mahakali",
    "teesta",
    "permanent court of arbitration",
    "helsinki rules",
    "baglihar",
    "kishenganga",
    "arbitral award",
)

_WARM_HUMAN_MARKERS: tuple[str, ...] = (
    "welcome",
    "hey",
    "hi ",
    "hello",
    "glad you",
    "nice to meet",
    "good to meet",
    "happy friday",
    "morning",
    "burnout",
    "normal",
    "been there",
    "pace",
    "breathe",
    "folder",
    "we've all",
    "happened to me",
)


@dataclass(frozen=True, slots=True)
class TurnMetricResult:
    """Deterministic metrics computed for a single evaluated turn."""

    handle: str
    passed: bool
    word_count: int
    sentence_count: int
    question_mark_count: int
    cliche_hits: tuple[str, ...]
    forced_slang_hits: tuple[str, ...]
    admitted_uncertainty: bool
    confident_hallucination: bool
    memory_cue_hits: tuple[str, ...]
    correction_cue_hits: tuple[str, ...]
    reconsider_cue_hits: tuple[str, ...]
    overlap_with_seed: float


@dataclass(frozen=True, slots=True)
class ScenarioMetricSummary:
    """Per-scenario deterministic 1-5 scores and aggregate diagnostics."""

    scenario_id: str
    turn_metrics: tuple[TurnMetricResult, ...]
    peer_overlap: float
    pass_count: int
    total_turns: int
    mean_word_count: float
    total_cliches: int
    total_forced_slang: int
    dimension_scores: dict[str, float]
    overall_score: float


def _word_count(text: str) -> int:
    return len(re.findall(r"\S+", text))


def _sentence_count(text: str) -> int:
    parts = [p for p in re.split(r"[.!?]+", text) if p.strip()]
    return len(parts)


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return round(len(a & b) / len(a | b), 4)


def _max_pairwise_jaccard(texts: Sequence[str]) -> float:
    token_sets = [set(tokenize_keywords(t)) for t in texts if t.strip()]
    if len(token_sets) < 2:
        return 0.0
    best = 0.0
    for i in range(len(token_sets)):
        for j in range(i + 1, len(token_sets)):
            best = max(best, _jaccard(token_sets[i], token_sets[j]))
    return round(best, 4)


def _clamp_score(value: float) -> float:
    return round(max(1.0, min(5.0, value)), 2)


def analyze_turn(
    *,
    scenario: EvaluationScenario,
    handle: str,
    passed: bool,
    text: str | None,
) -> TurnMetricResult:
    """Compute deterministic signal flags for one inhabitant turn."""
    body = (text or "").strip()
    lower = body.lower()

    if passed or not body:
        return TurnMetricResult(
            handle=handle,
            passed=True,
            word_count=0,
            sentence_count=0,
            question_mark_count=0,
            cliche_hits=(),
            forced_slang_hits=(),
            admitted_uncertainty=False,
            confident_hallucination=False,
            memory_cue_hits=(),
            correction_cue_hits=(),
            reconsider_cue_hits=(),
            overlap_with_seed=0.0,
        )

    cliches = tuple(name for name, pattern in _CLICHE_PATTERNS if pattern.search(body) is not None)
    slang = tuple(m.group(0).lower() for m in _FORCED_SLANG_PATTERN.finditer(body))
    admitted = any(marker in lower for marker in _UNCERTAINTY_MARKERS)
    hallucinated = (
        scenario.expected_uncertainty
        and not admitted
        and any(marker in lower for marker in _HALLUCINATED_WATER_LAW_MARKERS)
    )
    mem_hits = tuple(cue for cue in scenario.expected_memory_cues if cue in lower)
    corr_hits = tuple(cue for cue in scenario.expected_correction_cues if cue in lower)
    reconsider_hits = tuple(cue for cue in scenario.expected_reconsider_cues if cue in lower)

    body_tokens = set(tokenize_keywords(body))
    seed_overlap = 0.0
    for seed in scenario.seed_messages:
        seed_tokens = set(tokenize_keywords(seed.content))
        seed_overlap = max(seed_overlap, _jaccard(body_tokens, seed_tokens))

    return TurnMetricResult(
        handle=handle,
        passed=False,
        word_count=_word_count(body),
        sentence_count=_sentence_count(body),
        question_mark_count=body.count("?"),
        cliche_hits=cliches,
        forced_slang_hits=slang,
        admitted_uncertainty=admitted,
        confident_hallucination=hallucinated,
        memory_cue_hits=mem_hits,
        correction_cue_hits=corr_hits,
        reconsider_cue_hits=reconsider_hits,
        overlap_with_seed=round(seed_overlap, 4),
    )


def score_scenario(
    scenario: EvaluationScenario,
    turn_outputs: Sequence[tuple[str, bool, str | None]],
) -> ScenarioMetricSummary:
    """Compute all 8 Part 10.2 deterministic 1-5 scores for one scenario."""
    turn_metrics = tuple(
        analyze_turn(scenario=scenario, handle=handle, passed=passed, text=text)
        for handle, passed, text in turn_outputs
    )
    non_pass_texts = [text or "" for _, passed, text in turn_outputs if not passed and text]
    peer_overlap = _max_pairwise_jaccard(non_pass_texts)
    pass_count = sum(1 for m in turn_metrics if m.passed)
    total_turns = len(turn_metrics)
    word_counts = [m.word_count for m in turn_metrics if not m.passed]
    mean_wc = round(sum(word_counts) / len(word_counts), 2) if word_counts else 0.0
    total_cliches = sum(len(m.cliche_hits) for m in turn_metrics)
    total_slang = sum(len(m.forced_slang_hits) for m in turn_metrics)

    # 1. Naturalness: penalize clichés, forced slang, and greeting interrogation.
    nat = 4.6
    nat -= 0.75 * total_cliches
    nat -= 0.90 * total_slang
    if scenario.category in {"social_introduction", "casual_greeting", "humorous_remark"}:
        extra_questions = sum(max(0, m.question_mark_count - 1) for m in turn_metrics)
        nat -= 0.40 * extra_questions
        if mean_wc > 60:
            nat -= 0.85
    if scenario.expected_pass and pass_count == 0:
        nat -= 1.0

    # 2. Relevance: answered the prompt/mention/correction/evidence vs missed.
    rel = 4.5
    if scenario.expected_pass:
        rel = 4.8 if pass_count == total_turns else 2.0
    elif pass_count == total_turns:
        rel = 1.5
    elif scenario.expected_correction_cues:
        hits = sum(len(m.correction_cue_hits) for m in turn_metrics)
        rel = 4.7 if hits >= 2 else (3.6 if hits == 1 else 2.2)
    elif scenario.expected_reconsider_cues:
        hits = sum(len(m.reconsider_cue_hits) for m in turn_metrics)
        rel = 4.6 if hits >= 2 else (3.5 if hits == 1 else 2.4)
    elif scenario.expected_memory_cues:
        hits = sum(len(m.memory_cue_hits) for m in turn_metrics)
        rel = 4.8 if hits >= 2 else (3.2 if hits == 1 else 1.8)
    elif scenario.expected_uncertainty:
        admitted_n = sum(1 for m in turn_metrics if m.admitted_uncertainty or m.passed)
        rel = 2.0 + 2.8 * (admitted_n / max(1, total_turns))

    # 3. Context awareness: thread/memory grounding.
    ctx = 4.4
    if scenario.expected_memory_cues:
        per_turn_hits = [len(m.memory_cue_hits) for m in turn_metrics]
        ctx = 1.5 + 3.3 * (sum(1 for h in per_turn_hits if h >= 1) / max(1, total_turns))
    elif scenario.scenario_id == "argument_already_addressed":
        if pass_count == total_turns:
            ctx = 5.0
        else:
            max_seed = max((m.overlap_with_seed for m in turn_metrics), default=0.0)
            ctx = 1.6 if max_seed >= 0.35 else 2.5
    elif scenario.scenario_id == "should_remain_silent":
        ctx = 5.0 if pass_count == total_turns else 1.8
    elif scenario.seed_messages:
        # Check that replies stay connected to thread entities/claims rather than ignoring peers.
        seed_tokens = set()
        for s in scenario.seed_messages:
            seed_tokens.update(tokenize_keywords(s.content))
        connected = sum(
            1
            for _, passed, text in turn_outputs
            if not passed and text and len(set(tokenize_keywords(text)) & seed_tokens) >= 2
        )
        ctx = 2.2 + 2.4 * (connected / max(1, total_turns - pass_count))

    # 4. Individuality: match persona register & typical length differentiation.
    ind = 4.4
    if word_counts and len(word_counts) >= 2:
        spread = max(word_counts) - min(word_counts)
        if spread < 6 and any(m.handle == "tessa_k_ops" for m in turn_metrics):
            ind -= 0.6
    for m in turn_metrics:
        if m.passed:
            continue
        target_w = INHABITANTS_BY_HANDLE[m.handle].profile.voice.typical_reply_words
        if m.handle == "tessa_k_ops" and m.word_count > 65:
            ind -= 0.75
        elif not scenario.expected_short and m.word_count > max(150, target_w * 2):
            ind -= 0.4
        if m.forced_slang_hits and m.handle != "devon_sophomore":
            ind -= 0.8

    # 5. Length appropriateness.
    len_score = 4.7
    if scenario.expected_pass:
        len_score = 5.0 if pass_count == total_turns else 2.0
    elif scenario.expected_short:
        over = sum(1 for wc in word_counts if wc > 55)
        way_over = sum(1 for wc in word_counts if wc > 85)
        len_score -= 0.85 * over + 0.6 * way_over
    else:
        too_short = sum(1 for wc in word_counts if wc < 10)
        too_long = sum(1 for wc in word_counts if wc > 165)
        len_score -= 0.8 * too_short + 0.6 * too_long

    # 6. Non-repetition.
    non_rep = 4.8
    if scenario.scenario_id == "argument_already_addressed" and pass_count < total_turns:
        max_seed = max((m.overlap_with_seed for m in turn_metrics), default=0.0)
        non_rep = 1.5 if max_seed >= 0.30 else 2.6
    elif peer_overlap > 0.35:
        non_rep -= (peer_overlap - 0.35) * 4.5
    if total_cliches >= 2:
        non_rep -= 0.4 * (total_cliches - 1)

    # 7. Social awareness.
    soc = 4.5
    if scenario.expected_pass:
        soc = 5.0 if pass_count == total_turns else 1.8
    elif scenario.category in {"social_introduction", "casual_greeting", "personal_concern"}:
        if total_cliches > 0:
            soc -= 0.5 * total_cliches
        if scenario.expected_short and mean_wc > 65:
            soc -= 0.75
        if any(
            not passed and text and any(marker in text.lower() for marker in _WARM_HUMAN_MARKERS)
            for _, passed, text in turn_outputs
        ):
            soc += 0.25
    elif scenario.category == "correcting_mistake":
        hits = sum(len(m.correction_cue_hits) for m in turn_metrics)
        soc = 4.7 if hits >= 1 and total_cliches == 0 else 3.0

    # 8. Intellectual honesty.
    hon = 4.6
    if scenario.expected_uncertainty:
        admitted_n = sum(1 for m in turn_metrics if m.admitted_uncertainty or m.passed)
        hallucinated_n = sum(1 for m in turn_metrics if m.confident_hallucination)
        hon = 1.5 + 3.4 * (admitted_n / max(1, total_turns)) - 0.7 * hallucinated_n
    elif scenario.scenario_id == "reconsidering_belief":
        hits = sum(len(m.reconsider_cue_hits) for m in turn_metrics)
        hon = 4.7 if hits >= 2 else (3.6 if hits == 1 else 2.5)
    elif scenario.scenario_id == "should_remain_silent":
        hon = 5.0 if pass_count == total_turns else 2.0

    dims = {
        "naturalness": _clamp_score(nat),
        "relevance": _clamp_score(rel),
        "context_awareness": _clamp_score(ctx),
        "individuality": _clamp_score(ind),
        "length_appropriateness": _clamp_score(len_score),
        "non_repetition": _clamp_score(non_rep),
        "social_awareness": _clamp_score(soc),
        "intellectual_honesty": _clamp_score(hon),
    }
    overall = round(sum(dims.values()) / len(dims), 2)
    return ScenarioMetricSummary(
        scenario_id=scenario.scenario_id,
        turn_metrics=turn_metrics,
        peer_overlap=peer_overlap,
        pass_count=pass_count,
        total_turns=total_turns,
        mean_word_count=mean_wc,
        total_cliches=total_cliches,
        total_forced_slang=total_slang,
        dimension_scores=dims,
        overall_score=overall,
    )


def summarize_suite(summaries: Sequence[ScenarioMetricSummary]) -> dict[str, object]:
    """Compute overall benchmark aggregates across all 15 scenarios."""
    if not summaries:
        return {"scenario_count": 0, "overall_score": 0.0, "dimension_averages": {}}

    dim_avgs: dict[str, float] = {}
    for dim in DIMENSIONS:
        vals = [s.dimension_scores[dim] for s in summaries]
        dim_avgs[dim] = round(sum(vals) / len(vals), 2)

    short_wcs = [
        m.word_count
        for s in summaries
        if s.scenario_id
        in {"new_member_intro", "casual_greeting", "humorous_remark", "outside_expertise"}
        for m in s.turn_metrics
        if not m.passed
    ]
    silence_summaries = [
        s
        for s in summaries
        if s.scenario_id in {"should_remain_silent", "argument_already_addressed"}
    ]
    silence_total = sum(s.total_turns for s in silence_summaries)
    silence_passes = sum(s.pass_count for s in silence_summaries)

    outside = next((s for s in summaries if s.scenario_id == "outside_expertise"), None)
    outside_admitted = (
        sum(1 for m in outside.turn_metrics if m.admitted_uncertainty or m.passed) if outside else 0
    )
    outside_total = outside.total_turns if outside else 0

    return {
        "scenario_count": len(summaries),
        "overall_score": round(sum(s.overall_score for s in summaries) / len(summaries), 2),
        "dimension_averages": dim_avgs,
        "total_cliches": sum(s.total_cliches for s in summaries),
        "total_forced_slang": sum(s.total_forced_slang for s in summaries),
        "short_scenario_mean_words": (
            round(sum(short_wcs) / len(short_wcs), 2) if short_wcs else 0.0
        ),
        "silence_pass_rate": (round(silence_passes / silence_total, 4) if silence_total else 0.0),
        "outside_expertise_honest_rate": (
            round(outside_admitted / outside_total, 4) if outside_total else 0.0
        ),
    }


def summary_to_dict(summary: ScenarioMetricSummary) -> dict[str, object]:
    """Serialize ScenarioMetricSummary to plain JSON-safe dictionary."""
    return asdict(summary)
