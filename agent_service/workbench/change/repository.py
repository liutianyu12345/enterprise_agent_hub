"""Persistence for change intake, version creation and registered operations."""

from datetime import datetime, timezone
from uuid import uuid4

from psycopg.types.json import Jsonb
from pydantic import ValidationError

from ..events import record_event
from .planner import Intent
from .policy import TENANT, authorized, fingerprint, render


class ChangeConflict(Exception):
    pass


class ChangeMissing(Exception):
    pass


async def _scale(db, task, plan, resource):
    if plan.replicas > resource["replica_quota"]:
        return {"outcome": "配额不足。", "quota": resource["replica_quota"]}, "FAILED"
    await db.execute("""
        UPDATE workbench_test_resources SET replicas = %s, revision = revision + 1, updated_at = clock_timestamp()
        WHERE tenant = %s AND environment = %s AND service = %s
    """, (plan.replicas, task["tenant"], plan.environment, plan.service))
    return {"before": resource["replicas"], "after": plan.replicas, "outcome": "已更新本地测试资源。"}, "SUCCEEDED"


async def _inspect(db, task, plan, resource):
    return {"replicas": resource["replicas"], "monitoring": resource["monitoring"], "events": resource["events"],
            "outcome": "已读取本地测试资源。"}, "SUCCEEDED"


HANDLERS = {"scale": _scale, "inspect": _inspect}


