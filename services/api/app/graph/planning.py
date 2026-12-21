"""Deterministic parts of planning: sizes, difficulty ranges and clean-up of generated plans."""

from __future__ import annotations

import re

from app.schemas.enums import DifficultyMode, ExperienceLevel, StageKind
from app.schemas.llm import DocumentAnalysis, InterviewPlanDraft, PlannedQuestion, PlanStage

DIFFICULTY_RANGES: dict[DifficultyMode, tuple[int, int]] = {
    DifficultyMode.BEGINNER: (1, 2),
    DifficultyMode.INTERMEDIATE: (2, 4),
    DifficultyMode.ADVANCED: (3, 5),
    DifficultyMode.ADAPTIVE: (1, 5),
}
ADAPTIVE_START: dict[ExperienceLevel, int] = {
    ExperienceLevel.STUDENT: 2,
    ExperienceLevel.ENTRY: 2,
    ExperienceLevel.MID: 3,
    ExperienceLevel.SENIOR: 4,
}
DEFAULT_INTRO = "Could you briefly introduce yourself and what brings you to this role?"
DEFAULT_CLOSE = "Before we finish, is there anything relevant you would like to add?"


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def starting_difficulty(mode: DifficultyMode, experience: ExperienceLevel) -> int:
    low, high = DIFFICULTY_RANGES[mode]
    if mode is DifficultyMode.ADAPTIVE:
        return ADAPTIVE_START[experience]
    return low if mode is DifficultyMode.BEGINNER else (low + high) // 2


def assessment_stage_count(duration_minutes: int) -> int:
    if duration_minutes <= 5:
        return 1
    if duration_minutes <= 10:
        return 2
    if duration_minutes <= 20:
        return 3
    if duration_minutes <= 30:
        return 4
    return 5 if duration_minutes <= 45 else 6


def normalize_plan(
    draft: InterviewPlanDraft, *, duration_minutes: int, difficulty_range: tuple[int, int], start: int
) -> InterviewPlanDraft:
    """Make a generated plan safe to run: one intro, unique topics, one closing, exact duration."""
    low, high = difficulty_range
    intro = next((s for s in draft.stages if s.kind is StageKind.INTRODUCTION), None)
    outro = next((s for s in draft.stages if s.kind is StageKind.CONCLUSION), None)

    assessment: list[PlanStage] = []
    seen: set[str] = set()
    for stage in draft.stages:
        key = topic_key(stage.name)
        if stage.kind is not StageKind.ASSESSMENT or key in seen:
            continue
        seen.add(key)
        questions = [
            PlannedQuestion(text=q.text, difficulty=clamp(q.difficulty, low, high)) for q in stage.questions
        ]
        assessment.append(
            stage.model_copy(update={"questions": sorted(questions, key=lambda q: q.difficulty)})
        )
    if not assessment:
        raise ValueError("The plan contains no assessment stages")

    stages = [
        intro or _default_stage("Introduction", StageKind.INTRODUCTION, DEFAULT_INTRO),
        *assessment,
        outro or _default_stage("Conclusion", StageKind.CONCLUSION, DEFAULT_CLOSE),
    ]
    return InterviewPlanDraft(
        initial_difficulty=clamp(clamp(draft.initial_difficulty, start - 1, start + 1), low, high),
        stages=_fit_duration(stages, duration_minutes),
    )


def _default_stage(name: str, kind: StageKind, question: str) -> PlanStage:
    return PlanStage(
        name=name,
        kind=kind,
        duration_minutes=1,
        objective="Settle in and hear the candidate's background"
        if kind is StageKind.INTRODUCTION
        else "Give the candidate a chance to add anything relevant",
        knowledge_areas=[],
        evaluation_criteria=[],
        followup_directions=[],
        questions=[PlannedQuestion(text=question, difficulty=1)],
    )


def _fit_duration(stages: list[PlanStage], total: int) -> list[PlanStage]:
    """Scale stage lengths to half-minute steps that add up to exactly `total`."""
    scale = total / sum(stage.duration_minutes for stage in stages)
    minutes = [max(0.5, round(stage.duration_minutes * scale * 2) / 2) for stage in stages]
    longest = max(range(len(minutes)), key=minutes.__getitem__)
    minutes[longest] = max(0.5, minutes[longest] + total - sum(minutes))
    return [
        stage.model_copy(update={"duration_minutes": value})
        for stage, value in zip(stages, minutes, strict=True)
    ]


def topic_key(name: str) -> str:
    return " ".join(re.findall(r"[a-z0-9+#]+", name.lower()))


def ground_in_source(analysis: DocumentAnalysis, resume_text: str) -> DocumentAnalysis:
    """Drop skills and projects that do not literally appear in the resume."""
    source = topic_key(resume_text)
    padded = f" {source} "
    return analysis.model_copy(
        update={
            "skills": [s for s in analysis.skills if topic_key(s) and f" {topic_key(s)} " in padded],
            "projects": [p for p in analysis.projects if topic_key(p.name) and topic_key(p.name) in source],
            "experience_highlights": analysis.experience_highlights if source else [],
        }
    )
