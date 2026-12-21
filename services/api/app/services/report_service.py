"""Builds the final report from stored evaluations.

Scores are calculated here from the saved per-answer evaluations. The language model only
writes the summary and recommendations; if it is unavailable the report is still complete
apart from that text, which can be generated later.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from collections.abc import Sequence

from app.config import Settings
from app.db import repository as repo
from app.db.models import InterviewQuestion, InterviewSession
from app.db.session import SessionFactory
from app.graph.planning import topic_key
from app.graph.scoring import mean, weighted_mean
from app.prompts.library import PromptLibrary, untrusted
from app.providers.errors import ProviderError
from app.providers.llm.base import LLMRequest
from app.schemas.enums import INTERVIEW_TYPE_LABELS, InterviewType, SessionStatus, StageKind
from app.schemas.llm import DIMENSIONS, ReportNarrative
from app.schemas.report import (
    AnswerReport,
    CompetencyReport,
    DimensionReport,
    InterviewReportData,
    Recommendations,
    TopicReport,
)
from app.services import clock
from app.services.llm_service import LLMService

logger = logging.getLogger(__name__)

COMPETENCIES = {
    "correctness": "Technical knowledge",
    "conceptual_depth": "Conceptual understanding",
    "practical_application": "Practical knowledge",
    "problem_solving": "Problem-solving",
    "communication": "Communication",
}
COMPLETION_LABELS = {
    "completed": "Completed",
    "time": "Completed (time limit reached)",
    "ended_by_candidate": "Ended early by the candidate",
}
EVIDENCE_CHARACTERS = 160


class ReportService:
    def __init__(
        self, sessions: SessionFactory, llm: LLMService, prompts: PromptLibrary, settings: Settings
    ) -> None:
        self._sessions = sessions
        self._llm = llm
        self._prompts = prompts
        self._settings = settings

    async def build(self, session_id: uuid.UUID) -> InterviewReportData:
        async with self._sessions() as db:
            session = await repo.get_session(db, session_id)
            assert session is not None
            questions = await repo.get_questions(db, session_id)
        report = assemble_report(session, questions)
        if any(topic.answers for topic in report.topics):
            try:
                narrative = await self._write_narrative(report, session_id)
                add_narrative(report, narrative)
            except ProviderError as error:
                logger.warning("Report %s has no written summary: %s", session_id, error)

        async with self._sessions() as db:
            await repo.save_report(
                db, session_id, overall_score=report.overall_score, data=report.model_dump(mode="json")
            )
            session = await repo.get_session(db, session_id, lock=True)
            assert session is not None
            session.status = SessionStatus.COMPLETED
            session.completed_at = session.completed_at or clock.now()
            session.error = None
            await db.commit()
        return report

    async def _write_narrative(self, report: InterviewReportData, session_id: uuid.UUID) -> ReportNarrative:
        request = LLMRequest(
            role="report",
            system=self._prompts.render(
                "report", interview_type=report.interview_type.lower(), target_role=report.target_role
            ),
            user=_evaluation_digest(report),
            max_output_tokens=3_000,
            temperature=0.3,
            context={"topics": [topic.topic for topic in report.topics]},
        )
        narrative, _ = await self._llm.structured(request, ReportNarrative, session_id=session_id)
        return narrative


def assemble_report(session: InterviewSession, questions: Sequence[InterviewQuestion]) -> InterviewReportData:
    """Everything in the report except the written summary, from stored data alone."""
    scored = [q for q in questions if q.stage_kind == StageKind.ASSESSMENT and q.response]
    answers = {q.turn_index: _answer(q) for q in questions if q.response}
    counted = [a for q in scored if _counts(a := answers[q.turn_index])]

    topics: list[TopicReport] = []
    for name in dict.fromkeys(q.topic for q in scored):
        group = [answers[q.turn_index] for q in scored if q.topic == name]
        gaps = [gap for a in group for d in a.dimensions.values() for gap in d.gaps]
        topics.append(
            TopicReport(
                topic=name,
                score=mean([a.score for a in group if _counts(a) and a.score is not None]),
                strengths=[],
                improvements=list(dict.fromkeys(gaps))[:3],
                answers=group,
            )
        )

    competencies = []
    for key in DIMENSIONS:
        values = [a.dimensions[key].score for a in counted if key in a.dimensions]
        present = [float(v) for v in values if v is not None]
        competencies.append(
            CompetencyReport(
                key=key, label=COMPETENCIES[key], score=mean(present), answers_counted=len(present)
            )
        )

    gap_counts = Counter(gap for topic in topics for gap in topic.improvements)
    configuration = session.configuration
    return InterviewReportData(
        candidate_name=configuration.profile.name,
        target_role=configuration.profile.target_role,
        interview_type=INTERVIEW_TYPE_LABELS[InterviewType(configuration.interview_type)],
        interview_date=session.started_at or session.created_at,
        configured_minutes=configuration.duration_minutes,
        actual_minutes=round(clock.elapsed_seconds(session) / 60, 1),
        completion_status=COMPLETION_LABELS.get(session.end_reason or "", "Not completed"),
        demo=session.inference_mode == "mock",
        overall_score=weighted_mean({c.key: c.score for c in competencies}),
        performance_summary="",
        narrative_available=False,
        questions_asked=len(questions),
        questions_answered=sum(not a.skipped for a in answers.values()),
        questions_skipped=sum(a.skipped for a in answers.values()),
        answers_flagged=sum(answers[q.turn_index].needs_review for q in scored),
        answers_unevaluated=sum(
            answers[q.turn_index].status is None and not answers[q.turn_index].skipped for q in scored
        ),
        topics=topics,
        competencies=competencies,
        recommendations=Recommendations(
            concepts_to_revise=[gap for gap, _ in gap_counts.most_common(5)],
            learning_topics=[],
            practice_questions=[],
            strengths_to_build_on=[],
        ),
        unscored=[
            answers[q.turn_index]
            for q in questions
            if q.stage_kind != StageKind.ASSESSMENT and q.turn_index in answers
        ],
    )


def add_narrative(report: InterviewReportData, narrative: ReportNarrative) -> None:
    feedback = {topic_key(item.topic): item for item in narrative.topic_feedback}
    for topic in report.topics:
        if item := feedback.get(topic_key(topic.topic)):
            topic.strengths = item.strengths[:3]
            topic.improvements = item.improvements[:3] or topic.improvements
    report.performance_summary = narrative.performance_summary
    report.narrative_available = True
    report.recommendations = Recommendations(
        concepts_to_revise=narrative.concepts_to_revise[:5] or report.recommendations.concepts_to_revise,
        learning_topics=narrative.learning_topics[:4],
        practice_questions=narrative.practice_questions[:5],
        strengths_to_build_on=narrative.strengths_to_build_on[:4],
    )


def _counts(answer: AnswerReport) -> bool:
    """Doubtful transcripts are shown but never lower or raise a score."""
    return answer.score is not None and not answer.needs_review


def _answer(question: InterviewQuestion) -> AnswerReport:
    response = question.response
    assert response is not None
    evaluation, transcript = response.evaluation, question.transcript
    return AnswerReport(
        turn_index=question.turn_index,
        question=question.text,
        difficulty=question.difficulty,
        answer=response.text,
        source=response.source,
        skipped=response.skipped,
        corrected=bool(transcript and transcript.corrected),
        needs_review=bool(evaluation and evaluation.needs_review),
        status=evaluation.answer_status if evaluation else None,
        summary=evaluation.summary if evaluation else "",
        score=evaluation.score if evaluation else None,
        dimensions={
            key: DimensionReport(
                score=value["score"],
                explanation=value["explanation"],
                evidence=value["evidence"],
                gaps=value["gaps"],
            )
            for key, value in (evaluation.dimensions if evaluation else {}).items()
        },
    )


def _evaluation_digest(report: InterviewReportData) -> str:
    """Compact input for the summary, small enough for the per-minute token limit."""
    lines = [
        f"Overall score: {report.overall_score or 'not available'} of 5",
        f"Completion: {report.completion_status}. Skipped questions: {report.questions_skipped}.",
        "Competencies: "
        + ", ".join(f"{c.label} {c.score}" for c in report.competencies if c.score is not None),
    ]
    for topic in report.topics:
        lines.append(f"\nTopic: {topic.topic} (score {topic.score or 'not available'})")
        for answer in topic.answers:
            lines.append(f"- Question (difficulty {answer.difficulty}): {answer.question}")
            if answer.skipped:
                lines.append("  Skipped by the candidate.")
                continue
            if answer.needs_review:
                lines.append("  The transcript was unreliable, so this answer is not scored.")
                continue
            quotes = [d.evidence for d in answer.dimensions.values() if d.evidence]
            gaps = list(dict.fromkeys(g for d in answer.dimensions.values() for g in d.gaps))
            lines.append(f"  Score {answer.score}. {answer.summary}")
            lines.append(f"  Gaps: {'; '.join(gaps[:4]) or 'none recorded'}")
            if quotes:
                best = " / ".join(dict.fromkeys(quotes))
                lines.append("  " + untrusted("quote", best[:EVIDENCE_CHARACTERS]))
    return "\n".join(lines)
