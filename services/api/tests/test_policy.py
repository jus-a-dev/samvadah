"""The rules that check planner decisions."""

from __future__ import annotations

from typing import Any

import pytest

from app.graph.policy import CLARIFY_QUESTION, PolicyContext, decide, is_repeat, needs_planner
from app.graph.state import Turn
from app.schemas.enums import Action
from app.schemas.llm import InterviewPlanDraft, PlannerDecision


def stage(name: str, kind: str, questions: list[tuple[str, int]]) -> dict[str, Any]:
    return {
        "name": name,
        "kind": kind,
        "duration_minutes": 5,
        "objective": f"Assess {name}",
        "knowledge_areas": [],
        "evaluation_criteria": [],
        "followup_directions": [],
        "questions": [{"text": text, "difficulty": level} for text, level in questions],
    }


PLAN = InterviewPlanDraft.model_validate(
    {
        "initial_difficulty": 2,
        "stages": [
            stage("Introduction", "introduction", [("Please introduce yourself.", 1)]),
            stage(
                "Overfitting",
                "assessment",
                [
                    ("What is overfitting?", 1),
                    ("How does regularisation reduce variance?", 3),
                    ("When would early stopping hurt a transformer?", 5),
                ],
            ),
            stage(
                "Model evaluation",
                "assessment",
                [
                    ("Why can accuracy mislead on imbalanced classes?", 2),
                    ("How would you calibrate predicted probabilities?", 4),
                ],
            ),
            stage("Conclusion", "conclusion", [("Anything you would like to add?", 1)]),
        ],
    }
)


def turn(topic: str = "Overfitting", **overrides: Any) -> Turn:
    kind = {"Introduction": "introduction", "Conclusion": "conclusion"}.get(topic, "assessment")
    base: dict[str, Any] = {
        "turn_index": 1,
        "topic": topic,
        "stage_kind": kind,
        "difficulty": 2,
        "action": "FOLLOW_UP",
        "question": "What is overfitting?",
        "draft_question": "What is overfitting?",
        "answer": "It memorises noise.",
        "skipped": False,
        "status": "answered",
        "score": 3.0,
        "dimensions": {"correctness": 3, "conceptual_depth": 3},
        "needs_review": False,
        "summary": "",
        "gaps": [],
    }
    return {**base, **overrides}  # type: ignore[typeddict-item]


STRONG = {"score": 4.4, "dimensions": {"correctness": 5, "conceptual_depth": 4}}
WEAK = {"score": 1.6, "dimensions": {"correctness": 1, "conceptual_depth": 1}}


def context(*turns: Turn, **overrides: Any) -> PolicyContext:
    values: dict[str, Any] = {
        "plan": PLAN,
        "turns": list(turns) or [turn()],
        "difficulty": 2,
        "difficulty_range": (1, 5),
        "remaining_seconds": 900,
        "wrap_up_seconds": 75,
        "max_followups": 2,
        **overrides,
    }
    return PolicyContext(**values)


def proposal(action: str, topic: str = "Overfitting", **overrides: Any) -> PlannerDecision:
    values: dict[str, Any] = {
        "action": action,
        "topic": topic,
        "difficulty": 2,
        "next_question": "How would dropout change the training curve you described?",
        "objective": "Probe understanding",
        "decision_summary": "Reason.",
        "estimated_time_seconds": 90,
        **overrides,
    }
    return PlannerDecision(**values)


def test_strong_answer_allows_a_harder_question() -> None:
    result = decide(context(turn(**STRONG)), proposal("INCREASE_DIFFICULTY", difficulty=5))
    assert (result["action"], result["difficulty"], result["notes"]) == ("INCREASE_DIFFICULTY", 3, [])


@pytest.mark.parametrize(
    "answer",
    [
        {},
        WEAK,
        {**STRONG, "status": "partial"},
        {**STRONG, "needs_review": True},
        {"score": 4.0, "dimensions": {"correctness": 5, "conceptual_depth": 2}},
        {"status": None, "score": None, "dimensions": {}},
    ],
)
def test_difficulty_is_not_raised_without_evidence(answer: dict[str, Any]) -> None:
    result = decide(context(turn(**answer)), proposal("INCREASE_DIFFICULTY", difficulty=3))
    assert (result["action"], result["difficulty"]) == ("FOLLOW_UP", 2)
    assert result["notes"]


def test_weak_answer_lowers_difficulty_by_one() -> None:
    result = decide(context(turn(**WEAK), difficulty=4), proposal("DECREASE_DIFFICULTY", difficulty=1))
    assert (result["action"], result["difficulty"]) == ("DECREASE_DIFFICULTY", 3)


def test_unreliable_transcript_is_clarified_instead_of_lowering_difficulty() -> None:
    doubtful = turn(**WEAK, needs_review=True)
    result = decide(context(doubtful), proposal("DECREASE_DIFFICULTY", difficulty=1))
    assert (result["action"], result["difficulty"], result["question"]) == ("CLARIFY", 2, CLARIFY_QUESTION)

    asked_already = turn(**{**WEAK, "needs_review": True, "action": "CLARIFY"})
    result = decide(context(asked_already), proposal("DECREASE_DIFFICULTY", difficulty=1))
    assert (result["action"], result["difficulty"]) == ("FOLLOW_UP", 2)


