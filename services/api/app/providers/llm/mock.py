"""Rule-based stand-in for tests and demo mode. Never used when INFERENCE_MODE=live.

It reads `LLMRequest.context` rather than the prompt, and reacts to the candidate's answer,
so the full interview loop (including adaptation) can be exercised without keys or quota.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from typing import Any

from pydantic import BaseModel

from app.providers.llm.base import LLMRequest, LLMResult, TextStream, Usage
from app.schemas.llm import DIMENSIONS

REASONING_WORDS = ("because", "trade-off", "example", "compare", "depends", "however", "therefore")


class MockLLM:
    async def complete_json(self, model: str, request: LLMRequest, schema: type[BaseModel]) -> LLMResult:
        builder = getattr(self, f"_{request.role}")
        output = schema.model_validate(builder(request.context))
        return LLMResult(output.model_dump_json(), Usage(200, 100))

    async def stream_text(self, model: str, request: LLMRequest) -> TextStream:
        context = request.context
        text = str(context["draft_question"])
        if context["action"] == "OPENING":
            text = f"Hello {context['candidate_name']}, thanks for joining. {text}"

        async def deltas() -> AsyncGenerator[str]:
            for word in text.split(" "):
                await asyncio.sleep(0)
                yield word + " "

        return TextStream(deltas=deltas(), usage=Usage(150, 40))

    async def close(self) -> None:
        return None

    def _documents(self, context: dict[str, Any]) -> dict[str, Any]:
        words = [w.strip(".,()") for w in str(context.get("resume_text") or "").split()]
        skills = list(dict.fromkeys(w for w in words if len(w) > 2 and w[0].isupper()))[:8]
        return {
            "skills": skills,
            "projects": [],
            "experience_highlights": [],
            "job_requirements": [],
            "suggested_focus": skills[:3],
        }

    def _plan(self, context: dict[str, Any]) -> dict[str, Any]:
        topics = [
            *context.get("subjects", []),
            "Core fundamentals",
            "Applied problem solving",
            "Design trade-offs",
        ]
        low, high = context["difficulty_range"]
        levels = sorted({low, (low + high) // 2, high})
        count = int(context["assessment_stages"])
        minutes = float(context["duration_minutes"])

        def stage(name: str, kind: str, share: float, questions: list[dict[str, Any]]) -> dict[str, Any]:
            return {
                "name": name,
                "kind": kind,
                "duration_minutes": max(1.0, minutes * share),
                "objective": f"Understand the candidate's grasp of {name.lower()}",
                "knowledge_areas": [f"{name} basics", f"{name} in practice"],
                "evaluation_criteria": ["Explains reasons", "Gives a concrete example"],
                "followup_directions": ["Limits", "Alternatives"],
                "questions": questions,
            }

        prompts = (
            "What are the main ideas behind {}?",
            "How have you applied {} in a real project?",
            "What usually goes wrong with {} at scale, and how would you handle it?",
        )
        assessment = [
            stage(
                topic,
                "assessment",
                0.8 / count,
                [
                    {
                        "text": prompts[i % 3].format(topic.lower()),
                        "difficulty": levels[min(i, len(levels) - 1)],
                    }
                    for i in range(3)
                ],
            )
            for topic in list(dict.fromkeys(topics))[:count]
        ]
        intro = [{"text": "Could you briefly introduce yourself?", "difficulty": 1}]
        outro = [{"text": "Is there anything you would like to add before we finish?", "difficulty": 1}]
        return {
            "initial_difficulty": levels[len(levels) // 2],
            "stages": [
                stage("Introduction", "introduction", 0.1, intro),
                *assessment,
                stage("Conclusion", "conclusion", 0.1, outro),
            ],
        }

    def _evaluator(self, context: dict[str, Any]) -> dict[str, Any]:
        answer = str(context["answer"])
        words = answer.lower().split()
        reasoning = sum(word in answer.lower() for word in REASONING_WORDS)
        if len(words) < 4 or "don't know" in answer.lower():
            status, score = "no_answer", 1
        else:
            status = "answered" if len(words) >= 12 else "partial"
            score = min(5, 2 + (len(words) >= 12) + min(2, reasoning))
        dimension = {
            "applicable": True,
            "score": score,
            "explanation": "Demo score based on answer length and reasoning words.",
            "evidence": " ".join(answer.split()[:8]),
            "gaps": [] if score >= 4 else ["Explain the reasons with an example"],
        }
        return {
            "answer_status": status,
            "summary": "Demo evaluation, not an assessment of the content.",
            **dict.fromkeys(DIMENSIONS, dimension),
        }

    def _planner(self, context: dict[str, Any]) -> dict[str, Any]:
        score = context["score"] or 0
        turns_on_topic = context["turns_on_topic"]
        if turns_on_topic >= 2:
            action = "NEXT_PLANNED"
        elif score >= 4:
            action = "INCREASE_DIFFICULTY"
        elif score <= 2:
            action = "DECREASE_DIFFICULTY"
        else:
            action = "FOLLOW_UP"
        change = {"INCREASE_DIFFICULTY": 1, "DECREASE_DIFFICULTY": -1}.get(action, 0)
        topic = context["next_topic"] if action == "NEXT_PLANNED" else context["topic"]
        subject = str(topic or context["topic"]).lower()
        questions = {
            "INCREASE_DIFFICULTY": f"What breaks first when {subject} has to handle far more load?",
            "DECREASE_DIFFICULTY": f"In simple terms, why does {subject} matter?",
            "FOLLOW_UP": f"Can you walk me through a specific example involving {subject}?",
            "NEXT_PLANNED": "",
        }
        return {
            "action": action if topic else "COMPLETE",
            "topic": topic or context["topic"],
            "difficulty": min(5, max(1, context["difficulty"] + change)),
            "next_question": questions[action],
            "objective": f"Assess {subject}",
            "decision_summary": f"The last answer scored {score} out of 5 in demo mode.",
            "estimated_time_seconds": 90,
        }

    def _report(self, context: dict[str, Any]) -> dict[str, Any]:
        topics = context["topics"]
        return {
            "performance_summary": (
                "This report was produced in demo mode. The scores come from simple rules, "
                "not from an assessment of what you said."
            ),
            "strengths_to_build_on": ["You completed the interview flow"],
            "concepts_to_revise": topics[:3],
            "learning_topics": [{"topic": t, "reason": "Covered in this demo interview"} for t in topics[:3]],
            "practice_questions": [f"Explain a trade-off in {t.lower()}." for t in topics[:4]],
            "topic_feedback": [
                {"topic": t, "strengths": ["Attempted the topic"], "improvements": ["Add a concrete example"]}
                for t in topics
            ],
        }
