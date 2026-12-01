"""LangGraph 节点共享的任务状态。"""

from typing import TypedDict

from agent_service.scenarios import ScenarioID


class Source(TypedDict):
    id: str
    title: str


class AgentState(TypedDict):
    task: str
    scenario: ScenarioID | None
    rag_context: str
    sources: list[Source]
    code: str
    error_message: str
    retry_count: int
    risk_reasons: list[str]
    approved: bool
    status: str
    final_output: str
