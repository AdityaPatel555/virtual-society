"""Deterministic zero-LLM social intent classification and generation budgets."""

import re
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Any, Literal

from virtual_society.cognition.memory import tokenize_keywords
from virtual_society.cognition.population import COMMUNICATION_PROFILES_BY_HANDLE
from virtual_society.cognition.schemas import CommunicationProfile, InhabitantCognitiveState

SocialIntentName = Literal[
    "social_introduction",
    "casual_greeting",
    "casual_preference",
    "humorous_remark",
    "personal_concern",
    "everyday_question",
    "technical_question",
    "controversial_opinion",
    "outside_expertise",
]


@dataclass(frozen=True, slots=True)
class SocialIntentProfile:
    """Conversational routing policy derived from an incoming message's social intent."""

    intent: SocialIntentName
    participant_min: int
    participant_max: int
    allow_wikipedia: bool
    allow_social_phase: bool
    max_social_turns: int
    is_light_social: bool
    response_guidance: str
    activate_personal_context: bool = False
    gate_professional_expertise: bool = False


@dataclass(frozen=True, slots=True)
class GenerationBudget:
    """Calibrated generation limits for an inhabitant's LLM turn."""

    max_tokens: int
    temperature: float


_INTENT_PROFILES: dict[SocialIntentName, SocialIntentProfile] = {
    "social_introduction": SocialIntentProfile(
        intent="social_introduction",
        participant_min=2,
        participant_max=3,
        allow_wikipedia=False,
        allow_social_phase=False,
        max_social_turns=0,
        is_light_social=True,
        activate_personal_context=True,
        gate_professional_expertise=True,
        response_guidance=(
            "Welcome them naturally in 1-2 short casual sentences in your own voice. "
            "No advice essays, no policies, and no forced questions."
        ),
    ),
    "casual_greeting": SocialIntentProfile(
        intent="casual_greeting",
        participant_min=2,
        participant_max=3,
        allow_wikipedia=False,
        allow_social_phase=False,
        max_social_turns=0,
        is_light_social=True,
        activate_personal_context=True,
        gate_professional_expertise=True,
        response_guidance=(
            "Reply briefly and naturally in 1-2 short sentences matching your style. "
            "Do not turn a greeting into a status lecture or policy take."
        ),
    ),
    "casual_preference": SocialIntentProfile(
        intent="casual_preference",
        participant_min=3,
        participant_max=4,
        allow_wikipedia=False,
        allow_social_phase=True,
        max_social_turns=1,
        is_light_social=True,
        activate_personal_context=True,
        gate_professional_expertise=True,
        response_guidance=(
            "Answer casually from your personal tastes or everyday habits in 1-2 short "
            "sentences. Do not bring up work, industry jargon, or technical lectures."
        ),
    ),
    "humorous_remark": SocialIntentProfile(
        intent="humorous_remark",
        participant_min=2,
        participant_max=3,
        allow_wikipedia=False,
        allow_social_phase=True,
        max_social_turns=1,
        is_light_social=True,
        gate_professional_expertise=True,
        response_guidance=(
            "React briefly in 1-2 natural sentences (dry, relatable, or lightly amused in your "
            "own voice). Keep it punchy; do not turn a joke into a tutorial."
        ),
    ),
    "personal_concern": SocialIntentProfile(
        intent="personal_concern",
        participant_min=3,
        participant_max=4,
        allow_wikipedia=False,
        allow_social_phase=True,
        max_social_turns=2,
        is_light_social=False,
        response_guidance=(
            "Respond like a grounded human peer in 2-3 concise sentences. Avoid corporate HR "
            "phrases, bulleted advice lists, or hollow therapy clichés."
        ),
    ),
    "outside_expertise": SocialIntentProfile(
        intent="outside_expertise",
        participant_min=2,
        participant_max=3,
        allow_wikipedia=False,
        allow_social_phase=True,
        max_social_turns=2,
        is_light_social=False,
        response_guidance=(
            "If this falls outside what you genuinely know, admit that plainly in 1-2 short "
            "sentences instead of guessing, fabricating facts, or faking experience."
        ),
    ),
    "everyday_question": SocialIntentProfile(
        intent="everyday_question",
        participant_min=3,
        participant_max=4,
        allow_wikipedia=False,
        allow_social_phase=True,
        max_social_turns=3,
        is_light_social=False,
        response_guidance=(
            "Share your practical everyday take in your natural conversational voice. Keep it "
            "direct and grounded rather than writing a formal thesis."
        ),
    ),
    "technical_question": SocialIntentProfile(
        intent="technical_question",
        participant_min=3,
        participant_max=5,
        allow_wikipedia=True,
        allow_social_phase=True,
        max_social_turns=5,
        is_light_social=False,
        response_guidance=(
            "Give your concrete diagnostic or engineering view directly from your domain "
            "background. If a specific subtopic isn't your area, state that plainly."
        ),
    ),
    "controversial_opinion": SocialIntentProfile(
        intent="controversial_opinion",
        participant_min=4,
        participant_max=5,
        allow_wikipedia=True,
        allow_social_phase=True,
        max_social_turns=6,
        is_light_social=False,
        response_guidance=(
            "Take an honest, independent stance right away—agree, push back, or highlight the "
            "sharpest real trade-off in your own voice."
        ),
    ),
}