def test_skipping_does_not_lower_difficulty() -> None:
    skipped = turn(skipped=True, status=None, score=None, dimensions={}, answer="")
    assert decide(context(skipped), proposal("DECREASE_DIFFICULTY"))["difficulty"] == 2
    assert decide(context(skipped), None)["difficulty"] >= 1


def test_difficulty_stays_in_the_selected_range() -> None:
    top = context(turn(**STRONG), difficulty=4, difficulty_range=(2, 4))
    assert decide(top, proposal("INCREASE_DIFFICULTY", difficulty=5))["difficulty"] == 4
    bottom = context(turn(**WEAK), difficulty=2, difficulty_range=(2, 4))
    assert decide(bottom, proposal("DECREASE_DIFFICULTY", difficulty=1))["difficulty"] == 2


def test_topic_change_that_stays_on_topic_becomes_a_follow_up() -> None:
    """Observed from a real model: CHANGE_TOPIC with a question on the current topic."""
    result = decide(context(), proposal("CHANGE_TOPIC", topic="overfitting"))
    assert (result["action"], result["topic"]) == ("FOLLOW_UP", "Overfitting")


def test_follow_up_on_another_topic_becomes_a_topic_change() -> None:
    result = decide(context(), proposal("FOLLOW_UP", topic="Model evaluation"))
    assert (result["action"], result["topic"]) == ("CHANGE_TOPIC", "Model evaluation")


def test_unknown_topic_falls_back_to_the_current_one() -> None:
    result = decide(context(), proposal("FOLLOW_UP", topic="Kubernetes networking"))
    assert result["topic"] == "Overfitting"


def test_follow_up_limit_moves_to_the_next_topic() -> None:
    turns = [turn(turn_index=i, question=f"Question {i}", draft_question=f"Draft {i}") for i in range(3)]
    result = decide(context(*turns), proposal("FOLLOW_UP"))
    assert (result["action"], result["topic"]) == ("CHANGE_TOPIC", "Model evaluation")


def test_uncovered_topics_get_the_remaining_time() -> None:
    result = decide(context(remaining_seconds=150), proposal("FOLLOW_UP"))
    assert result["topic"] == "Model evaluation"


@pytest.mark.parametrize("question", ["What is overfitting?", "So, what exactly is overfitting?", "", "   "])
def test_repeated_or_empty_question_is_replaced(question: str) -> None:
    result = decide(context(), proposal("FOLLOW_UP", next_question=question))
    assert result["question"] == "How does regularisation reduce variance?"


def test_repeat_detection_allows_related_questions() -> None:
    asked = ["How does regularisation reduce variance in a linear model?"]
    assert is_repeat("How does regularisation reduce variance for a linear model?", asked)
    assert not is_repeat("How would you choose the regularisation strength?", asked)


def test_early_completion_is_refused_while_topics_are_open() -> None:
    result = decide(context(), proposal("COMPLETE", next_question=""))
    assert result["topic"] == "Model evaluation"


def test_completion_asks_the_closing_question_first() -> None:
    covered = context(
        turn(), turn("Model evaluation", turn_index=2, question="Other", draft_question="Other")
    )
    result = decide(covered, proposal("COMPLETE", next_question=""))
    assert result["stage_kind"] == "conclusion"
    after = decide(context(turn("Conclusion")), None)
    assert after["action"] == Action.COMPLETE


def test_time_limit_overrides_the_planner() -> None:
    nearly_over = context(turn(**STRONG), remaining_seconds=60)
    assert not needs_planner(nearly_over)
    assert decide(nearly_over, proposal("INCREASE_DIFFICULTY"))["stage_kind"] == "conclusion"
    assert decide(context(remaining_seconds=10), proposal("FOLLOW_UP"))["action"] == Action.COMPLETE


def test_introduction_leads_to_the_first_topic_without_a_model_call() -> None:
    ctx = context(turn("Introduction", status=None, score=None, dimensions={}))
    assert not needs_planner(ctx)
    result = decide(ctx, None)
    assert (result["action"], result["topic"]) == ("NEXT_PLANNED", "Overfitting")


def test_planner_outage_continues_with_the_plan() -> None:
    result = decide(context(turn(**STRONG)), None)
    assert (result["action"], result["topic"], result["difficulty"]) == ("NEXT_PLANNED", "Overfitting", 3)


def test_planned_question_never_jumps_more_than_one_level() -> None:
    asked = ["What is overfitting?", "How does regularisation reduce variance?"]
    turns = [turn(turn_index=i, question=q, draft_question=q) for i, q in enumerate(asked)]
    result = decide(context(*turns), None)
    assert result["question"] == "When would early stopping hurt a transformer?"
    assert result["difficulty"] == 3
