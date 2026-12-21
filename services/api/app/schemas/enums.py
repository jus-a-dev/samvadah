"""Closed vocabularies shared by the API, the graph and the prompts."""

from __future__ import annotations

from enum import StrEnum


class InterviewType(StrEnum):
    TECHNICAL = "technical"
    HR = "hr"
    RESUME = "resume"
    DSA = "dsa"
    MACHINE_LEARNING = "machine_learning"
    GENERATIVE_AI = "generative_ai"
    SYSTEM_DESIGN = "system_design"
    CUSTOM = "custom"


class DifficultyMode(StrEnum):
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"
    ADAPTIVE = "adaptive"


class ExperienceLevel(StrEnum):
    STUDENT = "student"
    ENTRY = "entry"
    MID = "mid"
    SENIOR = "senior"


class Action(StrEnum):
    FOLLOW_UP = "FOLLOW_UP"
    INCREASE_DIFFICULTY = "INCREASE_DIFFICULTY"
    DECREASE_DIFFICULTY = "DECREASE_DIFFICULTY"
    CHANGE_TOPIC = "CHANGE_TOPIC"
    NEXT_PLANNED = "NEXT_PLANNED"
    CLARIFY = "CLARIFY"
    COMPLETE = "COMPLETE"


class StageKind(StrEnum):
    INTRODUCTION = "introduction"
    ASSESSMENT = "assessment"
    CONCLUSION = "conclusion"


class AnswerStatus(StrEnum):
    ANSWERED = "answered"
    PARTIAL = "partial"
    UNCLEAR = "unclear"
    OFF_TOPIC = "off_topic"
    NO_ANSWER = "no_answer"


class SessionStatus(StrEnum):
    CREATED = "created"
    PLANNING = "planning"
    READY = "ready"
    IN_PROGRESS = "in_progress"
    FINALIZING = "finalizing"
    COMPLETED = "completed"


class AnswerSource(StrEnum):
    VOICE = "voice"
    TEXT = "text"


INTERVIEW_TYPE_LABELS: dict[InterviewType, str] = {
    InterviewType.TECHNICAL: "Technical interview",
    InterviewType.HR: "HR interview",
    InterviewType.RESUME: "Resume-based interview",
    InterviewType.DSA: "Data structures and algorithms interview",
    InterviewType.MACHINE_LEARNING: "Machine learning interview",
    InterviewType.GENERATIVE_AI: "Generative AI and LLM interview",
    InterviewType.SYSTEM_DESIGN: "System design interview",
    InterviewType.CUSTOM: "Custom interview",
}

EXPERIENCE_LABELS: dict[ExperienceLevel, str] = {
    ExperienceLevel.STUDENT: "Student or intern",
    ExperienceLevel.ENTRY: "Entry level (0 to 2 years)",
    ExperienceLevel.MID: "Mid level (3 to 5 years)",
    ExperienceLevel.SENIOR: "Senior (6 or more years)",
}
