"""Interview graph nodes.

Each node does one job and returns only the state it changed. A node may run twice if the
process stops before its result is saved, so every database write is an upsert and work that
costs quota is skipped when its result already exists.
"""

from __future__ import annotations

import logging
import uuid
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any

from langgraph.types import interrupt

from app.config import Settings
from app.db import repository as repo
from app.db.session import SessionFactory
from app.graph.planning import (
    DIFFICULTY_RANGES,
    assessment_stage_count,
    ground_in_source,
    normalize_plan,
    starting_difficulty,
)
from app.graph.policy import PolicyContext, decide, is_repeat, needs_planner
from app.graph.scoring import answer_score, clean_evaluation
from app.graph.speech_text import end_of_first_question, is_usable, one_question, speakable
from app.graph.state import InterviewState, SubmittedAnswer, Turn
from app.prompts.library import PromptLibrary, untrusted
from app.providers.errors import InvalidOutputError, ProviderError
from app.providers.llm.base import LLMRequest
from app.schemas.enums import (
    EXPERIENCE_LABELS,
    INTERVIEW_TYPE_LABELS,
    Action,
    DifficultyMode,
    ExperienceLevel,
    InterviewType,
    SessionStatus,
    StageKind,
)
from app.schemas.llm import (
    AnswerEvaluationResult,
    DocumentAnalysis,
    InterviewPlanDraft,
    PlannerDecision,
)
from app.services import clock
from app.services.events import EventBus
from app.services.llm_service import LLMService
from app.services.report_service import ReportService
from app.services.speech import SpeechSynthesizer

logger = logging.getLogger(__name__)

# Sized so that one request fits the free plan's 8,000 tokens a minute.
RESUME_CHARACTERS = 12_000
JOB_DESCRIPTION_CHARACTERS = 5_000
RECENT_TURNS = 2
ANSWER_CHARACTERS = 1_500
OPENING = "OPENING"


@dataclass(frozen=True)
class Dependencies:
    settings: Settings
    sessions: SessionFactory
    llm: LLMService
    speech: SpeechSynthesizer
    prompts: PromptLibrary
    events: EventBus
    reports: ReportService


