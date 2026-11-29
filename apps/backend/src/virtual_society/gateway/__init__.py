"""Bounded interfaces to model-backed capabilities.

Provider implementations do not receive simulation-wide state or authority to change any
domain data.
"""

from virtual_society.gateway.debate import (
    ArgumentAssessmentProvider,
    ArgumentAssessmentRequest,
    AssessmentValidationError,
    DuplicateAssessmentError,
    FakeArgumentAssessmentProvider,
    MissingAssessmentError,
    UnexpectedAssessmentError,
    validate_assessments_for_request,
)
from virtual_society.gateway.initial_opinions import (
    FakeInitialOpinionProvider,
    InitialOpinionProvider,
    InitialOpinionRequest,
    ScriptedOpinionTopicMismatchError,
    UnknownScriptedOpinionError,
)

__all__ = [
    "ArgumentAssessmentProvider",
    "ArgumentAssessmentRequest",
    "AssessmentValidationError",
    "DuplicateAssessmentError",
    "FakeArgumentAssessmentProvider",
    "FakeInitialOpinionProvider",
    "InitialOpinionProvider",
    "InitialOpinionRequest",
    "MissingAssessmentError",
    "ScriptedOpinionTopicMismatchError",
    "UnexpectedAssessmentError",
    "UnknownScriptedOpinionError",
    "validate_assessments_for_request",
]
