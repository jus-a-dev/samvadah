"""Structured outputs the language model must return.

Bounds are enforced by Pydantic after parsing. `to_strict_schema` strips the keywords
that strict JSON-schema modes reject before the schema is sent to a provider.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.enums import Action, AnswerStatus, StageKind

DIMENSIONS = (
    "correctness",
    "conceptual_depth",
    "practical_application",
    "problem_solving",
    "communication",
)


class LlmOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Project(LlmOutput):
    name: str
    description: str


class DocumentAnalysis(LlmOutput):
    """Facts taken from the resume and job description."""

    skills: list[str]
    projects: list[Project]
    experience_highlights: list[str]
    job_requirements: list[str]
    suggested_focus: list[str]


class PlannedQuestion(LlmOutput):
    text: str = Field(min_length=8)
    difficulty: int = Field(ge=1, le=5)


class PlanStage(LlmOutput):
    name: str = Field(min_length=2)
    kind: StageKind
    duration_minutes: float = Field(gt=0)
    objective: str
    knowledge_areas: list[str]
    evaluation_criteria: list[str]
    followup_directions: list[str]
    questions: list[PlannedQuestion] = Field(min_length=1)


class InterviewPlanDraft(LlmOutput):
    initial_difficulty: int = Field(ge=1, le=5)
    stages: list[PlanStage] = Field(min_length=1)


class PlannerDecision(LlmOutput):
    action: Action
    topic: str
    difficulty: int = Field(ge=1, le=5)
    next_question: str
    objective: str
    decision_summary: str
    estimated_time_seconds: int = Field(ge=0, le=1800)


class DimensionScore(LlmOutput):
    applicable: bool
    score: int | None = Field(ge=1, le=5)
    explanation: str
    evidence: str
    gaps: list[str]


class AnswerEvaluationResult(LlmOutput):
    answer_status: AnswerStatus
    summary: str
    correctness: DimensionScore
    conceptual_depth: DimensionScore
    practical_application: DimensionScore
    problem_solving: DimensionScore
    communication: DimensionScore

    def dimension(self, name: str) -> DimensionScore:
        value = getattr(self, name)
        assert isinstance(value, DimensionScore)
        return value


class LearningTopic(LlmOutput):
    topic: str
    reason: str


class TopicFeedback(LlmOutput):
    topic: str
    strengths: list[str]
    improvements: list[str]


class ReportNarrative(LlmOutput):
    performance_summary: str
    strengths_to_build_on: list[str]
    concepts_to_revise: list[str]
    learning_topics: list[LearningTopic]
    practice_questions: list[str]
    topic_feedback: list[TopicFeedback]

    @field_validator("performance_summary")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("performance_summary must not be empty")
        return value


_UNSUPPORTED = {
    "default", "title", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
    "minLength", "maxLength", "minItems", "maxItems", "pattern", "format",
}  # fmt: skip


def to_strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON schema for strict mode: all properties required, none extra, no value bounds."""

    def clean(node: Any, *, is_property_map: bool = False) -> Any:
        if isinstance(node, list):
            return [clean(item) for item in node]
        if not isinstance(node, dict):
            return node
        result = {
            key: clean(value, is_property_map=key in ("properties", "$defs"))
            for key, value in node.items()
            if is_property_map or key not in _UNSUPPORTED
        }
        if not is_property_map and node.get("type") == "object" and "properties" in node:
            result["additionalProperties"] = False
            result["required"] = list(node["properties"])
        return result

    cleaned = clean(model.model_json_schema())
    assert isinstance(cleaned, dict)
    return cleaned