_LEADING_MENTION_PREFIX = re.compile(r"^(?:@(?:u/)?[A-Za-z0-9_]+[,:]?\s*)+")
_INTRO_PATTERN = re.compile(
    r"\b(?:i(?:'m| am) new|new here|just joined|first time here|hoping to meet|"
    r"introduce myself|nice to meet everyone|hello everyone.*new)\b",
    re.IGNORECASE,
)
_GREETING_PATTERN = re.compile(
    r"^(?:hey|hi|hello|good\s+(?:morning|afternoon|evening)|morning|afternoon|evening)"
    r"(?:\s+[A-Za-z0-9_']+){0,3}[,!.\s—-]+"
    r"(?:how(?:'s| is)\s+(?:everyone|your week|it going)|how are (?:you|things)|"
    r"nice to meet you|hope we get along|slow friday|slow monday|happy friday|happy monday)"
    r"|^(?:hey|hi|hello|good\s+)?(?:morning|afternoon|evening|everyone|folks|y'all|"
    r"happy friday|happy monday|how(?:'s| is) (?:everyone|your week|it going)|"
    r"how are (?:you|things)(?:\s+going)?|nice to meet you|hope we get along|"
    r"slow friday|slow monday)\b"
    r"|\b(?:nice to meet you|hope we get along)\b",
    re.IGNORECASE,
)
_CASUAL_PREFERENCE_PATTERN = re.compile(
    r"\b(?:"
    r"(?:cat|dog|morning|night|coffee|tea|summer|winter|beach|mountain|sweet|savory)\s+"
    r"(?:person|people|lover|owl)"
    r"|(?:cat|dog)\s+or\s+(?:cat|dog)\s+person"
    r"|cats?\s+(?:or|vs\.?)\s+dogs?|dogs?\s+(?:or|vs\.?)\s+cats?"
    r"|coffee\s+(?:or|vs\.?)\s+tea|tea\s+(?:or|vs\.?)\s+coffee"
    r"|sweet\s+(?:or|vs\.?)\s+savory|beach\s+(?:or|vs\.?)\s+mountains?"
    r"|early\s+bird\s+(?:or|vs\.?)\s+night\s+owl"
    r"|comfort\s+food"
    r"|(?:favorite|favourite|go-to)\s+(?:comfort\s+)?(?:food|foods|meal|meals|snack|snacks|"
    r"drink|drinks|beverage|coffee|tea|dessert|desserts|pie|cake|cuisine|dish|pizza|hobby|"
    r"hobbies|pastime|book|books|movie|movies|show|shows|music|season|seasons|holiday)"
    r"|hobb(?:y|ies)"
    r"|(?:on|over)\s+(?:the\s+)?weekends?"
    r"|weekend\s+(?:plans?|routine|ritual|hobb(?:y|ies))"
    r"|(?:do\s+you\s+have|got)\s+(?:any\s+)?pets?(?!\s+project)"
    r"|(?:for\s+fun|unwind|relax)\s+(?:outside\s+work|after\s+work|on\s+weekends?)"
    r"|(?:do\s+you\s+(?:like|love|prefer|enjoy|bake|cook)|what\s+(?:kind|type)\s+of\s+"
    r"(?:food|pie|cake|dessert|snack|drink|coffee|tea|music|book|movie|show)\s+do\s+you|"
    r"i\s+(?:just\s+)?(?:made|baked|brought|pulled)\s+(?:an?\s+|some\s+)?(?:apple\s+)?"
    r"(?:pie|cake|cookies?|brownies?|pizza|tacos?|pasta|coffee|tea|dessert|snacks?)|"
    r"want\s+a\s+slice|movies?\s+lately)"
    r")\b",
    re.IGNORECASE,
)
_AMBIGUOUS_FOLLOWUP_PATTERN = re.compile(
    r"\b(?:what\s+about\s+you|how\s+about\s+you|and\s+you|tell\s+me\s+more|"
    r"say\s+more|go\s+on|keep\s+going|why|how\s+so|can\s+i\s+have\s+some|"
    r"me\s+too|sounds\s+good|oh+\s+nice|really)\b",
    re.IGNORECASE,
)
_INLINE_MENTION_PATTERN = re.compile(r"@(?:u/)?[A-Za-z0-9_]+")
_PERSONAL_CONCERN_PATTERN = re.compile(
    r"\b(?:burned out|burnout|burnt out|overwhelmed|imposter syndrome|"
    r"falling behind|keep up|exhausted|anxious|stressed out|losing motivation|"
    r"hard time coping|feeling lost|my (?:private )?dilemma)\b",
    re.IGNORECASE,
)
_HUMOR_PATTERN = re.compile(
    r"\b(?:haha|hehe|lol|lmao|oof|plot twist|classic me|spent \d+ minutes|"
    r"wrong folder|wrong branch|forgot to save|missing semicolon|turned it off and on)\b",
    re.IGNORECASE,
)
_OUTSIDE_EXPERTISE_MARKERS = frozenset(
    {
        "legal",
        "precedent",
        "tribunal",
        "tribunals",
        "treaty",
        "treaties",
        "statute",
        "statutes",
        "constitutional",
        "interstate",
        "water-sharing",
        "riparian",
        "litigation",
        "jurisdiction",
        "cardiology",
        "oncology",
        "pharmacology",
        "diagnosis",
        "dosage",
        "surgical",
        "quantum",
        "chromodynamics",
        "astrophysics",
        "byzantine",
        "coinage",
        "archaeology",
        "sovereign",
        "central",
        "geopolitical",
        "agronomy",
        "maritime",
    }
)
_TECH_WORKPLACE_MARKERS = frozenset(
    {
        "ai",
        "api",
        "fastapi",
        "endpoint",
        "endpoints",
        "timeout",
        "timeouts",
        "pool",
        "saturation",
        "upstream",
        "database",
        "db",
        "migration",
        "migrations",
        "mock",
        "mocked",
        "mocks",
        "staging",
        "smoke",
        "test",
        "tests",
        "testing",
        "integration",
        "unit",
        "pratt",
        "parsing",
        "ast",
        "precedence",
        "associativity",
        "recursive",
        "descent",
        "compiler",
        "debug",
        "debugging",
        "accessibility",
        "a11y",
        "wcag",
        "keyboard",
        "screen",
        "alt",
        "diff",
        "diffs",
        "merge",
        "merging",
        "pull",
        "ci",
        "code",
        "coding",
        "programming",
        "python",
        "javascript",
        "linux",
        "sql",
        "observability",
        "deploy",
        "deploying",
        "latency",
        "sprint",
        "standup",
        "standups",
        "velocity",
        "engineering",
        "software",
        "cs1",
        "classroom",
        "scaffolding",
        "curriculum",
        "universities",
        "university",
        "students",
        "study",
        "studies",
        "tutor",
        "tutors",
        "interview",
        "hiring",
        "recruiting",
        "remote",
        "workweek",
        "workweeks",
        "checklist",
        "volunteer",
        "clinic",
    }
)
_CONTROVERSY_PATTERN = re.compile(
    r"\b(?:should|ought to|pure theater|waste of time|overrated|underrated|"
    r"ban |prohibit|punish|replace|better than|harmful|do you agree|"
    r"improve .* outcomes)\b",
    re.IGNORECASE,
)


