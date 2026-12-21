"""The interview through its HTTP API, on the real graph and database."""

from __future__ import annotations

import asyncio
import io
import itertools
import time
import uuid
from typing import Any

import pytest
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import func, select, text

from app.db import repository as repo
from app.db.models import AnswerEvaluation, InterviewQuestion, InterviewSession, Transcript
from app.providers.errors import ProviderError, QuotaExceededError
from app.providers.llm.base import LLMRequest
from app.providers.llm.mock import MockLLM
from app.services.resume import _clean

from .conftest import STRONG, WEAK, Api, ApiFactory


def make_pdf(lines: list[str], *, pages: int = 1, password: str | None = None) -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, encrypt=password)
    for _ in range(pages):
        for index, line in enumerate(lines):
            canvas.drawString(72, 780 - 16 * index, line)
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


RESUME_LINES = [
    "Asha Rao, Machine Learning Engineer",
    "Skills: PyTorch, Airflow, Postgres",
    "Built a churn model for 2 million customers and deployed it with Docker",
]


async def upload(api: Api, data: bytes, name: str = "resume.pdf") -> Any:
    return await api.http.post("/resumes", files={"file": (name, data, "application/pdf")})


# --- Full interviews ---------------------------------------------------------------------


async def test_complete_interview_with_resume_and_job_description(api: Api) -> None:
    resume = (await upload(api, make_pdf(RESUME_LINES))).json()
    job = await api.http.post(
        "/job-descriptions", json={"text": "We need an engineer who knows PyTorch and SQL."}
    )
    interview = await api.begin(resume_id=resume["id"], job_description_id=job.json()["id"])

    assert interview["status"] == "in_progress"
    assert interview["open_turn"] == 0
    assert interview["turns"][0]["text"].startswith("Hello Asha Rao")
    assert interview["current_stage"] == "Introduction"

    done = await api.finish(interview, STRONG)
    assert [turn["turn_index"] for turn in done["turns"]] == list(range(len(done["turns"])))
    assert len({turn["text"] for turn in done["turns"]}) == len(done["turns"]), "a question was repeated"
    assert {"Model evaluation", "Feature engineering", "Conclusion"} <= {t["stage"] for t in done["turns"]}

    report = (await api.http.get(f"/interviews/{done['id']}/report")).json()
    assert report["demo"] and report["narrative_available"]
    assert report["completion_status"] == "Completed"
    assert {t["topic"] for t in report["topics"]} == {"Model evaluation", "Feature engineering"}
    assert 1 <= report["overall_score"] <= 5
    evidence = report["topics"][0]["answers"][0]["dimensions"]["correctness"]["evidence"]
    assert evidence and evidence.lower() in STRONG.lower()
    assert [a["question"] for a in report["unscored"]][-1] == done["turns"][-1]["text"]

    history = (await api.http.get("/interviews")).json()
    assert [(item["id"], item["overall_score"]) for item in history] == [
        (done["id"], report["overall_score"])
    ]


async def test_difficulty_follows_the_answers(api: Api) -> None:
    async def levels(answer: str) -> list[int]:
        done = await api.finish(await api.begin(), answer)
        async with api.container.sessions() as db:
            questions = await repo.get_questions(db, uuid.UUID(done["id"]))
        return [q.difficulty for q in questions if q.stage_kind == "assessment"]

    strong, weak = await levels(STRONG), await levels(WEAK)
    assert max(strong) > strong[0]
    assert min(weak) < strong[0]
    for path in (strong, weak):
        assert all(abs(a - b) <= 1 for a, b in itertools.pairwise(path)), path


