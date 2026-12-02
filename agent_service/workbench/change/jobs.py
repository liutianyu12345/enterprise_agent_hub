"""Drive durable LangGraph planning jobs alongside the existing executor."""

import asyncio
import logging

from psycopg import Error
from psycopg_pool import PoolTimeout

from .planner import build_planner, configured_model

logger = logging.getLogger(__name__)


async def process(repository, pending):
    attempts = []

    async def progress(action, message):
        await repository.planning_progress(pending, action, message)

    async def save_attempt(attempt):
        await repository.save_attempt(pending, attempt)
        attempts.append(attempt)

    initial = {"inputs": pending["inputs"], "tenant": pending["tenant"],
               "previous_intent": pending["intent"], "previous_manifest": pending["previous_manifest"],
               "previous_plan": pending["previous_plan"],
               "diagnosis": pending["diagnosis"]}
    try:
        graph = build_planner(repository.read_resource, model=configured_model(), progress=progress,
                              save_attempt=save_attempt)
        state = await graph.ainvoke(initial)
    except asyncio.CancelledError:
        await repository.release_planning(pending)
        raise
    except (Error, PoolTimeout):
        raise
    except Exception as exc:
        logger.warning("Planning for %s stopped (%s)", pending["id"], type(exc).__name__)
        state = {**initial, "source": "unavailable", "brief": {
            "summary": "计划生成未完成。",
            "pending": ["模型或计划校验服务不可用，请核对后重新发起验证。"],
        }, "executable": False}
        if attempts:
            state.update(rounds=attempts, plan=attempts[-1]["plan"], manifest=attempts[-1]["manifest"])
    await repository.finish_planning(pending, state)


async def planning_loop(repository):
    while True:
        try:
            pending = await repository.claim_planning()
            if pending:
                await process(repository, pending)
                continue
        except (Error, PoolTimeout):
            logger.exception("Could not persist plan progress.")
        await asyncio.sleep(0.25)