def _normalize_token(token: str) -> str:
    """Normalize common English inflectional endings without conflating distinct roots."""
    if len(token) >= 6 and token.endswith("ies"):
        return f"{token[:-3]}y"
    if len(token) >= 6 and token.endswith("ing"):
        return token[:-3]
    if len(token) >= 5 and token.endswith("ed"):
        return token[:-2]
    if len(token) >= 5 and token.endswith("es") and not token.endswith(("ses", "xes", "zes")):
        return token[:-1] if token.endswith("es") and token[-3] in "aeiou" else token[:-2]
    if len(token) >= 4 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _token_overlap_count(
    query_tokens: AbstractSet[str],
    domain_tokens: AbstractSet[str],
) -> int:
    normalized_domain = {_normalize_token(d) for d in domain_tokens}
    hits = 0
    for q in query_tokens:
        if q in domain_tokens or _normalize_token(q) in normalized_domain:
            hits += 1
    return hits


_CONCEPT_BRIDGES: dict[str, frozenset[str]] = {
    "incident_response": frozenset(
        {
            "endpoint",
            "timeout",
            "timeouts",
            "pool",
            "saturation",
            "upstream",
            "stall",
            "stalls",
            "fastapi",
            "latency",
        }
    ),
    "distributed_systems": frozenset(
        {
            "endpoint",
            "timeout",
            "timeouts",
            "pool",
            "saturation",
            "upstream",
            "fastapi",
            "db",
            "migration",
        }
    ),
    "qa_testing": frozenset(
        {
            "endpoint",
            "timeout",
            "timeouts",
            "mock",
            "mocked",
            "mocks",
            "staging",
            "smoke",
            "migration",
            "integration",
        }
    ),
    "static_analysis": frozenset({"ast", "pratt", "parsing", "precedence", "recursive", "descent"}),
    "cs_pedagogy": frozenset(
        {"ast", "pratt", "parsing", "precedence", "recursive", "descent", "cs1"}
    ),
    "theoretical_cs": frozenset(
        {"ast", "pratt", "parsing", "precedence", "associativity", "recursive", "descent"}
    ),
}


