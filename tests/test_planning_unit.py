import unittest

from agent_service.workbench.change import policy
from agent_service.workbench.change.diagnostics import collect
from agent_service.workbench.change.planner import build_planner


class PlanRules(unittest.IsolatedAsyncioTestCase):
    def test_policy_reference_conflicts_and_missing_clause(self):
        docs = [doc for doc in policy.POLICIES if doc[3] != "monitoring"]
        refs, issues = policy.retrieve("扩容与监控", "scale", docs + [
            ("OPS-02", "1.5", "§3.2", "limit", "1–12", "扩容限制为 12 个副本。"),
        ])
        self.assertTrue(any("monitoring" in issue for issue in issues))
        self.assertTrue(any("limit" in issue and "冲突" in issue for issue in issues))
        self.assertTrue(all(reference["rrf_score"] > 0 for reference in refs))

    async def test_rejects_an_unregistered_tenant_without_tool_call(self):
        async def fail(*args):
            self.fail("Unauthorized target tried to read a resource")

        with self.assertRaises(PermissionError):
            await collect("测试环境订单服务发版前检查", "other", "applicant", fail)
        graph = build_planner(fail)
        result = await graph.ainvoke({"inputs": ["把测试环境订单服务扩容到 5 个副本"], "tenant": "other"})
        self.assertFalse(result["executable"])
        self.assertEqual(result["rounds"][0]["sandbox"]["code"], "STATIC_BLOCK")

    async def test_persists_each_failed_attempt_without_changing_user_intent(self):
        async def read(*args):
            return {"replicas": 2, "replica_quota": 8}

        async def dry_run(payload):
            return {"status": "FAILED", "code": "QUOTA", "output": "样本配额不足。"}

        attempts = []

        async def save(attempt):
            attempts.append(attempt)

        graph = build_planner(read, preview=dry_run, save_attempt=save)
        result = await graph.ainvoke({"inputs": ["把测试环境订单服务扩容到 9 个副本"], "tenant": "demo"})
        self.assertFalse(result["executable"])
        self.assertEqual([attempt["plan"]["replicas"] for attempt in attempts], [9, 9, 9])
        self.assertEqual(result["rounds"], attempts)
