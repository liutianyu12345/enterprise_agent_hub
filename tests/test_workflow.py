import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from agent_service.server import app


def read_events(response):
    assert response.status_code == 200, response.text
    data = [line[6:] for line in response.text.splitlines() if line.startswith("data: ")]
    assert data.count("[DONE]") == 1 and data[-1] == "[DONE]", data
    return [json.loads(event) for event in data[:-1]]


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.client = self.enterContext(TestClient(app))

    def run_scenario(self, scenario, prompt):
        return read_events(self.client.post("/stream", json={"scenario": scenario, "prompt": prompt}))

    def decide(self, thread_id, approved):
        return self.client.post("/approve", json={"thread_id": thread_id, "approved": approved})

    def test_reconcile_with_sources_and_an_actual_report(self):
        events = self.run_scenario("reconciliation", "对账已支付订单，核对支付流水和实收金额")
        self.assertIn("OPS-PAY-01", [source["id"] for source in events[0]["sources"]])
        self.assertEqual(events[-1]["status"], "COMPLETED")
        self.assertIn("2 笔差异", events[-1]["output"])
        self.assertIn("O-1003 缺少支付流水", events[-1]["output"])
        self.assertEqual(self.decide(events[-1]["thread_id"], True).status_code, 409)

    def test_approval_required_before_report_even_if_prompt_is_edited(self):
        events = self.run_scenario("order_close", "请评估这批订单")
        thread_id = events[-1]["thread_id"]
        self.assertEqual(sum(event["node"] == "INTERRUPT" for event in events), 1)
        self.assertNotIn("report", [event["node"] for event in events])
        duplicate = self.client.post("/stream", json={
            "thread_id": thread_id, "scenario": "order_close", "prompt": "再次提交",
        })
        self.assertEqual(duplicate.status_code, 409)
        approved = read_events(self.decide(thread_id, True))
        self.assertEqual([event["node"] for event in approved], ["approval", "report"])
        self.assertIn("O-1004", approved[-1]["output"])
        self.assertNotIn("O-1006", approved[-1]["output"])
        self.assertEqual(self.decide(thread_id, True).status_code, 409)

    def test_rejected_task_cannot_be_approved_later(self):
        events = self.run_scenario("order_close", "批量关单评估")
        thread_id = events[-1]["thread_id"]
        rejected = read_events(self.decide(thread_id, False))
        self.assertEqual([event["status"] for event in rejected], ["REJECTED"])
        self.assertEqual(self.decide(thread_id, True).status_code, 409)
        self.assertEqual(self.decide("missing-task", True).status_code, 404)

    def test_repair_then_generate_incident_report(self):
        events = self.run_scenario("payment_incidents", "按失败原因汇总支付异常日报")
        errors = [event["error"] for event in events if event["node"] == "validate"]
        self.assertEqual(len(errors), 2)
        self.assertIn("Python 校验失败", errors[0])
        self.assertEqual(errors[1], "")
        self.assertEqual([e["retry_count"] for e in events if e["node"] == "reflect"], [1])
        self.assertIn("渠道超时：3 次", events[-1]["output"])

    def test_stops_after_three_failed_repairs(self):
        with patch.dict("agent_service.scenarios.SCRIPT_PREVIEWS", {"reconciliation": "if"}):
            events = self.run_scenario("reconciliation", "支付对账")
        self.assertEqual([e["retry_count"] for e in events if e["node"] == "reflect"], [1, 2, 3])
        self.assertEqual(events[-1]["status"], "FAILED")

    def test_validation_does_not_execute_generated_code(self):
        script = 'raise RuntimeError("preview executed")'
        with patch.dict("agent_service.scenarios.SCRIPT_PREVIEWS", {"reconciliation": script}):
            events = self.run_scenario("reconciliation", "支付对账")
        self.assertEqual(events[-1]["status"], "COMPLETED")

    def test_model_receives_validation_feedback_on_retry(self):
        env = {"AGENT_MODE": "model", "DEEPSEEK_API_KEY": "test-key"}
        with patch.dict(os.environ, env), patch("agent_service.graph.nodes.ChatOpenAI") as factory:
            invoke = factory.return_value.invoke
            invoke.side_effect = [SimpleNamespace(content="if"), SimpleNamespace(content="print(1)")]
            events = read_events(self.client.post("/stream", json={"prompt": "生成支付分析草案"}))
            second_prompt = invoke.call_args.args[0][-1].content
        self.assertIn("Python 校验失败", second_prompt)
        self.assertEqual(events[-1]["status"], "COMPLETED")