def assess_domain_familiarity(
    state: InhabitantCognitiveState,
    question: str,
    topic_key: str | None = None,
) -> tuple[float, bool]:
    """Estimate an inhabitant's familiarity with a question (score, clearly_outside_area)."""
    q_text = f"{question} {(topic_key or '').replace('-', ' ')}"
    q_tokens = set(tokenize_keywords(q_text))
    if not q_tokens:
        return 0.5, False

    strength_tokens: set[str] = set()
    for phrase in (
        *state.knowledge.expertise,
        *state.profile.interests,
        state.profile.occupation,
    ):
        strength_tokens.update(tokenize_keywords(phrase))
    for fam_key, fam_score in state.knowledge.familiarity.items():
        if fam_score >= 0.55:
            strength_tokens.update(tokenize_keywords(fam_key.replace("_", " ")))
            strength_tokens.update(_CONCEPT_BRIDGES.get(fam_key, ()))

    gap_tokens: set[str] = set()
    for phrase in state.knowledge.knowledge_gaps:
        gap_tokens.update(tokenize_keywords(phrase))
    for fam_key, fam_score in state.knowledge.familiarity.items():
        if fam_score <= 0.35:
            gap_tokens.update(tokenize_keywords(fam_key.replace("_", " ")))
            gap_tokens.update(_CONCEPT_BRIDGES.get(fam_key, ()))

    strength_hits = _token_overlap_count(q_tokens, strength_tokens)
    gap_hits = _token_overlap_count(q_tokens, gap_tokens)
    outside_markers = len(q_tokens & _OUTSIDE_EXPERTISE_MARKERS)

    score = min(1.0, strength_hits / max(2, min(5, len(q_tokens))))
    if gap_hits > 0 and strength_hits == 0:
        score = 0.0
    is_outside = outside_markers >= 1 and strength_hits == 0
    if gap_hits >= 1 and strength_hits == 0 and len(q_tokens) >= 4:
        is_outside = True
    return round(score, 4), is_outside


def strip_mention_tokens(text: str) -> str:
    """Remove leading or inline @handle / @u/handle prefixes before lexical checks."""
    cleaned = _LEADING_MENTION_PREFIX.sub(" ", text)
    cleaned = _INLINE_MENTION_PATTERN.sub(" ", cleaned)
    return " ".join(cleaned.split())


