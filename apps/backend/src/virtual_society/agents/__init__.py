"""Agent-domain contracts and pure opinion math for Virtual Society."""

from virtual_society.agents.opinion_math import (
    AgentOpinionMismatchError,
    ArgumentWeightDetail,
    AssessedPeerArgument,
    DuplicateAssessedArgumentError,
    NaiveTimestampError,
    OpinionMathResult,
    OpinionUpdateConfig,
    OpinionUpdateResult,
    SelfArgumentAssessmentError,
    apply_opinion_update,
    build_assessed_peer_arguments,
    compute_opinion_update,
)
from virtual_society.agents.schemas import (
    AgentDecision,
    AgentPersonality,
    AgentProfile,
    Opinion,
    VoiceProfile,
)

__all__ = [
    "AgentDecision",
    "AgentOpinionMismatchError",
    "AgentPersonality",
    "AgentProfile",
    "ArgumentWeightDetail",
    "AssessedPeerArgument",
    "DuplicateAssessedArgumentError",
    "NaiveTimestampError",
    "Opinion",
    "OpinionMathResult",
    "OpinionUpdateConfig",
    "OpinionUpdateResult",
    "SelfArgumentAssessmentError",
    "VoiceProfile",
    "apply_opinion_update",
    "build_assessed_peer_arguments",
    "compute_opinion_update",
]