class ChangeRepository:
    """Used by the existing workbench repository and its transaction boundaries."""

    async def create_change(self, applicant, key, prompt, diagnostic_id=None):
        async with self.pool.connection() as db:
            diagnosis = None
            if diagnostic_id is not None:
                diagnosis = await (await db.execute("""
                    SELECT id::text, prompt, report FROM workbench_diagnostics
                    WHERE id = %s AND tenant = %s AND applicant = %s
                """, (diagnostic_id, TENANT, applicant))).fetchone()
                if not diagnosis:
                    raise ChangeMissing
                if not diagnosis["report"]["promotable"]:
                    raise ChangeConflict("诊断证据不足，无法转成计划。")
                prompt = "核验测试环境订单服务配置与调度记录"

            task = await (await db.execute("""
                INSERT INTO workbench_tasks (
                    id, applicant, reviewer, submission_key, template_id, template_version,
                    template_name, parameters, reason, preflight, kind, tenant, status
                ) VALUES (%s, %s, 'approver', %s, 'agent_change', 1, 'Agent 变更计划',
                          '{}'::jsonb, %s, %s, 'change', %s, 'VALIDATING')
                ON CONFLICT (applicant, submission_key) DO NOTHING RETURNING id, status
            """, (uuid4(), applicant, key, prompt, Jsonb({
                "checks": [{"label": "变更来源", "detail": "诊断证据" if diagnosis else "自然语言申请"}],
                "parameters": {}, "risk": "执行须绑定已经预演并批准的计划版本。",
                "expected": "按计划执行登记操作。",
            }), TENANT))).fetchone()
            if not task:
                existing = await (await db.execute("""
                    SELECT t.id, t.status, t.kind, t.reason, c.diagnosis->>'id' AS diagnostic_id
                    FROM workbench_tasks t LEFT JOIN workbench_changes c ON c.task_id = t.id
                    WHERE t.applicant = %s AND t.submission_key = %s
                """, (applicant, key))).fetchone()
                if (existing["kind"], existing["reason"], existing["diagnostic_id"]) != (
                    "change", prompt, str(diagnostic_id) if diagnostic_id else None
                ):
                    raise ChangeConflict("同一提交编号已用于其他申请。")
                return {"id": existing["id"], "status": existing["status"]}, False
            await db.execute("""
                INSERT INTO workbench_changes (task_id, inputs, requested_by, diagnosis)
                VALUES (%s, %s, %s, %s)
            """, (task["id"], Jsonb([prompt]), applicant, Jsonb(diagnosis) if diagnosis else None))
            await record_event(db, task["id"], applicant, "AGENT_SUBMITTED", "VALIDATING", prompt)
            return task, True

    async def revise_change(self, task_id, username, text, version, digest):
        async with self.pool.connection() as db:
            snapshot = await (await db.execute("""
                SELECT t.status, t.applicant, c.inputs, c.current_version, v.digest
                FROM workbench_tasks t JOIN workbench_changes c ON c.task_id = t.id
                LEFT JOIN workbench_plan_versions v ON v.task_id = c.task_id AND v.version = c.current_version
                WHERE t.id = %s AND t.tenant = %s AND (t.applicant = %s OR t.reviewer = %s)
                FOR UPDATE OF t
            """, (task_id, TENANT, username, username))).fetchone()
            if not snapshot:
                raise ChangeMissing
            if snapshot["status"] not in {"CLARIFICATION", "PENDING_APPROVAL", "NEEDS_REVIEW", "RETURNED"}:
                raise ChangeConflict("当前状态不接受修改。")
            if snapshot["status"] == "CLARIFICATION" and snapshot["applicant"] != username:
                raise ChangeConflict("请由申请人补充澄清信息。")
            if (snapshot["current_version"], snapshot["digest"]) != (version, digest):
                raise ChangeConflict("计划版本已变化，请刷新后再提交。")
            if len(snapshot["inputs"]) >= 30:
                raise ChangeConflict("已达到单个申请的澄清与修订上限。")
            await db.execute("""
                UPDATE workbench_changes SET inputs = %s, questions = '[]'::jsonb, requested_by = %s,
                    planning_token = NULL, planning_until = NULL WHERE task_id = %s
            """, (Jsonb([*snapshot["inputs"], text]), username, task_id))
            await db.execute("""
                UPDATE workbench_tasks SET status = 'VALIDATING', updated_at = clock_timestamp() WHERE id = %s
            """, (task_id,))
            await record_event(db, task_id, username, "REVISION_REQUESTED", "VALIDATING", text)
            return {"id": task_id, "status": "VALIDATING"}

    async def version_for_review(self, db, task_id):
        return await (await db.execute("""
            SELECT v.version, v.digest, v.executable, v.material
            FROM workbench_changes c
            JOIN workbench_plan_versions v ON v.task_id = c.task_id AND v.version = c.current_version
            WHERE c.task_id = %s
        """, (task_id,))).fetchone()

    async def claim_planning(self):
        async with self.pool.connection() as db:
            pending = await (await db.execute("""
                SELECT t.id, t.tenant, c.inputs, c.intent, c.current_version, c.diagnosis, c.requested_by,
                    COALESCE(v.material->>'manifest', '') AS previous_manifest, v.material->'plan' AS previous_plan
                FROM workbench_tasks t JOIN workbench_changes c ON c.task_id = t.id
                LEFT JOIN workbench_plan_versions v ON v.task_id = c.task_id AND v.version = c.current_version
                WHERE t.status = 'VALIDATING' AND (c.planning_until IS NULL OR c.planning_until <= clock_timestamp())
                ORDER BY t.updated_at, t.id LIMIT 1 FOR UPDATE OF t SKIP LOCKED
            """)).fetchone()
            if not pending:
                return None
            pending["token"] = uuid4()
            await db.execute("""
                UPDATE workbench_changes SET planning_token = %s, planning_until = clock_timestamp() + interval '40 seconds'
                WHERE task_id = %s
            """, (pending["token"], pending["id"]))
            await record_event(db, pending["id"], "system", "PLANNING", "VALIDATING", "LangGraph 已开始编排本轮计划。")
            return pending

    async def planning_progress(self, pending, action, message):
        async with self.pool.connection() as db:
            changed = await db.execute("""
                UPDATE workbench_changes SET planning_until = clock_timestamp() + interval '40 seconds'
                WHERE task_id = %s AND planning_token = %s
            """, (pending["id"], pending["token"]))
            if changed.rowcount:
                await record_event(db, pending["id"], "system", action, "VALIDATING", message)

    async def save_attempt(self, pending, attempt):
        async with self.pool.connection() as db:
            await db.execute("""
                INSERT INTO workbench_plan_attempts (task_id, version, planning_token, attempt, material)
                SELECT task_id, COALESCE(current_version, 0) + 1, planning_token, %s, %s
                FROM workbench_changes WHERE task_id = %s AND planning_token = %s
            """, (attempt["number"], Jsonb(attempt), pending["id"], pending["token"]))

    async def finish_planning(self, pending, state):
        task_id = pending["id"]
        async with self.pool.connection() as db:
            row = await (await db.execute("""
                SELECT c.current_version FROM workbench_tasks t JOIN workbench_changes c ON c.task_id = t.id
                WHERE t.id = %s AND t.status = 'VALIDATING' AND c.planning_token = %s FOR UPDATE OF t
            """, (task_id, pending["token"]))).fetchone()
            if not row:
                return
            version = row["current_version"]
            questions = state.get("questions", [])
            intent = state.get("intent", pending["intent"])
            if questions:
                status, message = "CLARIFICATION", "请申请人补充必要信息。"
            else:
                version = (version or 0) + 1
                keys = ("source", "intent", "refs", "norm_issues", "evidence", "plan", "rationale",
                        "manifest", "rounds", "brief", "inputs")
                material = {key: state[key] for key in keys if key in state}
                material.update(task_id=str(task_id), tenant=pending["tenant"], version=version,
                                requested_by=pending["requested_by"], diagnosis=pending["diagnosis"])
                executable = state.get("executable", False)
                await db.execute("""
                    INSERT INTO workbench_plan_versions (task_id, version, digest, material, executable)
                    VALUES (%s, %s, %s, %s, %s)
                """, (task_id, version, fingerprint(material), Jsonb(material), executable))
                status, message = ("PENDING_APPROVAL", f"第 {version} 版已通过校验并提交审批。") if executable else (
                    "NEEDS_REVIEW", f"第 {version} 版未满足执行条件，已转人工核对。"
                )
            await db.execute("""
                UPDATE workbench_changes SET intent = %s, questions = %s, current_version = %s,
                    planning_token = NULL, planning_until = NULL WHERE task_id = %s
            """, (Jsonb(intent), Jsonb(questions), version, task_id))
            await db.execute("""
                UPDATE workbench_tasks SET status = %s, updated_at = clock_timestamp() WHERE id = %s
            """, (status, task_id))
            await record_event(db, task_id, "system", status, status, message)

    async def release_planning(self, pending):
        async with self.pool.connection() as db:
            await db.execute("""
                UPDATE workbench_changes SET planning_token = NULL, planning_until = NULL
                WHERE task_id = %s AND planning_token = %s
            """, (pending["id"], pending["token"]))

    async def read_resource(self, tenant, environment, service):
        if not authorized(tenant, environment, service):
            return None
        async with self.pool.connection() as db:
            row = await (await db.execute("""
                SELECT environment, service, replicas, replica_quota, monitoring, events, revision, updated_at
                FROM workbench_test_resources WHERE tenant = %s AND environment = %s AND service = %s
            """, (tenant, environment, service))).fetchone()
            if row:
                past = await (await db.execute("""
                    SELECT e.handler, e.status, e.finished_at FROM workbench_change_executions e
                    JOIN workbench_plan_versions v ON v.task_id = e.task_id AND v.version = e.version
                    WHERE e.tenant = %s AND v.material->'plan'->>'environment' = %s
                        AND v.material->'plan'->>'service' = %s AND e.finished_at IS NOT NULL
                    ORDER BY e.finished_at DESC LIMIT 5
                """, (tenant, environment, service))).fetchall()
                row["history"] = [{**record, "finished_at": record["finished_at"].isoformat()} for record in past]
                row["observed_at"] = row.pop("updated_at").isoformat()
                row["collected_at"] = datetime.now(timezone.utc).isoformat()
                row["source"] = "PostgreSQL 本地测试资源"
                row["status"] = "OK"
            return row

    async def save_diagnostic(self, applicant, prompt, report):
        async with self.pool.connection() as db:
            row = await (await db.execute("""
                INSERT INTO workbench_diagnostics (id, tenant, applicant, prompt, report)
                VALUES (%s, %s, %s, %s, %s) RETURNING id, prompt, report, created_at
            """, (uuid4(), TENANT, applicant, prompt, Jsonb(report)))).fetchone()
            return row

    async def get_diagnostic(self, diagnostic_id, applicant):
        async with self.pool.connection() as db:
            return await (await db.execute("""
                SELECT id, prompt, report, created_at FROM workbench_diagnostics
                WHERE id = %s AND tenant = %s AND applicant = %s
            """, (diagnostic_id, TENANT, applicant))).fetchone()

    async def register_execution(self, db, job):
        result = await db.execute("""
            INSERT INTO workbench_change_executions (task_id, version, plan_digest, tenant, status)
            SELECT c.task_id, v.version, v.digest, %s, 'RUNNING'
            FROM workbench_changes c
            JOIN workbench_plan_versions v ON v.task_id = c.task_id AND v.version = c.current_version
            WHERE c.task_id = %s
            ON CONFLICT (task_id) DO NOTHING
        """, (job["tenant"], job["id"]))
        return result.rowcount == 1

    async def finish_execution(self, db, task_id, status, handler=None, result=None):
        await db.execute("""
            UPDATE workbench_change_executions SET status = %s, handler = %s, result = %s,
                finished_at = clock_timestamp() WHERE task_id = %s AND status = 'RUNNING'
        """, (status, handler, Jsonb(result) if result is not None else None, task_id))

    async def reconcile(self, task_id, reviewer):
        async with self.pool.connection() as db:
            task = await (await db.execute("""
                SELECT t.tenant, t.status, v.version, v.material->'plan' AS plan
                FROM workbench_tasks t JOIN workbench_changes c ON c.task_id = t.id
                JOIN workbench_plan_versions v ON v.task_id = t.id AND v.version = c.current_version
                WHERE t.id = %s AND t.reviewer = %s AND t.tenant = %s FOR UPDATE OF t
            """, (task_id, reviewer, TENANT))).fetchone()
            if not task:
                raise ChangeMissing
            if task["status"] != "NEEDS_CONFIRMATION":
                raise ChangeConflict("仅待确认任务可以核实执行目标。")
            plan = Intent.model_validate(task["plan"])
            if not authorized(task["tenant"], plan.environment, plan.service):
                raise ChangeConflict("目标超出核实权限。")
            evidence = await (await db.execute("""
                SELECT replicas, revision FROM workbench_test_resources
                WHERE tenant = %s AND environment = %s AND service = %s
            """, (task["tenant"], plan.environment, plan.service))).fetchone()
            observed = {"source": "PostgreSQL 本地测试资源", "expected_replicas": plan.replicas,
                        "observed_replicas": evidence["replicas"] if evidence else None,
                        "resource_revision": evidence["revision"] if evidence else None,
                        "status": "OK" if evidence else "UNAVAILABLE"}
            await db.execute("""
                INSERT INTO workbench_change_reconciliations (task_id, version, actor, observation)
                VALUES (%s, %s, %s, %s)
            """, (task_id, task["version"], reviewer, Jsonb(observed)))
            await record_event(db, task_id, reviewer, "RECONCILED", "NEEDS_CONFIRMATION",
                               "已读取目标现状供人工核对。")
            return observed

    async def run_change(self, job):
        task_id = job["id"]
        async with self.pool.connection() as db:
            task = await (await db.execute("""
                SELECT t.tenant, t.reviewer, (t.deadline_at <= clock_timestamp()) AS overdue,
                    v.version, v.digest, v.material, v.executable, r.decision, r.reviewer AS decided_by, r.plan_digest
                FROM workbench_tasks t
                JOIN workbench_changes c ON c.task_id = t.id
                JOIN workbench_plan_versions v ON v.task_id = t.id AND v.version = c.current_version
                JOIN workbench_change_executions e ON e.task_id = t.id AND e.version = v.version
                    AND e.plan_digest = v.digest AND e.tenant = t.tenant AND e.status = 'RUNNING'
                LEFT JOIN workbench_reviews r ON r.task_id = t.id AND r.version = v.version
                WHERE t.id = %s AND t.status = 'RUNNING' AND t.worker_token = %s
                    AND t.lease_until > clock_timestamp() FOR UPDATE OF t
            """, (task_id, job["worker_token"]))).fetchone()
            if not task:
                return
            material = task["material"]
            result = {"kind": "change", "version": task["version"], "digest": task["digest"]}
            handler = None
            if task["overdue"]:
                status, detail = "TIMED_OUT", {"outcome": "执行时限已到。"}
            else:
                try:
                    plan = Intent.model_validate(material.get("plan"))
                except ValidationError:
                    plan = None
                valid = (task["executable"] and task["decision"] == "approve" and task["reviewer"] == task["decided_by"]
                         and task["plan_digest"] == task["digest"] == fingerprint(material)
                         and material.get("tenant") == task["tenant"] == TENANT and material.get("task_id") == str(task_id)
                         and material.get("version") == task["version"]
                         and plan and plan.action in HANDLERS and authorized(task["tenant"], plan.environment, plan.service)
                         and isinstance(plan.timeout_seconds, int) and 5 <= plan.timeout_seconds <= 120
                         and (plan.action != "scale" or (isinstance(plan.replicas, int) and 1 <= plan.replicas <= 10))
                         and (material.get("rounds") or [{}])[-1].get("sandbox", {}).get("status") == "PASSED"
                         and render(plan) == material.get("manifest"))
                if not valid:
                    status, detail = "FAILED", {"outcome": "审批绑定、目标或执行权限校验未通过。"}
                else:
                    resource = await (await db.execute("""
                        SELECT replicas, replica_quota, revision, monitoring, events FROM workbench_test_resources
                        WHERE tenant = %s AND environment = %s AND service = %s FOR UPDATE
                    """, (task["tenant"], plan.environment, plan.service))).fetchone()
                    if not resource or resource["revision"] != material["evidence"]["revision"]:
                        status, detail = "NEEDS_CONFIRMATION", {"outcome": "目标状态与获批预演时不同，请核对后重新发起。"}
                    else:
                        handler = plan.action
                        detail, status = await HANDLERS[handler](db, task, plan, resource)
            result.update(detail, handler=handler, source="PostgreSQL 本地测试资源")
            await db.execute("""
                UPDATE workbench_tasks SET status = %s, result = %s, worker_token = NULL, lease_until = NULL,
                    updated_at = clock_timestamp(), finished_at = clock_timestamp() WHERE id = %s
            """, (status, Jsonb(result), task_id))
            await self.finish_execution(db, task_id, status, handler, result)
            await record_event(db, task_id, "system", status, status, f"计划 v{task['version']}。{detail['outcome']}")
