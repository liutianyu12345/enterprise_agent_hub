"""Transactional access to workbench tasks, decisions, sessions and events."""

from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from .change.repository import ChangeRepository
from .events import record_event
from .support import notify_buyer

TERMINAL = frozenset({"SUCCEEDED", "REJECTED", "FAILED", "TIMED_OUT", "NEEDS_CONFIRMATION"})
PAGE_SIZE = 30
LEASE_SECONDS = 6
TASK_FIELDS = """
    t.id, t.applicant, t.reviewer, t.template_id, t.template_version, t.template_name,
    t.reason, t.status, t.kind, t.run_count, t.created_at, t.updated_at, t.started_at, t.finished_at
"""


class MissingTask(Exception):
    pass


class Conflict(Exception):
    pass


class Repository(ChangeRepository):
    def __init__(self, pool):
        self.pool = pool

    async def open_session(self, token_hash: bytes, username: str) -> None:
        async with self.pool.connection() as db:
            await db.execute("DELETE FROM workbench_sessions WHERE expires_at <= now()")
            await db.execute("""
                INSERT INTO workbench_sessions (token_hash, username, expires_at)
                VALUES (%s, %s, now() + interval '8 hours')
            """, (token_hash, username))

    async def get_session(self, token_hash: bytes) -> dict | None:
        async with self.pool.connection() as db:
            return await (await db.execute("""
                SELECT s.username, (a.username IS NOT NULL) AS registered
                FROM workbench_sessions s LEFT JOIN workbench_applicants a ON a.username = s.username
                WHERE s.token_hash = %s AND s.expires_at > now()
            """, (token_hash,))).fetchone()

    async def create_applicant(self, username: str, salt: bytes, password_hash: bytes) -> bool:
        async with self.pool.connection() as db:
            cursor = await db.execute("""
                INSERT INTO workbench_applicants (username, password_salt, password_hash)
                VALUES (%s, %s, %s) ON CONFLICT (username) DO NOTHING
            """, (username, salt, password_hash))
            return cursor.rowcount == 1

    async def applicant_credentials(self, username: str) -> dict | None:
        async with self.pool.connection() as db:
            return await (await db.execute("""
                SELECT password_salt, password_hash FROM workbench_applicants WHERE username = %s
            """, (username,))).fetchone()

    async def close_session(self, token_hash: bytes):
        async with self.pool.connection() as db:
            await db.execute("DELETE FROM workbench_sessions WHERE token_hash = %s", (token_hash,))

    async def submit(self, applicant, reviewer, key, template_id, version, name, parameters, reason, preflight):
        async with self.pool.connection() as db:
            created = await (await db.execute("""
                INSERT INTO workbench_tasks (
                    id, applicant, reviewer, submission_key, template_id, template_version,
                    template_name, parameters, reason, preflight, status
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'PENDING_APPROVAL')
                ON CONFLICT (applicant, submission_key) DO NOTHING
                RETURNING id, status
            """, (uuid4(), applicant, reviewer, key, template_id, version, name,
                  Jsonb(parameters), reason, Jsonb(preflight)))).fetchone()
            if created:
                await record_event(db, created["id"], applicant, "SUBMITTED", "PENDING_APPROVAL",
                                   "申请已提交，模板参数校验通过。")
                return created, True

            existing = await (await db.execute("""
                SELECT id, status, template_id, template_version, parameters, reason FROM workbench_tasks
                WHERE applicant = %s AND submission_key = %s
            """, (applicant, key))).fetchone()
            if (existing["template_id"], existing["template_version"], existing["parameters"], existing["reason"]) != (
                template_id, version, parameters, reason
            ):
                raise Conflict("同一提交编号已用于不同申请。")
            return {"id": existing["id"], "status": existing["status"]}, False

    async def decide(self, task_id: UUID, reviewer: str, approved: bool, comment: str, timeout: int,
                     version=None, digest=None, returned=False):
        async with self.pool.connection() as db:
            task = await (await db.execute("""
                SELECT status, kind FROM workbench_tasks WHERE id = %s AND reviewer = %s FOR UPDATE
            """, (task_id, reviewer))).fetchone()
            if task is None:
                raise MissingTask
            if task["status"] not in {"PENDING_APPROVAL", "NEEDS_REVIEW"}:
                raise Conflict("这条申请已处理，请查看审批记录。")
            if task["kind"] == "change":
                selected = await self.version_for_review(db, task_id)
                if not selected or (selected["version"], selected["digest"]) != (version, digest):
                    raise Conflict("审批须匹配当前计划版本和摘要。")
                if approved and (task["status"] != "PENDING_APPROVAL" or not selected["executable"]):
                    raise Conflict("当前计划被阻断，须修订并重新校验。")
                if approved:
                    timeout = selected["material"]["plan"]["timeout_seconds"]
            elif version is not None or digest is not None or returned:
                raise Conflict("退款工单仅支持批准或驳回。" if task["kind"] == "refund" else "手动模板使用原审批流程。")

            status = "QUEUED" if approved else ("RETURNED" if returned else "REJECTED")
            decision = "approve" if approved else ("return" if returned else "reject")
            await db.execute("""
                INSERT INTO workbench_reviews (task_id, reviewer, approved, comment, version, plan_digest, decision)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (task_id, reviewer, approved, comment, version or 0, digest, decision))
            await db.execute("""
                UPDATE workbench_tasks
                SET status = %s, updated_at = clock_timestamp(),
                    deadline_at = CASE WHEN %s THEN clock_timestamp() + %s * interval '1 second' END,
                    finished_at = CASE WHEN %s THEN clock_timestamp() END
                WHERE id = %s
            """, (status, approved, timeout, status == "REJECTED", task_id))
            action = "APPROVED" if approved else status
            message = f"计划 v{version} · {comment}" if version else comment
            await record_event(db, task_id, reviewer, action, status, message)
            if task["kind"] == "refund":
                await notify_buyer(db, task_id, "的退款已获客服批准，正在等待执行核对。" if approved
                                   else f"的退款申请已被客服驳回。审核说明：{comment}")
            return {"id": task_id, "status": status}

    async def list_tasks(self, username: str, scope: str, offset: int, kind: str | None = None) -> list[dict]:
        condition = {
            "mine": "t.applicant = %s",
            "inbox": "t.reviewer = %s AND t.status IN ('PENDING_APPROVAL', 'NEEDS_REVIEW')",
            "reviewed": """t.reviewer = %s AND t.status NOT IN ('PENDING_APPROVAL', 'NEEDS_REVIEW')
                        AND EXISTS (SELECT 1 FROM workbench_reviews done WHERE done.task_id = t.id)""",
        }[scope]
        parameters = (username,)
        if kind is not None:
            condition += " AND t.kind = %s"
            parameters += (kind,)
        async with self.pool.connection() as db:
            return await (await db.execute(f"""
                SELECT {TASK_FIELDS} FROM workbench_tasks t
                WHERE {condition}
                ORDER BY t.created_at DESC, t.id DESC LIMIT %s OFFSET %s
            """, (*parameters, PAGE_SIZE + 1, offset))).fetchall()

    async def detail(self, task_id: UUID, username: str) -> dict | None:
        async with self.pool.connection() as db:
            return await (await db.execute(f"""
                SELECT {TASK_FIELDS}, t.parameters, t.preflight, t.result, to_jsonb(r) AS review,
                    CASE WHEN c.task_id IS NOT NULL THEN jsonb_build_object(
                        'inputs', c.inputs, 'intent', c.intent, 'questions', c.questions,
                        'current_version', c.current_version, 'diagnosis', c.diagnosis,
                        'execution', to_jsonb(x),
                        'reconciliations', COALESCE((SELECT jsonb_agg(to_jsonb(rc) - 'task_id' ORDER BY rc.id DESC)
                             FROM workbench_change_reconciliations rc WHERE rc.task_id = t.id), '[]'::jsonb),
                        'versions', COALESCE((SELECT jsonb_agg(to_jsonb(v) - 'task_id' ORDER BY v.version DESC)
                             FROM workbench_plan_versions v WHERE v.task_id = t.id), '[]'::jsonb),
                        'reviews', COALESCE((SELECT jsonb_agg(to_jsonb(pr) - 'task_id' ORDER BY pr.version DESC)
                             FROM workbench_reviews pr WHERE pr.task_id = t.id), '[]'::jsonb)
                    ) END AS change,
                    CASE WHEN f.id IS NOT NULL THEN jsonb_build_object(
                        'order_id', f.order_id, 'title', o.title, 'amount_cents', f.amount_cents,
                        'policy_version', f.policy_version, 'evidence', f.evidence
                    ) END AS refund,
                    COALESCE((
                        SELECT jsonb_agg(to_jsonb(e) ORDER BY e.id)
                        FROM workbench_events e WHERE e.task_id = t.id
                    ), '[]'::jsonb) AS events
                FROM workbench_tasks t LEFT JOIN workbench_changes c ON c.task_id = t.id
                LEFT JOIN workbench_reviews r ON r.task_id = t.id AND r.version = COALESCE(c.current_version, 0)
                LEFT JOIN workbench_change_executions x ON x.task_id = t.id
                LEFT JOIN workbench_support_refunds f ON f.id = t.id
                LEFT JOIN workbench_support_orders o ON o.buyer = f.buyer AND o.id = f.order_id
                WHERE t.id = %s AND (t.applicant = %s OR t.reviewer = %s)
            """, (task_id, username, username))).fetchone()

    async def events_after(self, task_id: UUID, username: str, cursor: int) -> dict | None:
        async with self.pool.connection() as db:
            return await (await db.execute("""
                SELECT t.status, COALESCE((
                    SELECT jsonb_agg(to_jsonb(e) ORDER BY e.id)
                    FROM workbench_events e WHERE e.task_id = t.id AND e.id > %s
                ), '[]'::jsonb) AS events
                FROM workbench_tasks t WHERE t.id = %s AND (t.applicant = %s OR t.reviewer = %s)
            """, (cursor, task_id, username, username))).fetchone()

    async def claim(self) -> dict | None:
        token = uuid4()
        async with self.pool.connection() as db:
            job = await (await db.execute("""
                WITH next_job AS (
                    SELECT id FROM workbench_tasks
                    WHERE status = 'QUEUED' AND run_count = 0 AND deadline_at > clock_timestamp()
                    ORDER BY updated_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
                )
                UPDATE workbench_tasks t
                SET status = 'RUNNING', worker_token = %s,
                    lease_until = clock_timestamp() + %s * interval '1 second',
                    started_at = clock_timestamp(), updated_at = clock_timestamp(), run_count = 1
                FROM next_job WHERE t.id = next_job.id
                RETURNING t.id, t.worker_token, t.template_id, t.template_version, t.parameters, t.kind, t.tenant
            """, (token, LEASE_SECONDS))).fetchone()
            if job:
                if job["kind"] == "change" and not await self.register_execution(db, job):
                    await db.execute("""
                        UPDATE workbench_tasks SET status = 'FAILED', worker_token = NULL, lease_until = NULL,
                            updated_at = clock_timestamp(), finished_at = clock_timestamp() WHERE id = %s
                    """, (job["id"],))
                    await record_event(db, job["id"], "system", "FAILED", "FAILED", "未找到唯一的执行版本。")
                    return None
                await record_event(db, job["id"], "system", "STARTED", "RUNNING", "执行器已领取任务。")
            return job

    async def advance(self, job, status, message, result=None) -> bool:
        task_id = job["id"]
        async with self.pool.connection() as db:
            task = await (await db.execute("""
                SELECT deadline_at <= clock_timestamp() AS overdue FROM workbench_tasks
                WHERE id = %s AND status = 'RUNNING' AND worker_token = %s AND lease_until > clock_timestamp()
                FOR UPDATE
            """, (task_id, job["worker_token"]))).fetchone()
            if not task:
                return False

            if task["overdue"]:
                status, message, result = "TIMED_OUT", "由于超过执行时限，任务已终止。", None
            running = status == "RUNNING"
            await db.execute("""
                UPDATE workbench_tasks SET status = %s, updated_at = clock_timestamp(),
                    lease_until = CASE WHEN %s THEN clock_timestamp() + %s * interval '1 second' END,
                    worker_token = CASE WHEN %s THEN worker_token END,
                    result = %s, finished_at = CASE WHEN NOT %s THEN clock_timestamp() END
                WHERE id = %s
            """, (status, running, LEASE_SECONDS, running, Jsonb(result) if result is not None else None,
                  running, task_id))
            if not running and job["kind"] == "change":
                await self.finish_execution(db, task_id, status, result=result)
            await record_event(db, task_id, "system", "PROGRESS" if running else status, status, message)
            return running

    async def expire_jobs(self) -> None:
        async with self.pool.connection() as db:
            expired = await (await db.execute("""
                SELECT id, status, kind FROM workbench_tasks
                WHERE (status = 'QUEUED' AND deadline_at <= clock_timestamp())
                   OR (status = 'RUNNING' AND lease_until <= clock_timestamp())
                ORDER BY updated_at LIMIT 50 FOR UPDATE SKIP LOCKED
            """)).fetchall()
            for task in expired:
                unfinished = task["status"] == "RUNNING"
                status = "NEEDS_CONFIRMATION" if unfinished else "TIMED_OUT"
                message = ("执行器已中断，结果未知，请联系值班人员确认。"
                           if unfinished else "任务在排队期间超过执行时限。")
                await db.execute("""
                    UPDATE workbench_tasks SET status = %s, worker_token = NULL, lease_until = NULL,
                        updated_at = clock_timestamp(), finished_at = clock_timestamp()
                    WHERE id = %s
                """, (status, task["id"]))
                if unfinished and task["kind"] == "change":
                    await self.finish_execution(db, task["id"], status)
                await record_event(db, task["id"], "system", status, status, message)
                if task["kind"] == "refund":
                    await notify_buyer(db, task["id"], "的退款执行中断，请等待客服核对。" if unfinished
                                       else "的退款排队超时，请等待客服核对。")
