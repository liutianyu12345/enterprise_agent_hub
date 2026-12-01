"""检索业务规约、准备脚本预览、检查风险并生成分析报告。"""

import os
import re

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from agent_service.graph.state import AgentState
from agent_service.rag.hybrid_retriever import HybridRetriever
from agent_service.rag.reranker import DocumentReranker
from agent_service.scenarios import REPORTS, SCRIPT_PREVIEWS

MAX_RETRIES = 3
retriever = HybridRetriever()
reranker = DocumentReranker()

RISK_PATTERNS = (
    (r"批量.{0,12}(关单|关闭.{0,8}订单)|\b(close|cancel)\b.{0,25}\borders?\b",
     "请求涉及关闭订单，需要人工复核变更范围。"),
    (r"(删除|清空|清理).{0,16}(库|表|文件|目录|订单|数据|日志)|删(库|表)|"
     r"\b(delete|drop|rmdir|remove)\b",
     "请求涉及数据或文件删除，需要人工复核。"),
    (r"关机|重启|格式化|\b(shutdown|reboot|kill|format)\b",
     "请求涉及主机或进程变更，需要人工复核。"),
)
CODE_RISK = re.compile(
    r"\b(shutil\.rmtree|os\.(rmdir|removedirs))\s*\(|\brm\s+-rf\b|"
    r"\b(drop\s+(table|database|schema)|delete\s+from|shutdown|reboot|mkfs)\b",
    re.IGNORECASE,
)


def rag_node(state: AgentState) -> dict:
    query = state["task"]
    candidates = retriever.retrieve(query, top_k=4)
    docs = reranker.rerank(query, candidates, top_n=2)
    return {
        "rag_context": "\n".join(f"{doc['title']}：{doc['text']}" for doc in docs),
        "sources": [{"id": doc["id"], "title": doc["title"]} for doc in docs],
    }


def coder_node(state: AgentState) -> dict:
    scenario = state["scenario"]
    if scenario:
        code = SCRIPT_PREVIEWS[scenario]
        if scenario == "payment_incidents" and state["retry_count"] == 0:
            code = code.replace(".most_common():", ".most_common()")
        return {"code": code}

    try:
        llm = ChatOpenAI(
            model=os.getenv("MODEL_NAME", "deepseek-chat"),
            api_key=os.getenv("DEEPSEEK_API_KEY"),
            base_url=os.getenv("BASE_URL", "https://api.deepseek.com"),
            temperature=0.2,
            timeout=20,
            max_retries=0,
        )
        prompt = f"业务需求：{state['task']}\n参考规约：\n{state['rag_context']}"
        if state["error_message"]:
            prompt += f"\n上次校验：{state['error_message']}\n脚本：\n{state['code']}"
        response = llm.invoke([
            SystemMessage(content="为运营人员生成可审阅的 Python 脚本草案。优先提供只读分析。仅输出 Python 代码。"),
            HumanMessage(content=prompt),
        ])
        code = response.content if isinstance(response.content, str) else ""
        code = re.sub(r"\A```(?:python|py)?\s*\n|\n```\s*\Z", "", code.strip(), flags=re.I)
        return {"code": code}
    except Exception:
        return {"code": "", "error_message": "模型调用失败，请检查模型配置与连接后重试。", "status": "FAILED"}


def validate_node(state: AgentState) -> dict:
    code = state["code"]
    if not code.strip() or len(code) > 24000:
        return {"error_message": "脚本为空或超出 24,000 字符限制。"}
    try:
        compile(code, "<script-preview>", "exec", dont_inherit=True)
    except (SyntaxError, ValueError) as exc:
        return {"error_message": f"Python 校验失败，第 {getattr(exc, 'lineno', None) or '?'} 行：{getattr(exc, 'msg', str(exc))}"}
    return {"error_message": ""}


def reflect_node(state: AgentState) -> dict:
    return {"retry_count": state["retry_count"] + 1}


def danger_check_node(state: AgentState) -> dict:
    reasons = [reason for pattern, reason in RISK_PATTERNS if re.search(pattern, state["task"], re.I)]
    if state["scenario"] == "order_close" and not any("关闭订单" in reason for reason in reasons):
        reasons.append("批量关单评估需要人工确认影响范围。")
    if CODE_RISK.search(state["code"]):
        reasons.append("脚本预览命中变更操作规则。")
    return {"risk_reasons": reasons, "status": "WAITING_APPROVAL" if reasons else "PROCESSING"}


def approval_node(state: AgentState) -> dict:
    return {"approved": True, "status": "PROCESSING", "final_output": "审批通过，开始生成评估报告。"}


def report_node(state: AgentState) -> dict:
    scenario = state["scenario"]
    if scenario:
        report = REPORTS[scenario]()
    else:
        report = "脚本草案已生成并通过 Python 静态校验，可交给运营或研发审阅。"
    prefix = "人工复核：已批准。\n" if state["approved"] else ""
    return {"status": "COMPLETED", "final_output": prefix + report}


def fallback_node(state: AgentState) -> dict:
    return {
        "status": "FAILED",
        "final_output": f"无法生成有效的脚本草案。最后错误：{state['error_message']}",
    }