async def test_running_interview_reveals_no_scores_or_planned_questions(api: Api) -> None:
    interview = await api.begin()
    interview = await api.answer(interview, STRONG)
    body = (await api.http.get(f"/interviews/{interview['id']}")).text
    async with api.container.sessions() as db:
        plan = await repo.get_plan(db, uuid.UUID(interview["id"]))
    assert plan is not None
    unseen = [q["text"] for s in plan.plan["stages"] for q in s["questions"]]
    asked = " ".join(turn["text"] for turn in interview["turns"])
    assert not [text for text in unseen if text in body and text not in asked]
    for word in ("score", "evaluation_criteria", "knowledge_areas", "decision_summary"):
        assert word not in body
    assert (await api.http.get(f"/interviews/{interview['id']}/report")).status_code == 404


async def test_skipping_and_ending_early(api: Api) -> None:
    interview = await api.begin()
    interview = await api.answer(interview, STRONG)
    skipped = await api.http.post(
        f"/interviews/{interview['id']}/responses", json={"turn_index": 1, "skipped": True}
    )
    assert skipped.json()["turns"][1]["skipped"]
    ended = await api.http.post(f"/interviews/{interview['id']}/end")
    assert ended.json()["status"] == "completed"
    report = (await api.http.get(f"/interviews/{interview['id']}/report")).json()
    assert report["completion_status"] == "Ended early by the candidate"
    assert report["questions_skipped"] == 1
    assert report["overall_score"] is None, "a skipped question must not be scored"
    assert (await api.http.post(f"/interviews/{interview['id']}/end")).status_code == 409


async def test_time_limit_ends_the_interview(api: Api) -> None:
    interview = await api.begin()
    async with api.container.sessions() as db:
        await db.execute(text("update interview_sessions set active_seconds = 545"))
        await db.commit()
    interview = await api.answer(interview, STRONG)
    assert interview["current_stage"] == "Conclusion"
    interview = await api.answer(interview, STRONG)
    assert (interview["status"], interview["end_reason"]) == ("completed", "time")


async def test_answers_out_of_order_are_rejected(api: Api) -> None:
    interview = await api.begin()
    path = f"/interviews/{interview['id']}/responses"
    assert (await api.http.post(path, json={"turn_index": 3, "text": "hello"})).status_code == 409
    results = await asyncio.gather(
        *(api.http.post(path, json={"turn_index": 0, "text": f"answer {i}"}) for i in range(3))
    )
    assert sorted(r.status_code for r in results) == [200, 409, 409]
    async with api.container.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(InterviewQuestion)) == 2


# --- Failures and recovery ---------------------------------------------------------------


class FlakyLLM(MockLLM):
    """Fails for the chosen roles, counting calls to each."""

    def __init__(self, *failing: str, error: ProviderError | None = None) -> None:
        self.failing = set(failing)
        self.error = error or ProviderError("The language model service is down")
        self.calls: list[str] = []

    async def complete_json(self, model: str, request: LLMRequest, schema: Any) -> Any:
        self.calls.append(request.role)
        if request.role in self.failing:
            raise self.error
        return await super().complete_json(model, request, schema)

    async def stream_text(self, model: str, request: LLMRequest) -> Any:
        self.calls.append(request.role)
        if request.role in self.failing:
            raise self.error
        return await super().stream_text(model, request)


def use_llm(api: Api, llm: MockLLM) -> None:
    api.container.llm._provider = llm


async def test_interview_survives_a_language_model_outage(api: Api) -> None:
    """With the model down after planning, the plan alone carries the interview to its end."""
    interview = await api.begin()
    outage = FlakyLLM("interviewer", "planner", "evaluator", "report")
    use_llm(api, outage)
    done = await api.finish(interview, STRONG)
    report = (await api.http.get(f"/interviews/{done['id']}/report")).json()
    assert not report["narrative_available"]
    assert report["overall_score"] is None
    assert report["answers_unevaluated"] > 0

    use_llm(api, MockLLM())
    again = (await api.http.post(f"/interviews/{done['id']}/report")).json()
    assert again["narrative_available"] and again["performance_summary"]


