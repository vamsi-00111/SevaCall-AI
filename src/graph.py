from typing import Literal

from langgraph.graph import END, START, StateGraph

from src.agents import (
    calling_agent,
    decision_agent,
    detail_agent,
    human_handoff_node,
    persist_session_node,
)
from config import settings  # Exports LANGSMITH_* env vars on import
from src.state import AgentState


def _route_after_calling(
    state: AgentState,
) -> Literal["detail_agent", "decision_agent", "human_handoff"]:
    step = state.get("next_step", "human_handoff")
    if step in ("detail_agent", "decision_agent", "human_handoff"):
        return step
    return "human_handoff"


def _route_after_detail(
    state: AgentState,
) -> Literal["decision_agent", "human_handoff"]:
    step = state.get("next_step", "human_handoff")
    if step in ("decision_agent", "human_handoff"):
        return step
    return "human_handoff"


def _route_after_decision(
    state: AgentState,
) -> Literal["persist_session", "human_handoff"]:
    step = state.get("next_step", "persist_session")
    if step in ("persist_session", "human_handoff"):
        return step
    return "persist_session"


def build_graph():
    """Compile the FixFlow multi-agent StateGraph with conditional routing."""
    workflow = StateGraph(AgentState)

    # Register nodes
    workflow.add_node("calling_agent", calling_agent)
    workflow.add_node("detail_agent", detail_agent)
    workflow.add_node("decision_agent", decision_agent)
    workflow.add_node("human_handoff", human_handoff_node)
    workflow.add_node("persist_session", persist_session_node)

    # Entry point
    workflow.add_edge(START, "calling_agent")

    # Conditional edges matching `next_step` set in src/agents.py
    workflow.add_conditional_edges(
        "calling_agent",
        _route_after_calling,
        {
            "detail_agent": "detail_agent",
            "decision_agent": "decision_agent",
            "human_handoff": "human_handoff",
        },
    )

    workflow.add_conditional_edges(
        "detail_agent",
        _route_after_detail,
        {
            "decision_agent": "decision_agent",
            "human_handoff": "human_handoff",
        },
    )

    workflow.add_conditional_edges(
        "decision_agent",
        _route_after_decision,
        {
            "persist_session": "persist_session",
            "human_handoff": "human_handoff",
        },
    )

    # Terminal edges
    workflow.add_edge("human_handoff", END)
    workflow.add_edge("persist_session", END)

    return workflow.compile()


graph = build_graph()


def run_call_flow(initial_state: AgentState, run_name: str = "fixflow-call") -> AgentState:
    """Invoke the compiled graph with LangSmith run name, tags, and metadata."""
    config = {
        "run_name": run_name,
        "tags": [settings.LANGSMITH_PROJECT, "fixflow"],
        "metadata": {
            "session_id": initial_state.get("session_id"),
            "visit_id": initial_state.get("visit_id"),
            "customer_name": initial_state.get("customer_name"),
            "dtmf_key": initial_state.get("dtmf_key"),
        },
    }
    return graph.invoke(initial_state, config=config)


if __name__ == "__main__":
    # Print the Mermaid diagram string so you can paste it into docs/flow_diagram.md
    print(graph.get_graph().draw_mermaid())