"""Run approved tasks once using durable claims and observable progress."""

import asyncio
import logging

from psycopg import Error
from psycopg_pool import PoolTimeout

from agent_service.workbench.refunds import run_refund
from agent_service.workbench.templates import execute

logger = logging.getLogger(__name__)


async def run_job(repository, job, step_seconds):
    if job["kind"] == "refund":
        await asyncio.sleep(step_seconds)
        await run_refund(repository.pool, job)
        return

    if job["kind"] == "change":
        await asyncio.sleep(step_seconds)
        if await repository.advance(job, "RUNNING", "重新核对获批版本、环境、租户和执行权限。"):
            await asyncio.sleep(step_seconds)
            await repository.run_change(job)
        return

    await asyncio.sleep(step_seconds)
    if not await repository.advance(job, "RUNNING", "已读取选定的测试环境样本。"):
        return
    await asyncio.sleep(step_seconds)
    if not await repository.advance(job, "RUNNING", "已加载检查规则，开始核对样本。"):
        return
    # Yield again so both views can observe progress before the result is committed.
    await asyncio.sleep(step_seconds)
    if not await repository.advance(job, "RUNNING", "正在汇总检查结果。"):
        return

    try:
        result = execute(job["template_id"], job["template_version"], job["parameters"])
    except (KeyError, ValueError):
        logger.exception("Could not run template for task %s", job["id"])
        await repository.advance(job, "FAILED", "无法执行该版本的检查模板。")
        return

    status = "SUCCEEDED" if result["passed"] else "FAILED"
    message = "全部检查项通过。" if result["passed"] else "检查已结束，存在未通过的项目。"
    await repository.advance(job, status, message, result)


async def worker_loop(repository, step_seconds):
    while True:
        try:
            await repository.expire_jobs()
            job = await repository.claim()
            if job:
                await run_job(repository, job, step_seconds)
                continue
        except (Error, PoolTimeout):
            logger.exception("Workbench worker could not reach PostgreSQL.")
        await asyncio.sleep(0.25)