async def test_postponed_evaluations_are_completed_at_the_end(api: Api) -> None:
    interview = await api.begin()
    interview = await api.answer(interview, STRONG)
    use_llm(api, FlakyLLM("evaluator"))
    interview = await api.answer(interview, STRONG)
    use_llm(api, MockLLM())
    await api.http.post(f"/interviews/{interview['id']}/end")
    report = (await api.http.get(f"/interviews/{interview['id']}/report")).json()
    assert report["answers_unevaluated"] == 0
    assert report["overall_score"] is not None


async def test_failed_planning_can_be_retried(api: Api) -> None:
    interview = await api.create()
    use_llm(api, FlakyLLM("plan"))
    failed = await api.http.post(f"/interviews/{interview['id']}/plan")
    assert failed.status_code == 503
    assert (await api.http.get(f"/interviews/{interview['id']}")).json()["status"] == "created"
    use_llm(api, MockLLM())
    planned = await api.http.post(f"/interviews/{interview['id']}/plan")
    assert planned.json()["status"] == "ready"


async def test_exhausted_daily_quota_is_explained_and_remembered(api: Api) -> None:
    interview = await api.create()
    exhausted = FlakyLLM("plan", error=QuotaExceededError("limit", daily=True))
    use_llm(api, exhausted)
    for _ in range(2):
        failed = await api.http.post(f"/interviews/{interview['id']}/plan")
        assert failed.status_code == 503
        assert "free AI quota is used up" in failed.json()["detail"]
    assert exhausted.calls == ["plan", "plan"], "each model is asked once, then left alone"


async def test_restart_during_a_step_continues_without_duplicates(make_api: ApiFactory) -> None:
    """Kill the server while it evaluates an answer, then carry on with a new one."""
    first = await make_api()
    interview = await first.begin()
    interview = await first.answer(interview, STRONG)

    reached = asyncio.Event()

    class Stuck(MockLLM):
        async def complete_json(self, model: str, request: LLMRequest, schema: Any) -> Any:
            if request.role == "planner":
                reached.set()
                await asyncio.sleep(3600)
            return await super().complete_json(model, request, schema)

    use_llm(first, Stuck())
    session_id = uuid.UUID(interview["id"])
    first.container.runner.spawn(
        session_id, first.container.runner.answer(session_id, 1, text=STRONG, source="text")
    )
    await asyncio.wait_for(reached.wait(), 10)
    await first.container.runner.shutdown()

    second = await make_api()
    second.http.cookies = first.http.cookies
    before = (await second.http.get(f"/interviews/{session_id}")).json()
    assert before["thinking"] and before["open_turn"] is None

    counting = FlakyLLM()
    use_llm(second, counting)
    await second.container.runner.recover(session_id)
    assert "evaluator" not in counting.calls, "the finished evaluation was repeated"
    after = (await second.http.get(f"/interviews/{session_id}")).json()
    assert after["open_turn"] == 2
    assert after["turns"][1]["answer"] == STRONG
    async with second.container.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(AnswerEvaluation)) == 1
    assert (await second.finish(after, STRONG))["status"] == "completed"


# --- Uploads -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"MZ\x90\x00 not a pdf", "Only PDF files"),
        (b"%PDF-1.7 but then nonsense", "could not be read"),
        (make_pdf(RESUME_LINES, password="secret"), "password-protected"),
        (make_pdf([]), "Too little text was found"),
        (make_pdf(RESUME_LINES, pages=13), "more than 12 pages"),
        (b"%PDF-" + b"0" * (5 * 1024 * 1024), "larger than 5 MB"),
    ],
    ids=["not-pdf", "corrupt", "encrypted", "scanned", "too-long", "too-large"],
)
async def test_unusable_resumes_are_explained(api: Api, data: bytes, message: str) -> None:
    response = await upload(api, data)
    assert response.status_code == 422
    assert message in response.json()["detail"]


