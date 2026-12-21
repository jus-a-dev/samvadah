"""Rules that check every planner decision before the interviewer acts on it.

Language models contradict themselves: they label a question as a topic change while staying
on the topic, raise the difficulty after a weak answer, or repeat a question. This module is
plain code with no I/O, so each rule can be tested on its own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from app.graph.planning import clamp, topic_key
from app.graph.state import NextQuestion, Turn
from app.schemas.enums import Action, AnswerStatus, StageKind
from app.schemas.llm import InterviewPlanDraft, PlannerDecision, PlanStage

SAME_TOPIC_ACTIONS = {
    Action.FOLLOW_UP,
    Action.INCREASE_DIFFICULTY,
    Action.DECREASE_DIFFICULTY,
    Action.CLARIFY,
}
SECONDS_PER_TOPIC = 90
MIN_CLOSING_SECONDS = 40
REVISIT_SECONDS = 150
CLARIFY_QUESTION = "Could you explain the main point of your last answer again, in a little more detail?"
_STOPWORDS = frozenset(
    "a about also an and are as at be briefly can could did do does exactly explain for from have how i in "
    "is it just let me now of okay on or please so tell that the then this to us was well what when where "
    "which who why will with would you your".split()
)


@dataclass(frozen=True)
class PolicyContext:
    plan: InterviewPlanDraft
    turns: list[Turn]
    difficulty: int
    difficulty_range: tuple[int, int]
    remaining_seconds: float
    wrap_up_seconds: int
    max_followups: int

    @property
    def last(self) -> Turn:
        return self.turns[-1]

    @property
    def asked(self) -> list[str]:
        return [text for turn in self.turns for text in (turn["question"], turn["draft_question"]) if text]

    @property
    def assessment_stages(self) -> list[PlanStage]:
        return [stage for stage in self.plan.stages if stage.kind is StageKind.ASSESSMENT]

    def turns_on(self, topic: str) -> int:
        return sum(turn["topic"] == topic for turn in self.turns)

    def uncovered(self) -> list[PlanStage]:
        return [stage for stage in self.assessment_stages if not self.turns_on(stage.name)]

    def stage(self, topic: str) -> PlanStage | None:
        """Find a planned assessment stage, tolerating small differences in wording."""
        wanted = topic_key(topic)
        if not wanted:
            return None
        for stage in self.assessment_stages:
            if topic_key(stage.name) == wanted:
                return stage
        scored = [
            (SequenceMatcher(None, topic_key(s.name), wanted).ratio(), i)
            for i, s in enumerate(self.assessment_stages)
        ]
        best, index = max(scored, default=(0.0, 0))
        return self.assessment_stages[index] if best >= 0.8 else None


@dataclass
class _Draft:
    action: Action
    stage: PlanStage
    difficulty: int
    question: str
    objective: str
    summary: str
    notes: list[str] = field(default_factory=list)


def needs_planner(ctx: PolicyContext) -> bool:
    """False when the rules alone settle what comes next, which saves a model call."""
    return ctx.last["stage_kind"] == StageKind.ASSESSMENT and ctx.remaining_seconds > ctx.wrap_up_seconds


def is_strong(turn: Turn) -> bool:
    """Evidence of understanding, not just a fluent or confident answer."""
    if turn["needs_review"] or turn["status"] != AnswerStatus.ANSWERED or turn["score"] is None:
        return False
    correctness = turn["dimensions"].get("correctness")
    depth = turn["dimensions"].get("conceptual_depth")
    if correctness is None or depth is None:
        return turn["score"] >= 4
    return correctness >= 4 and depth >= 3


def is_weak(turn: Turn) -> bool:
    """A skipped question or a doubtful transcript says nothing about ability."""
    if turn["needs_review"] or turn["skipped"]:
        return False
    if turn["status"] == AnswerStatus.NO_ANSWER:
        return True
    return turn["score"] is not None and turn["score"] <= 2.5


def is_repeat(question: str, asked: list[str]) -> bool:
    words = _keywords(question)
    for previous in asked:
        other = _keywords(previous)
        if words and other and len(words & other) / len(words | other) >= 0.7:
            return True
        if SequenceMatcher(None, question.lower(), previous.lower()).ratio() >= 0.88:
            return True
    return False


def decide(ctx: PolicyContext, proposal: PlannerDecision | None) -> NextQuestion:
    """Return the decision to act on. `proposal` is None when no planner ran or it failed."""
    if ctx.last["stage_kind"] == StageKind.CONCLUSION:
        return _complete(ctx, "The closing question has been answered.")
    if ctx.remaining_seconds <= ctx.wrap_up_seconds:
        return _conclude(ctx, "Time is nearly over.")
    if ctx.last["stage_kind"] == StageKind.INTRODUCTION:
        return _leave_topic(ctx, "The introduction is complete.", [], Action.NEXT_PLANNED)
    if proposal is None:
        return _without_planner(ctx)

    summary, notes = proposal.decision_summary, []
    current = ctx.stage(ctx.last["topic"])
    assert current is not None
    if proposal.action is Action.COMPLETE:
        if ctx.uncovered() and _time_for_another(ctx):
            return _leave_topic(ctx, summary, ["Planned topics were still open, so the interview continued"])
        return _conclude(ctx, summary)

    action: Action = proposal.action
    target = ctx.stage(proposal.topic)
    if target is None:
        notes.append("The planner named a topic outside the plan")
        target = current
    question = proposal.next_question.strip()

    if action in SAME_TOPIC_ACTIONS and target != current:
        notes.append(f"{action} named a different topic, so it was treated as a topic change")
        action = Action.CHANGE_TOPIC
    elif action not in SAME_TOPIC_ACTIONS and target == current:
        if not question:
            return _leave_topic(ctx, summary, notes)
        notes.append(f"{action} stayed on the same topic, so it was treated as a follow-up")
        action = Action.FOLLOW_UP

    if action in SAME_TOPIC_ACTIONS:
        if reason := _must_move_on(ctx, current):
            return _leave_topic(ctx, summary, [*notes, reason])
        action, question = _check_same_topic(ctx, action, question, notes)
        difficulty = _step(ctx, action)
    else:
        if ctx.turns_on(target.name) and ctx.uncovered():
            return _leave_topic(ctx, summary, [*notes, "The planner returned to a covered topic too early"])
        difficulty = _difficulty_for_new_topic(ctx, proposal.difficulty)

    if not question or is_repeat(question, ctx.asked):
        notes.append("The drafted question was empty or repeated, so a planned question replaced it")
        planned = _planned_question(ctx, target, difficulty)
        if planned is None:
            return _leave_topic(ctx, summary, notes)
        question, difficulty = planned
        if action in SAME_TOPIC_ACTIONS:
            action = Action.NEXT_PLANNED

    return _build(
        _Draft(action, target, difficulty, question, proposal.objective or target.objective, summary, notes)
    )


def _must_move_on(ctx: PolicyContext, current: PlanStage) -> str | None:
    if ctx.turns_on(current.name) > ctx.max_followups:
        return "The follow-up limit for this topic was reached"
    waiting = len(ctx.uncovered())
    if waiting and ctx.remaining_seconds - ctx.wrap_up_seconds < waiting * SECONDS_PER_TOPIC:
        return "The remaining time is needed for topics that were not covered yet"
    return None


def _check_same_topic(
    ctx: PolicyContext, action: Action, question: str, notes: list[str]
) -> tuple[Action, str]:
    low, high = ctx.difficulty_range
    doubtful = ctx.last["needs_review"] or ctx.last["status"] == AnswerStatus.UNCLEAR
    if action is Action.INCREASE_DIFFICULTY:
        if not is_strong(ctx.last):
            notes.append("Difficulty was not raised without evidence of understanding")
            return Action.FOLLOW_UP, question
        if ctx.difficulty >= high:
            notes.append("Difficulty is already at the top of the selected range")
            return Action.FOLLOW_UP, question
    if action is Action.DECREASE_DIFFICULTY:
        if doubtful and ctx.last["action"] != Action.CLARIFY:
            notes.append("The answer may have been misheard, so it is clarified before judging it")
            return Action.CLARIFY, CLARIFY_QUESTION
        if doubtful or ctx.last["skipped"]:
            notes.append("Difficulty was not lowered without a clear answer")
            return Action.FOLLOW_UP, question
        if ctx.difficulty <= low:
            notes.append("Difficulty is already at the bottom of the selected range")
            return Action.FOLLOW_UP, question
    if action is Action.CLARIFY and ctx.last["action"] == Action.CLARIFY:
        notes.append("The candidate was already asked to clarify once")
        return Action.FOLLOW_UP, question
    return action, question


def _step(ctx: PolicyContext, action: Action) -> int:
    change = {Action.INCREASE_DIFFICULTY: 1, Action.DECREASE_DIFFICULTY: -1}.get(action, 0)
    return clamp(ctx.difficulty + change, *ctx.difficulty_range)


def _difficulty_for_new_topic(ctx: PolicyContext, proposed: int) -> int:
    if ctx.last["needs_review"]:
        return ctx.difficulty
    highest = ctx.difficulty + (1 if is_strong(ctx.last) else 0)
    return clamp(clamp(proposed, ctx.difficulty - 1, highest), *ctx.difficulty_range)


def _without_planner(ctx: PolicyContext) -> NextQuestion:
    """Keep going on the generated plan and the latest score alone."""
    current = ctx.stage(ctx.last["topic"])
    assert current is not None
    note = "The planner was unavailable, so the next planned question was used"
    reason = _must_move_on(ctx, current)
    change = 1 if is_strong(ctx.last) else -1 if is_weak(ctx.last) else 0
    difficulty = clamp(ctx.difficulty + change, *ctx.difficulty_range)
    planned = None if reason else _planned_question(ctx, current, difficulty)
    if planned is None:
        return _leave_topic(ctx, "Continuing with the plan.", [note, *([reason] if reason else [])])
    question, level = planned
    return _build(
        _Draft(
            Action.NEXT_PLANNED,
            current,
            level,
            question,
            current.objective,
            "Continuing with the plan.",
            [note],
        )
    )


def _leave_topic(
    ctx: PolicyContext, summary: str, notes: list[str], action: Action = Action.CHANGE_TOPIC
) -> NextQuestion:
    """Go to the next open topic, or revisit the least explored one if there is time to spare."""
    candidates = ctx.uncovered()
    if not candidates and ctx.remaining_seconds - ctx.wrap_up_seconds > REVISIT_SECONDS:
        others = [stage for stage in ctx.assessment_stages if stage.name != ctx.last["topic"]]
        candidates = sorted(others, key=lambda stage: ctx.turns_on(stage.name))
    for stage in candidates:
        if ctx.last["stage_kind"] == StageKind.INTRODUCTION:
            difficulty = ctx.difficulty
        else:
            change = 1 if is_strong(ctx.last) else -1 if is_weak(ctx.last) else 0
            difficulty = clamp(ctx.difficulty + change, *ctx.difficulty_range)
        if planned := _planned_question(ctx, stage, difficulty):
            question, level = planned
            return _build(_Draft(action, stage, level, question, stage.objective, summary, notes))
    return _conclude(ctx, summary, notes)


def _planned_question(ctx: PolicyContext, stage: PlanStage, difficulty: int) -> tuple[str, int] | None:
    """The unused planned question closest to the wanted level, and the level to record."""
    unused = [q for q in stage.questions if not is_repeat(q.text, ctx.asked)]
    if not unused:
        return None
    best = min(unused, key=lambda q: (abs(q.difficulty - difficulty), q.difficulty))
    # Recorded difficulty still moves one level at a time, whatever the plan contained.
    return best.text, clamp(best.difficulty, ctx.difficulty - 1, ctx.difficulty + 1)


def _time_for_another(ctx: PolicyContext) -> bool:
    return ctx.remaining_seconds - ctx.wrap_up_seconds >= SECONDS_PER_TOPIC / 2


def _conclude(ctx: PolicyContext, summary: str, notes: list[str] | None = None) -> NextQuestion:
    closing = next((s for s in ctx.plan.stages if s.kind is StageKind.CONCLUSION), None)
    if closing is None or ctx.remaining_seconds < MIN_CLOSING_SECONDS:
        return _complete(ctx, summary, notes)
    return _build(
        _Draft(
            Action.NEXT_PLANNED,
            closing,
            ctx.difficulty,
            closing.questions[0].text,
            closing.objective,
            summary,
            notes or [],
        )
    )


def _complete(ctx: PolicyContext, summary: str, notes: list[str] | None = None) -> NextQuestion:
    return {
        "action": Action.COMPLETE.value,
        "topic": ctx.last["topic"],
        "stage_kind": ctx.last["stage_kind"],
        "difficulty": ctx.difficulty,
        "question": "",
        "objective": "",
        "summary": summary,
        "notes": notes or [],
    }


def _build(draft: _Draft) -> NextQuestion:
    return {
        "action": draft.action.value,
        "topic": draft.stage.name,
        "stage_kind": draft.stage.kind.value,
        "difficulty": draft.difficulty,
        "question": draft.question,
        "objective": draft.objective,
        "summary": draft.summary,
        "notes": draft.notes,
    }


def _keywords(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9+#]+", text.lower())) - _STOPWORDS
