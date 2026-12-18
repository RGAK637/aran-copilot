"""LangGraph StateGraph compilation for the supervisor + 4 specialist agents."""

from langgraph.graph import END, START, StateGraph

from app.copilot.agents import (
    CopilotRuntime,
    make_dispute_node,
    make_fraud_to_dispute_sync_node,
    make_fraud_triage_node,
    make_merchant_risk_node,
    make_rbac_and_input_guard_node,
    make_refuse_and_audit_node,
    make_ring_investigation_node,
    make_supervisor_node,
    make_synthesize_node,
    make_validate_citations_node,
    should_sync_fraud_to_dispute,
)
from app.copilot.models import CopilotState


def _route_after_guard(state: CopilotState) -> str:
    if state.get("refused"):
        return "refuse_and_audit"
    return "supervisor"


def _route_from_supervisor(state: CopilotState) -> str:
    next_agent = str(state.get("next_agent", "synthesize"))
    if next_agent in {"fraud_triage", "ring_investigation", "dispute", "merchant_risk"}:
        return next_agent
    return "synthesize"


def _route_after_fraud_sync(state: CopilotState) -> str:
    sync_ev = state.get("dispute_sync_event") or {}
    if isinstance(sync_ev, dict) and sync_ev.get("triggered"):
        return "dispute"
    return "supervisor"


def build_copilot_graph(runtime: CopilotRuntime):
    """Compile the case-scoped LangGraph orchestration graph for a verified turn."""
    builder = StateGraph(CopilotState)

    builder.add_node("rbac_and_input_guard", make_rbac_and_input_guard_node(runtime))
    builder.add_node("refuse_and_audit", make_refuse_and_audit_node(runtime))
    builder.add_node("supervisor", make_supervisor_node(runtime))
    builder.add_node("fraud_triage", make_fraud_triage_node(runtime))
    builder.add_node("fraud_to_dispute_sync", make_fraud_to_dispute_sync_node(runtime))
    builder.add_node("ring_investigation", make_ring_investigation_node(runtime))
    builder.add_node("dispute", make_dispute_node(runtime))
    builder.add_node("merchant_risk", make_merchant_risk_node(runtime))
    builder.add_node("synthesize", make_synthesize_node(runtime))
    builder.add_node("validate_citations", make_validate_citations_node(runtime))

    builder.add_edge(START, "rbac_and_input_guard")
    builder.add_conditional_edges(
        "rbac_and_input_guard",
        _route_after_guard,
        {
            "refuse_and_audit": "refuse_and_audit",
            "supervisor": "supervisor",
        },
    )
    builder.add_edge("refuse_and_audit", END)

    builder.add_conditional_edges(
        "supervisor",
        _route_from_supervisor,
        {
            "fraud_triage": "fraud_triage",
            "ring_investigation": "ring_investigation",
            "dispute": "dispute",
            "merchant_risk": "merchant_risk",
            "synthesize": "synthesize",
        },
    )

    builder.add_conditional_edges(
        "fraud_triage",
        should_sync_fraud_to_dispute,
        {
            "fraud_to_dispute_sync": "fraud_to_dispute_sync",
            "supervisor": "supervisor",
        },
    )
    builder.add_conditional_edges(
        "fraud_to_dispute_sync",
        _route_after_fraud_sync,
        {
            "dispute": "dispute",
            "supervisor": "supervisor",
        },
    )

    builder.add_edge("ring_investigation", "supervisor")
    builder.add_edge("dispute", "supervisor")
    builder.add_edge("merchant_risk", "supervisor")
    builder.add_edge("synthesize", "validate_citations")
    builder.add_edge("validate_citations", END)

    return builder.compile()