class InterviewNodes:
    def __init__(self, deps: Dependencies) -> None:
        self._d = deps

    # --- Before the interview -------------------------------------------------------------

    async def analyze_profile(self, state: InterviewState) -> InterviewState:
        """Set the difficulty range and starting level from the candidate's own choices."""
        config, profile = state["config"], state["profile"]
        mode = DifficultyMode(config["difficulty"])
        return {
            "difficulty_range": list(DIFFICULTY_RANGES[mode]),
            "difficulty": starting_difficulty(mode, ExperienceLevel(profile["experience_level"])),
            "turn_index": 0,
            "turns": [],
            "end_reason": None,
        }

    async def analyze_documents(self, state: InterviewState) -> InterviewState:
        resume, job = state["resume_text"], state["job_description"]
        if not resume and not job:
            return {"documents": None}
        request = LLMRequest(
            role="documents",
            system=self._d.prompts.render("document_analysis", target_role=state["profile"]["target_role"]),
            user="\n\n".join(
                [
                    untrusted("resume", resume[:RESUME_CHARACTERS]) if resume else "No resume was provided.",
                    untrusted("job description", job[:JOB_DESCRIPTION_CHARACTERS])
                    if job
                    else "No job description was provided.",
                ]
            ),
            max_output_tokens=1_800,
            temperature=0.1,
            context={"resume_text": resume},
        )
        analysis, _ = await self._d.llm.structured(request, DocumentAnalysis, session_id=_id(state))
        return {"documents": ground_in_source(analysis, resume).model_dump(mode="json")}

    async def generate_plan(self, state: InterviewState) -> InterviewState:
        config, profile = state["config"], state["profile"]
        low, high = state["difficulty_range"]
        stages = assessment_stage_count(config["duration_minutes"])
        facts = [
            f"Requested subjects: {', '.join(config['subjects']) or 'not specified'}",
            f"Suggested starting difficulty: {state['difficulty']}",
        ]
        if config["custom_focus"]:
            facts.append(untrusted("requested focus", config["custom_focus"]))
        if documents := state["documents"]:
            facts.append(untrusted("resume and job description facts", _document_facts(documents)))
        request = LLMRequest(
            role="plan",
            system=self._d.prompts.render(
                "plan_generation",
                duration_minutes=config["duration_minutes"],
                interview_type=_type_label(state),
                target_role=profile["target_role"],
                experience_level=EXPERIENCE_LABELS[ExperienceLevel(profile["experience_level"])],
                assessment_stages=stages,
                difficulty_range=f"{low} to {high}",
            ),
            user="\n".join(facts),
            max_output_tokens=4_500,
            context={
                "subjects": config["subjects"],
                "duration_minutes": config["duration_minutes"],
                "difficulty_range": (low, high),
                "assessment_stages": stages,
            },
        )
        draft, _ = await self._d.llm.structured(request, InterviewPlanDraft, session_id=_id(state))
        try:
            plan = normalize_plan(
                draft,
                duration_minutes=config["duration_minutes"],
                difficulty_range=(low, high),
                start=state["difficulty"],
            )
        except ValueError as error:
            raise InvalidOutputError(str(error)) from error

        async with self._d.sessions() as db:
            await repo.save_plan(
                db,
                _id(state),
                plan=plan.model_dump(mode="json"),
                document_analysis=state["documents"],
                prompt_version=self._d.prompts.version,
            )
            session = await repo.get_session(db, _id(state), lock=True)
            assert session is not None
            session.status = SessionStatus.READY
            session.error = None
            session.current_difficulty = plan.initial_difficulty
            await db.commit()

        intro = plan.stages[0]
        return {
            "plan": plan.model_dump(mode="json"),
            "difficulty": plan.initial_difficulty,
            "decision": {
                "action": OPENING,
                "topic": intro.name,
                "stage_kind": intro.kind.value,
                "difficulty": plan.initial_difficulty,
                "question": intro.questions[0].text,
                "objective": intro.objective,
                "summary": "Open the interview.",
                "notes": [],
            },
        }

    async def await_start(self, state: InterviewState) -> InterviewState:
        interrupt({"waiting_for": "start"})
        return {}

    # --- Asking ---------------------------------------------------------------------------

    async def generate_question(self, state: InterviewState) -> InterviewState:
        decision, turn_index, session_id = state["decision"], state["turn_index"], _id(state)
        async with self._d.sessions() as db:
            existing = await repo.get_question(db, session_id, turn_index)
        text = existing.text if existing else await self._phrase_question(state)

        async with self._d.sessions() as db:
            await repo.save_question(
                db,
                session_id,
                turn_index,
                topic=decision["topic"],
                stage_kind=decision["stage_kind"],
                difficulty=decision["difficulty"],
                action=decision["action"],
                text=text,
                objective=decision["objective"],
                decision_summary=decision["summary"],
                policy_notes=decision["notes"],
            )
            session = await repo.get_session(db, session_id, lock=True)
            assert session is not None
            session.stage = decision["topic"]
            session.current_difficulty = decision["difficulty"]
            await db.commit()
        self._d.events.publish(
            session_id, "next_question_generated", turn_index=turn_index, text=text, stage=decision["topic"]
        )
        return {"question": text, "difficulty": decision["difficulty"]}

    async def _phrase_question(self, state: InterviewState) -> str:
        """Let the interviewer word the planned question. Falls back to the plain question."""
        decision, turns = state["decision"], state["turns"]
        draft = decision["question"]
        asked = [turn["question"] for turn in turns]
        request = LLMRequest(
            role="interviewer",
            system=self._d.prompts.render(
                "interviewer",
                target_role=state["profile"]["target_role"],
                interview_type=_type_label(state),
            ),
            user="\n\n".join(
                [
                    f"Action: {decision['action']}\nTopic: {decision['topic']}\n"
                    f"Difficulty: {decision['difficulty']} of 5\nCandidate name: {state['profile']['name']}",
                    _conversation(turns[-RECENT_TURNS:]),
                    "Questions already asked:\n" + ("\n".join(f"- {q}" for q in asked) or "- none"),
                    f"Draft question: {draft}",
                    "Write what the interviewer says now.",
                ]
            ),
            max_output_tokens=500,
            temperature=0.6,
            context={
                "action": decision["action"],
                "draft_question": draft,
                "candidate_name": state["profile"]["name"],
            },
        )
        spoken = ""
        try:
            async with aclosing(self._d.llm.stream(request, session_id=_id(state))) as deltas:
                async for delta in deltas:
                    spoken += delta
                    self._d.events.publish(
                        _id(state), "question_delta", turn_index=state["turn_index"], text=speakable(spoken)
                    )
                    # Trailing whitespace shows the sentence has really ended.
                    if spoken[-1:].isspace() and end_of_first_question(speakable(spoken)):
                        break
        except ProviderError as error:
            logger.warning("Interviewer model unavailable, using the planned wording: %s", error)
            spoken = ""
        text = one_question(spoken)
        if not is_usable(text) or is_repeat(text, asked):
            greeting = f"Hello {state['profile']['name']}. " if decision["action"] == OPENING else ""
            return greeting + speakable(draft)
        return text

    async def synthesize_speech(self, state: InterviewState) -> InterviewState:
        """Prepare the voice clip. A failure leaves the question on screen and moves on."""
        session_id, turn_index = _id(state), state["turn_index"]
        available = True
        try:
            await self._d.speech.synthesize(clip_key(session_id, turn_index), state["question"])
        except ProviderError as error:
            available = False
            logger.warning("No voice for turn %s: %s", turn_index, error)
        self._d.events.publish(
            session_id, "interviewer_speaking", turn_index=turn_index, audio_available=available
        )
        return {}

    async def await_answer(self, state: InterviewState) -> InterviewState:
        # Nothing else belongs here: LangGraph re-runs this node from the top on resume.
        answer: SubmittedAnswer = interrupt({"waiting_for": "answer", "turn_index": state["turn_index"]})
        return {"answer": answer}

    # --- Listening ------------------------------------------------------------------------

    async def finalize_transcript(self, state: InterviewState) -> InterviewState:
        """Save the submitted answer and note whether the transcript can be trusted."""
        answer, decision, session_id = state["answer"], state["decision"], _id(state)
        async with self._d.sessions() as db:
            question = await repo.get_question(db, session_id, state["turn_index"])
            assert question is not None
            transcript = question.transcript
            needs_review = False
            if transcript is not None and answer["source"] == "voice":
                transcript.corrected = answer["text"].split() != transcript.raw_text.split()
                # A candidate who edited the text has already reviewed it.
                needs_review = transcript.low_confidence and not transcript.corrected
            await repo.save_response(
                db,
                question.id,
                session_id=session_id,
                text=answer["text"],
                source=answer["source"],
                skipped=answer["skipped"],
            )
            await db.commit()
        turn: Turn = {
            "turn_index": state["turn_index"],
            "topic": decision["topic"],
            "stage_kind": decision["stage_kind"],
            "difficulty": decision["difficulty"],
            "action": decision["action"],
            "question": state["question"],
            "draft_question": decision["question"],
            "answer": answer["text"],
            "skipped": answer["skipped"],
            "status": None,
            "score": None,
            "dimensions": {},
            "needs_review": needs_review,
            "summary": "",
            "gaps": [],
        }
        earlier = [t for t in state["turns"] if t["turn_index"] != state["turn_index"]]
        return {"turns": [*earlier, turn]}

    async def evaluate_answer(self, state: InterviewState) -> InterviewState:
        turn = state["turns"][-1]
        # Small talk and skipped questions are recorded but never scored.
        if turn["stage_kind"] == StageKind.ASSESSMENT and not turn["skipped"]:
            try:
                turn = await self._evaluate(state, turn)
            except ProviderError as error:
                # The final evaluation step tries again before the report is written.
                logger.warning("Evaluation postponed for turn %s: %s", turn["turn_index"], error)
        self._d.events.publish(_id(state), "answer_evaluated", turn_index=turn["turn_index"])
        return {"turns": [*state["turns"][:-1], turn]}

    async def _evaluate(self, state: InterviewState, turn: Turn) -> Turn:
        stage = next(s for s in state["plan"]["stages"] if s["name"] == turn["topic"])
        request = evaluation_request(
            self._d.prompts,
            interview_type=_type_label(state),
            target_role=state["profile"]["target_role"],
            experience_level=state["profile"]["experience_level"],
            stage=stage,
            question=turn["question"],
            difficulty=turn["difficulty"],
            answer=turn["answer"],
            needs_review=turn["needs_review"],
        )
        result, model = await self._d.llm.structured(request, AnswerEvaluationResult, session_id=_id(state))
        dimensions = clean_evaluation(result, turn["answer"])
        score = answer_score(result.answer_status, dimensions)
        async with self._d.sessions() as db:
            question = await repo.get_question(db, _id(state), turn["turn_index"])
            assert question is not None and question.response is not None
            await repo.save_evaluation(
                db,
                question.response.id,
                session_id=_id(state),
                answer_status=result.answer_status.value,
                summary=result.summary,
                dimensions=dimensions,
                score=score,
                needs_review=turn["needs_review"],
                prompt_version=self._d.prompts.version,
                model=model,
            )
            await db.commit()
        gaps = [gap for value in dimensions.values() for gap in value["gaps"]]
        return {
            **turn,
            "status": result.answer_status.value,
            "score": score,
            "dimensions": {name: value["score"] for name, value in dimensions.items()},
            "summary": result.summary,
            "gaps": list(dict.fromkeys(gaps))[:4],
        }

    # --- Deciding -------------------------------------------------------------------------

    async def decide_next(self, state: InterviewState) -> InterviewState:
        async with self._d.sessions() as db:
            session = await repo.get_session(db, _id(state))
            assert session is not None
            remaining = clock.remaining_seconds(session)
        low, high = state["difficulty_range"]
        ctx = PolicyContext(
            plan=InterviewPlanDraft.model_validate(state["plan"]),
            turns=state["turns"],
            difficulty=state["difficulty"],
            difficulty_range=(low, high),
            remaining_seconds=remaining,
            wrap_up_seconds=min(
                self._d.settings.wrap_up_seconds, session.configuration.duration_minutes * 12
            ),
            max_followups=self._d.settings.max_followups_per_topic,
        )
        proposal = None
        if needs_planner(ctx):
            try:
                proposal = await self._ask_planner(state, ctx)
            except ProviderError as error:
                logger.warning("Planner unavailable, continuing with the plan: %s", error)
        decision = decide(ctx, proposal)
        if decision["notes"]:
            logger.info("Policy adjusted turn %s: %s", state["turn_index"], "; ".join(decision["notes"]))
        if decision["action"] == Action.COMPLETE:
            timed_out = remaining <= ctx.wrap_up_seconds
            return {"decision": decision, "end_reason": "time" if timed_out else "completed"}
        return {"decision": decision}

    async def _ask_planner(self, state: InterviewState, ctx: PolicyContext) -> PlannerDecision:
        last = ctx.last
        uncovered = [stage.name for stage in ctx.uncovered()]
        outline = "\n".join(
            f"- {stage.name}: {'not covered' if stage.name in uncovered else 'covered'}; "
            f"knowledge: {', '.join(stage.knowledge_areas)}; "
            f"follow-ups: {', '.join(stage.followup_directions)}"
            for stage in ctx.assessment_stages
        )
        older = "\n".join(
            f"- {turn['topic']}: {turn['question']} -> {turn['summary'] or 'no evaluation'}"
            for turn in ctx.turns[:-RECENT_TURNS]
        )
        scores = ", ".join(f"{name} {score}" for name, score in last["dimensions"].items() if score)
        request = LLMRequest(
            role="planner",
            system=self._d.prompts.render(
                "planner_decision",
                interview_type=_type_label(state),
                target_role=state["profile"]["target_role"],
            ),
            user="\n\n".join(
                [
                    f"Planned topics:\n{outline}",
                    f"Earlier questions:\n{older or '- none'}",
                    _conversation(ctx.turns[-RECENT_TURNS:]),
                    f"Current topic: {last['topic']}\nQuestions on this topic: {ctx.turns_on(last['topic'])}\n"
                    f"Current difficulty: {ctx.difficulty} (range {ctx.difficulty_range[0]} to "
                    f"{ctx.difficulty_range[1]})\nRemaining time: {int(ctx.remaining_seconds)} seconds",
                    f"Evaluation of the latest answer: status {last['status'] or 'not available'}; "
                    f"scores: {scores or 'none'}; {last['summary']} Gaps: {'; '.join(last['gaps']) or 'none'}. "
                    + ("The transcript is unreliable." if last["needs_review"] else ""),
                ]
            ),
            max_output_tokens=1_200,
            temperature=0.4,
            context={
                "topic": last["topic"],
                "next_topic": uncovered[0] if uncovered else None,
                "difficulty": ctx.difficulty,
                "score": last["score"],
                "turns_on_topic": ctx.turns_on(last["topic"]),
            },
        )
        decision, _ = await self._d.llm.structured(request, PlannerDecision, session_id=_id(state))
        return decision

    async def advance(self, state: InterviewState) -> InterviewState:
        """Shared by every "ask again" branch: move to the next turn."""
        return {"turn_index": state["turn_index"] + 1}

    # --- Finishing ------------------------------------------------------------------------

    async def final_evaluation(self, state: InterviewState) -> InterviewState:
        """Stop the clock and score any answers whose evaluation failed earlier."""
        session_id = _id(state)
        ended_early = bool(state.get("answer", {}).get("end_requested"))
        async with self._d.sessions() as db:
            session = await repo.get_session(db, session_id, lock=True)
            assert session is not None
            clock.save_clock(session, keep_running=False)
            session.status = SessionStatus.FINALIZING
            session.end_reason = "ended_by_candidate" if ended_early else state["end_reason"]
            await db.commit()
        self._d.events.publish(session_id, "interview_completed")

        turns: list[Turn] = []
        for turn in state["turns"]:
            pending = (
                turn["stage_kind"] == StageKind.ASSESSMENT and not turn["skipped"] and turn["status"] is None
            )
            if pending:
                try:
                    turn = await self._evaluate(state, turn)
                except ProviderError as error:
                    logger.warning("Turn %s stays unevaluated: %s", turn["turn_index"], error)
            turns.append(turn)
        return {"turns": turns, "end_reason": "ended_by_candidate" if ended_early else state["end_reason"]}

    async def generate_report(self, state: InterviewState) -> InterviewState:
        await self._d.reports.build(_id(state))
        self._d.events.publish(_id(state), "report_ready")
        return {}