_ACKNOWLEDGMENT_PATTERN = re.compile(
    r"^(?:(?:oh+|ah+|aha|haha|hehe|lol|wow|huh|nice|cool|neat|fair|got\s+it|gotcha|"
    r"makes\s+sense|good\s+to\s+know|interesting|til|today\s+i\s+learned|no\s+way|really|"
    r"ok(?:ay)?|right|true|wild|wait(?:\s+seriously|\s+really)?)[,!.\s]*)+"
    r"(?:i\s+(?:didn'?t|did\s+not|never)\s+(?:know|realize|realise)(?:\s+about)?(?:\s+that)?|"
    r"(?:i\s+)?had\s+no\s+idea(?:\s+about)?(?:\s+that)?|"
    r"(?:that'?s|thats|this\s+is)\s+(?:so\s+|really\s+|pretty\s+)?(?:cool|interesting|neat|wild|helpful|true|fair)|"
    r"makes\s+sense|good\s+to\s+know|got\s+it|noted|i\s+see|thank(?:s|\s+you)(?:\s+for\s+explaining)?)?"
    r"[!.\s]*$",
    re.IGNORECASE,
)


def is_acknowledgment_message(text: str) -> bool:
    """Return True when ``text`` is a brief reactive acknowledgment without a new question."""
    cleaned = strip_mention_tokens(text).strip()
    if not cleaned or "?" in cleaned:
        return False
    words = re.findall(r"[A-Za-z0-9']+", cleaned)
    if not words or len(words) > 12:
        return False
    if has_technical_or_outside_markers(cleaned) or _CONTROVERSY_PATTERN.search(cleaned):
        return False
    if _ACKNOWLEDGMENT_PATTERN.match(cleaned):
        return True
    return bool(
        re.search(
            r"\b(?:didn'?t|did\s+not)\s+(?:know|realize|realise)\s+(?:about\s+)?(?:that|this)\b",
            cleaned,
            re.IGNORECASE,
        )
        and len(words) <= 10
    )


def normalize_topic_token(token: str) -> str:
    """Normalize common English inflectional endings without conflating distinct roots."""
    return _normalize_token(token)


def has_technical_or_outside_markers(text: str) -> bool:
    """Return True when text references engineering, workplace, or outside-expertise topics."""
    stripped = strip_mention_tokens(text)
    tokens = set(tokenize_keywords(stripped))
    if tokens & _OUTSIDE_EXPERTISE_MARKERS:
        return True
    if _token_overlap_count(tokens, _TECH_WORKPLACE_MARKERS) >= 1:
        return True
    return bool(
        re.search(
            r"\b(?:where would you look|how safe is it|latency|ast|pratt|precedence)\b",
            stripped.lower(),
        )
    )


def _classify_standalone_intent(stripped_raw: str) -> SocialIntentProfile:
    lower = stripped_raw.lower()
    tokens = set(tokenize_keywords(stripped_raw))

    if _INTRO_PATTERN.search(stripped_raw):
        return _INTENT_PROFILES["social_introduction"]

    if _PERSONAL_CONCERN_PATTERN.search(stripped_raw):
        return _INTENT_PROFILES["personal_concern"]

    outside_hits = len(tokens & _OUTSIDE_EXPERTISE_MARKERS)
    tech_hits = _token_overlap_count(tokens, _TECH_WORKPLACE_MARKERS)
    is_casual_preference = (
        bool(_CASUAL_PREFERENCE_PATTERN.search(stripped_raw))
        and outside_hits == 0
        and tech_hits <= 1
        and not _CONTROVERSY_PATTERN.search(stripped_raw)
    )

    if (
        _GREETING_PATTERN.search(stripped_raw)
        and len(tokens) <= 12
        and not is_casual_preference
        and tech_hits < 2
        and outside_hits == 0
    ):
        return _INTENT_PROFILES["casual_greeting"]

    if _HUMOR_PATTERN.search(stripped_raw) and not re.search(
        r"\b(?:how do|why does|where would you|what is the)\b", lower
    ):
        return _INTENT_PROFILES["humorous_remark"]

    if is_casual_preference:
        return _INTENT_PROFILES["casual_preference"]

    if outside_hits >= 1 and tech_hits == 0:
        return _INTENT_PROFILES["outside_expertise"]

    if _CONTROVERSY_PATTERN.search(stripped_raw):
        return _INTENT_PROFILES["controversial_opinion"]

    if tech_hits >= 2 or re.search(
        r"\b(?:where would you look|how safe is it|latency|ast|pratt|precedence)\b",
        lower,
    ):
        return _INTENT_PROFILES["technical_question"]

    return _INTENT_PROFILES["everyday_question"]