def test_ligatures_in_resume_text_are_expanded() -> None:
    assert _clean("Air\ufb02ow and pro\ufb01ling\x00") == "Airflow and profiling"


async def test_resume_filename_is_sanitised(api: Api) -> None:
    response = await upload(api, make_pdf(RESUME_LINES), name="../../etc/pass<b>wd.pdf")
    assert response.json()["filename"] == "pass_b_wd.pdf"


# --- Isolation, validation and deletion --------------------------------------------------


async def test_other_browsers_cannot_reach_an_interview(api: Api) -> None:
    interview = await api.begin()
    resume = (await upload(api, make_pdf(RESUME_LINES))).json()
    stranger = Api(api.host, api.app)
    path = f"/interviews/{interview['id']}"
    assert (await stranger.http.get("/interviews")).json() == []
    for method, url in [
        ("GET", path),
        ("GET", f"{path}/report"),
        ("GET", f"{path}/report.pdf"),
        ("GET", f"{path}/questions/0/audio"),
        ("POST", f"{path}/plan"),
        ("POST", f"{path}/end"),
        ("DELETE", path),
        ("DELETE", f"{path}/audio"),
    ]:
        assert (await stranger.http.request(method, url)).status_code == 404, (method, url)
    borrowed = await stranger.http.post(
        "/interviews",
        json={
            "candidate_name": "X",
            "target_role": "Y",
            "experience_level": "entry",
            "interview_type": "resume",
            "duration_minutes": 10,
            "resume_id": resume["id"],
        },
    )
    assert borrowed.status_code == 404
    assert (await api.http.get(path)).status_code == 200


async def test_forged_cookie_is_ignored(api: Api) -> None:
    interview = await api.begin()
    forged = Api(api.host, api.app)
    forged.http.cookies.set("samvadah_user", api.http.cookies["samvadah_user"][:-3] + "abc")
    assert (await forged.http.get(f"/interviews/{interview['id']}")).status_code == 404


async def test_requests_from_other_sites_are_refused(api: Api) -> None:
    response = await api.http.post("/interviews", json={}, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"interview_type": "resume"}, "needs an uploaded resume"),
        ({"interview_type": "custom", "subjects": []}, "needs subjects"),
        ({"duration_minutes": 500}, "less than or equal to 60"),
        ({"candidate_name": "   "}, "at least 1 character"),
        ({"difficulty": "impossible"}, "Input should be"),
        ({"unexpected": 1}, "Extra inputs"),
    ],
)
async def test_invalid_configuration_is_explained(api: Api, change: dict[str, Any], message: str) -> None:
    body = {
        "candidate_name": "A",
        "target_role": "B",
        "experience_level": "entry",
        "interview_type": "technical",
        "duration_minutes": 10,
        **change,
    }
    response = await api.http.post("/interviews", json=body)
    assert response.status_code == 422
    assert message in response.json()["detail"]


async def test_starting_requires_consent_and_a_plan(api: Api) -> None:
    interview = await api.create()
    path = f"/interviews/{interview['id']}/start"
    assert (await api.http.post(path, json={"consent": False})).status_code == 422
    assert (await api.http.post(path, json={"consent": True})).status_code == 409


async def test_deleting_an_interview_removes_everything(api: Api) -> None:
    resume = (await upload(api, make_pdf(RESUME_LINES))).json()
    done = await api.finish(await api.begin(resume_id=resume["id"]), STRONG)
    assert (await api.http.delete(f"/interviews/{done['id']}")).status_code == 204
    async with api.container.sessions() as db:
        for table in (
            "interview_sessions",
            "interview_questions",
            "candidate_responses",
            "answer_evaluations",
            "interview_reports",
            "resumes",
            "candidate_profiles",
            "interview_configurations",
        ):
            assert await db.scalar(text(f"select count(*) from {table}")) == 0, table
        for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            found = await db.scalar(
                text(f"select count(*) from {table} where thread_id = :id"), {"id": done["id"]}
            )
            assert found == 0, table


