"""Renders a report as a PDF."""

from __future__ import annotations

import io
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Flowable,
    HRFlowable,
    KeepTogether,
    ListFlowable,
    ListItem,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.schemas.llm import DIMENSIONS
from app.schemas.report import AnswerReport, InterviewReportData, TopicReport

FONT_DIR = Path(__file__).parent / "fonts"
INK = colors.HexColor("#1B2540")
MUTED = colors.HexColor("#5A647A")
LINE = colors.HexColor("#D5DAE3")
ACCENT = colors.HexColor("#3B4CB0")
MARGIN = 20 * mm
# ReportLab insets text by this much inside the margins; tables have to match it.
FRAME_PADDING = 6
WIDTH = A4[0] - 2 * (MARGIN + FRAME_PADDING)

pdfmetrics.registerFont(TTFont("Body", FONT_DIR / "DejaVuSans.ttf"))
pdfmetrics.registerFont(TTFont("Body-Bold", FONT_DIR / "DejaVuSans-Bold.ttf"))


def _style(name: str, size: float, **options: object) -> ParagraphStyle:
    defaults: dict[str, object] = {
        "fontName": "Body",
        "fontSize": size,
        "leading": size * 1.45,
        "textColor": INK,
        "alignment": TA_LEFT,
    }
    return ParagraphStyle(name, **{**defaults, **options})


TITLE = _style("title", 19, fontName="Body-Bold", spaceAfter=2)
HEADING = _style("heading", 12.5, fontName="Body-Bold", spaceBefore=15, spaceAfter=6, keepWithNext=1)
SUBHEADING = _style("subheading", 10, fontName="Body-Bold", spaceBefore=9, spaceAfter=3, keepWithNext=1)
BODY = _style("body", 8.8, spaceAfter=4)
SMALL = _style("small", 7.6, textColor=MUTED, spaceAfter=3)
SCORE = _style("score", 24, fontName="Body-Bold", textColor=ACCENT)


def _p(text: str, style: ParagraphStyle = BODY) -> Paragraph:
    """All report text passes through here, so markup in answers is shown, not interpreted."""
    return Paragraph(escape(text).replace("\n", "<br/>"), style)


def _score(value: float | None) -> str:
    return "Not scored" if value is None else f"{value:.1f} / 5"


def _bullets(items: list[str]) -> ListFlowable:
    return ListFlowable(
        [ListItem(_p(item), leftIndent=11) for item in items],
        bulletType="bullet",
        bulletFontSize=6,
        bulletColor=ACCENT,
        leftIndent=11,
    )


def _table(rows: list[list[Flowable]], widths: list[float], *, header: bool = False) -> Table:
    style = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    if header:
        style.append(("LINEBELOW", (0, 0), (-1, 0), 1, INK))
    return Table(rows, colWidths=widths, style=TableStyle(style), repeatRows=int(header))


def render_pdf(report: InterviewReportData) -> bytes:
    story: list[Flowable] = [
        _p("Interview performance report", TITLE),
        _p(report.disclaimer, SMALL),
    ]
    if report.demo:
        story.append(
            _p("Demo mode: these scores come from simple rules, not from an AI assessment.", SUBHEADING)
        )
    story += _overview(report)
    story += _competencies(report)
    story += _recommendations(report)
    story.append(_p("Topic-wise evaluation", HEADING))
    for topic in report.topics:
        story += _topic(topic)
    if not report.topics:
        story.append(_p("No assessed questions were answered in this interview."))
    if report.unscored:
        story.append(_p("Other parts of the conversation (not scored)", HEADING))
        for answer in report.unscored:
            story += [_p(answer.question, SUBHEADING), _p(answer.answer or "No answer given.")]

    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"Interview report - {report.candidate_name}",
        author="Samvadah",
    )

    def footer(canvas: object, doc: SimpleDocTemplate) -> None:
        canvas.saveState()  # type: ignore[attr-defined]
        canvas.setFont("Body", 7)  # type: ignore[attr-defined]
        canvas.setFillColor(MUTED)  # type: ignore[attr-defined]
        canvas.drawString(MARGIN + FRAME_PADDING, 10 * mm, "Indicative AI assessment, not a hiring decision")  # type: ignore[attr-defined]
        canvas.drawRightString(A4[0] - MARGIN - FRAME_PADDING, 10 * mm, f"Page {doc.page}")  # type: ignore[attr-defined]
        canvas.restoreState()  # type: ignore[attr-defined]

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


