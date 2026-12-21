"""Wires the interview graph.

analyze_profile -> analyze_documents -> generate_plan -> await_start
  -> generate_question -> synthesize_speech -> await_answer
  -> finalize_transcript -> evaluate_answer -> decide_next
  -> follow_up | increase_difficulty | decrease_difficulty | change_topic
     | next_planned | clarify -> generate_question
  -> final_evaluation -> generate_report
"""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.graph.nodes import InterviewNodes
from app.graph.state import InterviewState
from app.schemas.enums import Action

ACTION_NODES: dict[Action, str] = {
    action: action.value.lower() for action in Action if action is not Action.COMPLETE
}


def route_after_answer(state: InterviewState) -> str:
    return "final_evaluation" if state["answer"]["end_requested"] else "finalize_transcript"


def route_decision(state: InterviewState) -> str:
    action = Action(state["decision"]["action"])
    return "final_evaluation" if action is Action.COMPLETE else ACTION_NODES[action]


def build_graph(nodes: InterviewNodes, checkpointer: BaseCheckpointSaver[Any]) -> CompiledStateGraph:
    graph = StateGraph(InterviewState)
    steps = [
        "analyze_profile",
        "analyze_documents",
        "generate_plan",
        "await_start",
        "generate_question",
        "synthesize_speech",
        "await_answer",
        "finalize_transcript",
        "evaluate_answer",
        "decide_next",
        "final_evaluation",
        "generate_report",
    ]
    for name in steps:
        graph.add_node(name, getattr(nodes, name))
    for name in ACTION_NODES.values():
        graph.add_node(name, nodes.advance)
        graph.add_edge(name, "generate_question")

    graph.add_edge(START, "analyze_profile")
    graph.add_edge("analyze_profile", "analyze_documents")
    graph.add_edge("analyze_documents", "generate_plan")
    graph.add_edge("generate_plan", "await_start")
    graph.add_edge("await_start", "generate_question")
    graph.add_edge("generate_question", "synthesize_speech")
    graph.add_edge("synthesize_speech", "await_answer")
    graph.add_conditional_edges(
        "await_answer", route_after_answer, ["finalize_transcript", "final_evaluation"]
    )
    graph.add_edge("finalize_transcript", "evaluate_answer")
    graph.add_edge("evaluate_answer", "decide_next")
    graph.add_conditional_edges("decide_next", route_decision, [*ACTION_NODES.values(), "final_evaluation"])
    graph.add_edge("final_evaluation", "generate_report")
    graph.add_edge("generate_report", END)
    return graph.compile(checkpointer=checkpointer)