async def test_expired_interviews_are_swept(make_api: ApiFactory) -> None:
    api = await make_api(interview_retention_days=30)
    old, recent = await api.create(), await api.create()
    async with api.container.sessions() as db:
        await db.execute(
            text("update interview_sessions set created_at = now() - interval '31 days' where id = :id"),
            {"id": old["id"]},
        )
        await db.commit()
    await api.container.retention.sweep()
    async with api.container.sessions() as db:
        assert [str(i) for i in await db.scalars(select(InterviewSession.id))] == [recent["id"]]


# --- Reports -----------------------------------------------------------------------------


async def test_pdf_shows_candidate_markup_as_text(api: Api) -> None:
    name = "Zoë <b>O'Neil</b> & Co"
    done = await api.finish(await api.begin(candidate_name=name), f"{STRONG} <font size=99>x</font> ≥ 5 → ok")
    response = await api.http.get(f"/interviews/{done['id']}/report.pdf")
    assert response.headers["content-type"] == "application/pdf"
    assert 'filename="interview-report-zo-b-o-neil-b-co-' in response.headers["content-disposition"]
    content = " ".join(
        " ".join(page.extract_text() for page in PdfReader(io.BytesIO(response.content)).pages).split()
    )
    assert name in content
    assert "<font size=99>x</font> ≥ 5 → ok" in content
    assert "not hiring decisions" in content
    # Postgres does not keep key order, so the renderer has to.
    positions = [
        content.index(label) for label in ("Correctness", "Conceptual depth", "Practical application")
    ]
    assert positions == sorted(positions)


async def test_unreliable_transcripts_do_not_change_scores(api: Api) -> None:
    interview = await api.answer(await api.begin(), STRONG)
    interview = await api.answer(interview, STRONG)
    async with api.container.sessions() as db:
        question = await repo.get_question(db, uuid.UUID(interview["id"]), 2)
        assert question is not None
        db.add(
            Transcript(
                session_id=question.session_id,
                question_id=question.id,
                raw_text=WEAK,
                confidence=0.3,
                low_confidence=True,
                provider="mock",
            )
        )
        await db.commit()
    runner, session_id = api.container.runner, uuid.UUID(interview["id"])
    await runner.answer(session_id, 2, text=WEAK, source="voice")
    await runner.finish(session_id)
    report = (await api.http.get(f"/interviews/{session_id}/report")).json()
    answers = [a for topic in report["topics"] for a in topic["answers"]]
    assert [a["needs_review"] for a in answers] == [False, True]
    assert report["answers_flagged"] == 1
    assert report["overall_score"] == answers[0]["score"]


# --- Live mode without keys --------------------------------------------------------------


async def test_live_mode_without_keys_explains_what_is_missing(make_api: ApiFactory) -> None:
    api = await make_api(inference_mode="live")
    config = (await api.http.get("/config")).json()
    assert config["missing_keys"] == ["GROQ_API_KEY", "DEEPGRAM_API_KEY"]
    assert not config["voice_input"] and not config["demo"]
    interview = await api.create()
    response = await api.http.post(f"/interviews/{interview['id']}/plan")
    assert response.status_code == 503
    assert "GROQ_API_KEY" in response.json()["detail"]


async def test_quota_estimate_reflects_usage(make_api: ApiFactory) -> None:
    api = await make_api(inference_mode="live", groq_api_key="k", deepgram_api_key="k")
    full = (await api.http.get("/quota", params={"duration_minutes": 30})).json()
    assert full["enough"] and full["requests_left_today"] == 100
    api.container.llm._limiter.seed("openai/gpt-oss-120b", [(time.time() - 600, 100)] * 90)
    low = (await api.http.get("/quota", params={"duration_minutes": 30})).json()
    assert not low["enough"] and low["requests_left_today"] == 10