def _overview(report: InterviewReportData) -> list[Flowable]:
    facts = [
        ("Candidate", report.candidate_name),
        ("Target role", report.target_role),
        ("Interview", report.interview_type),
        ("Date", report.interview_date.strftime("%d %B %Y, %H:%M UTC")),
        ("Duration", f"{report.actual_minutes:g} of {report.configured_minutes} minutes"),
        ("Status", report.completion_status),
        (
            "Questions",
            f"{report.questions_asked} asked, {report.questions_answered} answered, "
            f"{report.questions_skipped} skipped",
        ),
    ]
    rows: list[list[Flowable]] = [[_p(label, SMALL), _p(value)] for label, value in facts]
    story: list[Flowable] = [
        Spacer(1, 6),
        _table(rows, [32 * mm, WIDTH - 32 * mm]),
        _p("Overall performance", HEADING),
        _p(_score(report.overall_score), SCORE),
        Spacer(1, 5),
        _p(report.performance_summary or "The written summary was not available when this PDF was created."),
    ]
    if report.answers_flagged:
        story.append(
            _p(
                f"{report.answers_flagged} answer(s) had an unreliable transcript and were not counted.",
                SMALL,
            )
        )
    if report.answers_unevaluated:
        story.append(_p(f"{report.answers_unevaluated} answer(s) could not be evaluated.", SMALL))
    return story


def _competencies(report: InterviewReportData) -> list[Flowable]:
    rows: list[list[Flowable]] = [[_p("Competency", SMALL), _p("Score", SMALL), _p("Answers counted", SMALL)]]
    rows += [[_p(c.label), _p(_score(c.score)), _p(str(c.answers_counted))] for c in report.competencies]
    table = _table(rows, [WIDTH * 0.5, WIDTH * 0.25, WIDTH * 0.25], header=True)
    return [KeepTogether([_p("Competency analysis", HEADING), table])]


def _recommendations(report: InterviewReportData) -> list[Flowable]:
    advice = report.recommendations
    sections = [
        ("Strengths to build upon", advice.strengths_to_build_on),
        ("Concepts to revise", advice.concepts_to_revise),
        ("Suggested learning topics", [f"{t.topic}: {t.reason}" for t in advice.learning_topics]),
        ("Practice questions", advice.practice_questions),
    ]
    story: list[Flowable] = [_p("Recommendations", HEADING)]
    for title, items in sections:
        if items:
            story += [_p(title, SUBHEADING), _bullets(items)]
    return story if len(story) > 1 else []


def _topic(topic: TopicReport) -> list[Flowable]:
    story: list[Flowable] = [_p(f"{topic.topic}: {_score(topic.score)}", SUBHEADING)]
    if topic.strengths:
        story += [_p("Strengths", SMALL), _bullets(topic.strengths)]
    if topic.improvements:
        story += [_p("Areas for improvement", SMALL), _bullets(topic.improvements)]
    for answer in topic.answers:
        story += _answer(answer)
    story.append(HRFlowable(width="100%", color=LINE, spaceBefore=8, spaceAfter=2))
    return story


def _answer(answer: AnswerReport) -> list[Flowable]:
    if answer.skipped:
        outcome = "Skipped, not scored"
    elif answer.needs_review:
        outcome = "Unreliable transcript, not counted"
    elif answer.status is None:
        outcome = "Not evaluated"
    else:
        outcome = _score(answer.score)
    story: list[Flowable] = [
        Spacer(1, 5),
        _p(f"Question {answer.turn_index + 1} (difficulty {answer.difficulty} of 5): {outcome}", SMALL),
        _p(answer.question, SUBHEADING),
        _p(answer.answer or "No answer given."),
    ]
    if answer.summary:
        story.append(_p(f"Evaluation: {answer.summary}"))
    rows: list[list[Flowable]] = []
    for key in DIMENSIONS:
        value = answer.dimensions.get(key)
        if value is None or value.score is None:
            continue
        detail = [_p(value.explanation)]
        if value.evidence:
            detail.append(_p(f"Evidence: “{value.evidence}”", SMALL))
        if value.gaps:
            detail.append(_p("Gaps: " + "; ".join(value.gaps), SMALL))
        label = key.replace("_", " ").capitalize()
        rows.append([_p(label, SMALL), _p(f"{value.score} / 5"), detail])
    if rows:
        story.append(_table(rows, [36 * mm, 16 * mm, WIDTH - 52 * mm]))
    return story
