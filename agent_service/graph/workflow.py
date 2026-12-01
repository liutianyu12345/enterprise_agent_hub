"""编排校验、有限重试、人工复核与报告生成。"""

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from agent_service.graph import nodes
from agent_service.graph.state import AgentState


def route_after_validation(state: AgentState) -> str:
    if not state["error_message"]:
        return "danger_check"
    return "fallback" if state["retry_count"] >= nodes.MAX_RETRIES else "reflect"


def build_hub_graph():
    workflow = StateGraph(AgentState)
    workflow.add_node("rag", nodes.rag_node)
    workflow.add_node("coder", nodes.coder_node)
    workflow.add_node("validate", nodes.validate_node)
    workflow.add_node("reflect", nodes.reflect_node)
    workflow.add_node("danger_check", nodes.danger_check_node)
    workflow.add_node("approval", nodes.approval_node)
    workflow.add_node("report", nodes.report_node)
    workflow.add_node("fallback", nodes.fallback_node)

    workflow.add_edge(START, "rag")
    workflow.add_edge("rag", "coder")
    workflow.add_conditional_edges(
        "coder", lambda state: "fallback" if state["status"] == "FAILED" else "validate",
        ["fallback", "validate"],
    )
    workflow.add_conditional_edges("validate", route_after_validation, ["danger_check", "fallback", "reflect"])
    workflow.add_edge("reflect", "coder")
    workflow.add_conditional_edges(
        "danger_check", lambda state: "approval" if state["risk_reasons"] else "report",
        ["approval", "report"],
    )
    workflow.add_edge("approval", "report")
    workflow.add_edge("report", END)
    workflow.add_edge("fallback", END)

    return workflow.compile(checkpointer=MemorySaver(), interrupt_before=["approval"])


hub_graph = build_hub_graph()