def clip_key(session_id: uuid.UUID, turn_index: int) -> str:
    return f"{session_id}:{turn_index}"


def _id(state: InterviewState) -> uuid.UUID:
    return uuid.UUID(state["session_id"])


def _type_label(state: InterviewState) -> str:
    return INTERVIEW_TYPE_LABELS[InterviewType(state["config"]["interview_type"])].lower()


def _document_facts(documents: dict[str, Any]) -> str:
    projects = "; ".join(f"{p['name']} ({p['description']})" for p in documents["projects"])
    return "\n".join(
        [
            f"Skills: {', '.join(documents['skills']) or 'none listed'}",
            f"Projects: {projects or 'none listed'}",
            f"Highlights: {'; '.join(documents['experience_highlights']) or 'none listed'}",
            f"Job requirements: {'; '.join(documents['job_requirements']) or 'none listed'}",
            f"Worth exploring: {'; '.join(documents['suggested_focus']) or 'none listed'}",
        ]
    )


def _conversation(turns: list[Turn]) -> str:
    if not turns:
        return "The interview has not started yet."
    parts = ["Recent conversation:"]
    for turn in turns:
        answer = "(skipped)" if turn["skipped"] else turn["answer"][:ANSWER_CHARACTERS]
        parts.append(f"Interviewer ({turn['topic']}): {turn['question']}\n{untrusted('answer', answer)}")
    return "\n".join(parts)


def evaluation_request(
    prompts: PromptLibrary,
    *,
    interview_type: str,
    target_role: str,
    experience_level: str,
    stage: dict[str, Any],
    question: str,
    difficulty: int,
    answer: str,
    needs_review: bool,
) -> LLMRequest:
    return LLMRequest(
        role="evaluator",
        system=prompts.render(
            "evaluator",
            interview_type=interview_type,
            target_role=target_role,
            experience_level=EXPERIENCE_LABELS[ExperienceLevel(experience_level)],
        ),
        user="\n\n".join(
            [
                f"Topic: {stage['name']}\nDifficulty: {difficulty} of 5\nQuestion: {question}",
                "Signs of a strong answer: " + "; ".join(stage["evaluation_criteria"]),
                "Relevant knowledge: " + "; ".join(stage["knowledge_areas"]),
                "The transcript may contain recognition errors."
                if needs_review
                else "The transcript is reliable.",
                untrusted("answer", answer),
            ]
        ),
        max_output_tokens=2_000,
        temperature=0.1,
        context={"answer": answer},
    )
