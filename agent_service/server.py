"""FastAPI 传输层，负责参数校验、任务生命周期和 SSE 编码。"""

import asyncio
import json
import logging
import os
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StrictBool, StringConstraints
from typing import Annotated

from agent_service.scenarios import ScenarioID

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from agent_service.graph.workflow import hub_graph
from agent_service.workbench.api import lifespan, router as workbench_router

logger = logging.getLogger(__name__)
app = FastAPI(title="Enterprise Agent Hub", version="3.0.0", lifespan=lifespan)
app.include_router(workbench_router)
active_threads: set[str] = set()
ThreadID = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Prompt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class StreamRequest(BaseModel):
    prompt: Prompt
    thread_id: ThreadID | None = None
    scenario: ScenarioID | None = None


class ApproveRequest(BaseModel):
    thread_id: ThreadID
    approved: StrictBool


@app.get("/health")
def health_check():
    return {"status": "ok", "server": "Python Agent Service"}


def sse(payload):
    data = json.dumps(payload, ensure_ascii=False) if isinstance(payload, dict) else payload
    return f"data: {data}\n\n"


def event_payload(thread_id, node, update):
    return {
        "thread_id": thread_id,
        "node": node,
        "status": update.get("status", "PROCESSING"),
        "code": update.get("code", ""),
        "error": update.get("error_message", ""),
        "retry_count": update.get("retry_count", 0),
        "sources": update.get("sources", []),
        "risk_reasons": update.get("risk_reasons", []),
        "output": update.get("final_output", ""),
    }


def task_stream(thread_id, state=None, reject=False):
    config = {"configurable": {"thread_id": thread_id}}

    async def generate():
        try:
            if reject:
                update = {"status": "REJECTED", "final_output": "人工复核驳回，任务已结束。"}
                await hub_graph.aupdate_state(config, update, as_node="report")
                yield sse(event_payload(thread_id, "approval", update))
            else:
                async for event in hub_graph.astream(state, config=config, stream_mode="updates"):
                    for node, update in event.items():
                        if isinstance(update, dict):
                            yield sse(event_payload(thread_id, node, update))
                snapshot = await hub_graph.aget_state(config)
                if snapshot.next == ("approval",):
                    yield sse(event_payload(thread_id, "INTERRUPT", {
                        "status": "WAITING_APPROVAL",
                        "final_output": "请复核变更范围，批准后生成只读评估报告。",
                        "risk_reasons": snapshot.values["risk_reasons"],
                    }))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Agent workflow failed for thread %s", thread_id)
            yield sse(event_payload(thread_id, "ERROR", {
                "status": "FAILED",
                "error_message": "任务处理失败，请重新发起。",
            }))
        finally:
            active_threads.discard(thread_id)
        yield sse("[DONE]")

    return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/stream")
async def stream_task(req: StreamRequest):
    if req.scenario is None and (
        os.getenv("AGENT_MODE") != "model" or not os.getenv("DEEPSEEK_API_KEY", "").strip()
    ):
        raise HTTPException(422, "请选择内置场景，或在 .env 中启用模型模式并配置密钥。")

    thread_id = req.thread_id or uuid4().hex
    config = {"configurable": {"thread_id": thread_id}}
    if thread_id in active_threads or hub_graph.get_state(config).values:
        raise HTTPException(409, "任务 ID 已使用，请为新任务生成新的 ID。")

    active_threads.add(thread_id)
    return task_stream(thread_id, {
        "task": req.prompt,
        "scenario": req.scenario,
        "rag_context": "",
        "sources": [],
        "code": "",
        "error_message": "",
        "retry_count": 0,
        "risk_reasons": [],
        "approved": False,
        "status": "PROCESSING",
        "final_output": "",
    })


@app.post("/approve")
async def approve_task(req: ApproveRequest):
    config = {"configurable": {"thread_id": req.thread_id}}
    if req.thread_id in active_threads:
        raise HTTPException(409, "任务正在处理，请在流结束后重试。")

    snapshot = hub_graph.get_state(config)
    if not snapshot.values:
        raise HTTPException(404, "未找到该任务。")
    if snapshot.next != ("approval",) or snapshot.values["status"] != "WAITING_APPROVAL":
        raise HTTPException(409, "该任务不处于待审批状态。")

    active_threads.add(req.thread_id)
    return task_stream(req.thread_id, reject=not req.approved)