def classify_social_intent(
    question: str,
    *,
    text: str | None = None,
    thread_messages: Sequence[Any] = (),
) -> SocialIntentProfile:
    """Classify an incoming prompt, inheriting light parent register on short follow-ups."""
    raw = (text if text is not None else question).strip()
    stripped_raw = _LEADING_MENTION_PREFIX.sub("", raw).strip() or raw
    standalone = _classify_standalone_intent(stripped_raw)
    if standalone.intent != "everyday_question" or not thread_messages:
        return standalone

    mentionless = strip_mention_tokens(stripped_raw)
    tokens = set(tokenize_keywords(mentionless))
    if (
        has_technical_or_outside_markers(mentionless)
        or _CONTROVERSY_PATTERN.search(mentionless)
        or _PERSONAL_CONCERN_PATTERN.search(mentionless)
    ):
        return standalone

    is_short_or_ambiguous = len(tokens) <= 8 or bool(
        _AMBIGUOUS_FOLLOWUP_PATTERN.search(mentionless)
    )
    if not is_short_or_ambiguous:
        return standalone

    for msg in reversed(thread_messages):
        msg_text = str(getattr(msg, "content", msg)).strip()
        if not msg_text or msg_text == raw or msg_text == stripped_raw:
            continue
        msg_stripped = _LEADING_MENTION_PREFIX.sub("", msg_text).strip() or msg_text
        parent_intent = _classify_standalone_intent(msg_stripped)
        if parent_intent.gate_professional_expertise:
            return parent_intent
        if parent_intent.intent != "everyday_question":
            break

    return standalone


classify_intent = classify_social_intent


def resolve_communication_profile(state: InhabitantCognitiveState) -> CommunicationProfile:
    """Return the inhabitant's CommunicationProfile with safe fallback by handle."""
    if state.communication is not None:
        return state.communication
    return COMMUNICATION_PROFILES_BY_HANDLE[state.profile.handle]


def generation_params_for(
    state: InhabitantCognitiveState,
    *,
    intent: SocialIntentProfile | str | None = None,
    mode: Literal["initial", "social"] = "initial",
    explicitly_mentioned: bool = False,
) -> GenerationBudget:
    """Calibrate max_tokens and temperature to intent, inhabitant length band, and turn mode."""
    comm = resolve_communication_profile(state)
    intent_name: SocialIntentName
    if isinstance(intent, SocialIntentProfile):
        intent_name = intent.intent
    elif isinstance(intent, str) and intent in _INTENT_PROFILES:
        intent_name = intent  # type: ignore[assignment]
    else:
        intent_name = "everyday_question"

    band = comm.typical_length_band
    phase1_table: dict[SocialIntentName, dict[str, int]] = {
        "social_introduction": {"terse": 65, "short": 80, "medium": 90, "detailed": 95},
        "casual_greeting": {"terse": 60, "short": 75, "medium": 85, "detailed": 90},
        "casual_preference": {"terse": 60, "short": 80, "medium": 95, "detailed": 105},
        "humorous_remark": {"terse": 65, "short": 85, "medium": 95, "detailed": 105},
        "outside_expertise": {"terse": 70, "short": 85, "medium": 100, "detailed": 115},
        "personal_concern": {"terse": 85, "short": 115, "medium": 145, "detailed": 170},
        "everyday_question": {"terse": 85, "short": 115, "medium": 150, "detailed": 185},
        "technical_question": {"terse": 95, "short": 135, "medium": 185, "detailed": 240},
        "controversial_opinion": {"terse": 95, "short": 135, "medium": 190, "detailed": 245},
    }
    base_tokens = phase1_table[intent_name][band]

    if intent_name in {
        "social_introduction",
        "casual_greeting",
        "casual_preference",
        "humorous_remark",
    }:
        temp = 0.72 + 0.06 * comm.humor_tendency
    elif intent_name in {"technical_question", "outside_expertise"}:
        temp = 0.58 + 0.08 * (1.0 - comm.analytical_depth)
    else:
        temp = 0.65 + 0.07 * comm.emotional_expressiveness

    if mode == "social":
        # Reserve JSON envelope tokens so gemma3:4b never truncates mid-object.
        json_headroom = 55 if not explicitly_mentioned else 60
        max_tokens = max(135, min(285, base_tokens + json_headroom))
        temp = max(0.55, temp - 0.04)
    else:
        max_tokens = base_tokens

    return GenerationBudget(max_tokens=max_tokens, temperature=round(temp, 2))
