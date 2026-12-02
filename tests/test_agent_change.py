"""Run the Agent workflow through the existing Compose gateway and PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
import subprocess
import time
import unittest
from uuid import uuid4

import httpx

BASE = os.getenv("WORKBENCH_TEST_URL")
PROJECT = os.getenv("WORKBENCH_TEST_COMPOSE_PROJECT")
LIFECYCLE = os.getenv("WORKBENCH_TEST_RESTART") == "1" and PROJECT
WRITE = {"X-Workbench-Request": "1"}


@unittest.skipUnless(BASE, "Set WORKBENCH_TEST_URL to an isolated Compose workbench.")
class AgentChanges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.applicant, cls.approver = [
            cls.enterClassContext(httpx.Client(base_url=BASE + "/api/v1/workbench", timeout=18))
            for _ in range(2)
        ]
        for client, name, demo_password in (
            (cls.applicant, "applicant", "apply-demo-2026"), (cls.approver, "approver", "review-demo-2026"),
        ):
            password = os.getenv(f"WORKBENCH_{name.upper()}_PASSWORD", demo_password)
            response = client.post("/login", headers=WRITE, json={"username": name, "password": password})
            response.raise_for_status()

    def create(self, body, key=None):
        response = self.applicant.post("/changes", headers={**WRITE, "Idempotency-Key": key or str(uuid4())}, json=body)
        self.assertIn(response.status_code, (200, 201), response.text)
        return "/tasks/" + response.json()["id"]

    def detail(self, path, client=None):
        response = (client or self.applicant).get(path)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def wait(self, path, *statuses, seconds=26):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            task = self.detail(path)
            if task["status"] in statuses:
                return task
            time.sleep(0.13)
        self.fail(f"Waiting for {statuses}, got {task['status']}")

    def revision(self, path, text, version=None, reviewer=False):
        response = (self.approver if reviewer else self.applicant).post(
            path + "/revise", headers=WRITE, json={"request": text, **self.binding(version)},
        )
        self.assertEqual(response.status_code, 202, response.text)

    def decision(self, path, version, approved=True, returned=False):
        return self.approver.post(path + "/decision", headers=WRITE, json={
            "approved": approved, "return_for_changes": returned, "comment": "核对版本与沙箱结果",
            **self.binding(version),
        })

    @staticmethod
    def binding(version):
        return {key: version[key] for key in ("version", "digest")} if version else {}

    @staticmethod
    def latest(task):
        return task["change"]["versions"][0]

    def stream(self, path, last=0, until=None):
        events = []
        with self.applicant.stream("GET", path + "/events", headers={"Last-Event-ID": str(last)}) as response:
            self.assertEqual(response.status_code, 200)
            for line in response.iter_lines():
                if line.startswith("data: "):
                    event = json.loads(line[6:])
                    events.append(event)
                    if event["action"] == until:
                        break
        return events

    def compose(self, *args, capture_output=False):
        return subprocess.run(["docker", "compose", "-p", PROJECT, *args], check=True, timeout=70,
                              capture_output=capture_output, text=True)

    def ready(self):
        until = time.monotonic() + 40
        while time.monotonic() < until:
            try:
                if self.applicant.get("/ready", timeout=3).status_code == 200:
                    return
            except httpx.RequestError:
                pass
            time.sleep(.3)
        self.fail("Workbench did not restart")

    def test_01_clarification_sandbox_revisions_and_single_execution(self):
        body = {"request": "把订单服务扩容到 5 个副本"}
        key = str(uuid4())
        path = self.create(body, key)
        self.assertEqual(self.create(body, key), path)
        clarified = self.wait(path, "CLARIFICATION")
        self.assertTrue(any("环境" in question for question in clarified["change"]["questions"]))
        self.assertIsNone(clarified["change"]["current_version"])
        self.revision(path, "测试环境")
        v1 = self.latest(self.wait(path, "PENDING_APPROVAL"))
        self.assertIn("replicas: 5", v1["material"]["manifest"])
        self.assertTrue(all(reference["version"] and reference["clause"] for reference in v1["material"]["refs"]))
        self.assertEqual(v1["material"]["brief"]["citations"]["observation"], ["OBS-01"])
        sandbox = v1["material"]["rounds"][0]["sandbox"]
        self.assertEqual(sandbox["status"], "PASSED")
        self.assertEqual(sandbox["after"], 5)
        self.assertEqual(sandbox["isolation"]["interfaces"], ["lo"])
        self.assertEqual(sandbox["isolation"]["effective_capabilities"], 0)
        self.assertTrue(sandbox["isolation"]["root_read_only"])
        self.assertTrue(sandbox["isolation"]["no_new_privileges"])
        self.assertTrue(sandbox["isolation"]["temporary_workspace"])
        self.assertNotEqual(sandbox["isolation"]["uid"], 0)

        self.revision(path, "把超时时间改为 45 秒", v1, reviewer=True)
        v2 = self.latest(self.wait(path, "PENDING_APPROVAL"))
        self.assertEqual((v2["version"], v2["material"]["plan"]["timeout_seconds"]), (2, 45))
        self.assertEqual(self.decision(path, v1).status_code, 409)
        self.assertEqual(self.decision(path, v2, approved=False, returned=True).status_code, 200)
        self.assertEqual(self.detail(path)["status"], "RETURNED")
        self.revision(path, "把超时时间改为 60 秒", v2)
        waiting = self.wait(path, "PENDING_APPROVAL")
        v3 = self.latest(waiting)
        self.assertEqual(v3["version"], 3)
        self.assertIn({"field": "timeout_seconds", "before": 45, "after": 60},
                      v3["material"]["rounds"][0]["parameter_diff"])
        self.assertEqual(self.decision(path, v2).status_code, 409)
        self.assertEqual(self.decision(path, None).status_code, 409)

        if LIFECYCLE:
            self.compose("restart", "agent")
            self.ready()
            self.assertEqual(self.latest(self.detail(path))["digest"], v3["digest"])
            write_plan = subprocess.run([
                "docker", "compose", "-p", PROJECT, "exec", "-T", "workbench-db", "psql",
                "-U", "workbench", "-d", "workbench", "-v", "ON_ERROR_STOP=1", "-c",
                "UPDATE workbench_plan_versions SET material = material",
            ], capture_output=True, timeout=15, text=True)
            self.assertNotEqual(write_plan.returncode, 0)
            self.assertIn("append-only", write_plan.stderr)
        before = waiting["events"][-1]["id"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.decision(path, v3).status_code, range(2)))
        self.assertEqual(sorted(results), [200, 409])
        final = self.wait(path, "SUCCEEDED")
        self.assertEqual(final["run_count"], 1)
        self.assertEqual(final["result"]["after"], 5)
        self.assertEqual(final["change"]["execution"]["plan_digest"], v3["digest"])
        self.assertEqual(final["change"]["execution"]["handler"], "scale")
        self.assertEqual([r["decision"] for r in final["change"]["reviews"]], ["approve", "return"])
        replay = self.stream(path, last=before)
        self.assertTrue(all(event["id"] > before for event in replay))
        self.assertEqual([event["action"] for event in replay].count("STARTED"), 1)
        self.assertEqual(replay[-1]["status"], "SUCCEEDED")

    def test_02_high_risk_scope_and_three_attempts(self):
        examples = [
            ("把生产环境的订单服务扩容到 5 个副本", "SCOPE-01"),
            ("把测试环境的订单服务扩容到 5 个副本，使用特权", "DENY-02"),
            ("把测试环境的订单服务扩容到 20 个副本", "SCALE-01"),
        ]
        for query, expected in examples:
            with self.subTest(expected=expected):
                path = self.create({"request": query})
                version = self.latest(self.wait(path, "NEEDS_REVIEW"))
                attempt = version["material"]["rounds"][0]
                self.assertEqual(attempt["sandbox"]["status"], "SKIPPED")
                self.assertIn(expected, [rule["id"] for rule in attempt["checks"] if not rule["passed"]])
                self.assertEqual(self.decision(path, version).status_code, 409)

        path = self.create({"request": "把测试环境的订单服务扩容到 9 个副本"})
        v1 = self.latest(self.wait(path, "NEEDS_REVIEW"))
        self.assertEqual([a["sandbox"]["code"] for a in v1["material"]["rounds"]], ["QUOTA"] * 3)
        self.assertEqual(self.decision(path, v1).status_code, 409)
        self.revision(path, "改为 6 个副本", v1, reviewer=True)
        v2 = self.latest(self.wait(path, "PENDING_APPROVAL"))
        self.assertEqual(v2["material"]["plan"]["replicas"], 6)
        self.assertEqual(self.decision(path, v1).status_code, 409)
        self.assertEqual(self.decision(path, v2, approved=False).status_code, 200)
        self.assertEqual(self.detail(path)["run_count"], 0)

    def test_03_diagnostics_authorization_evidence_and_promotion(self):
        bad = self.applicant.post("/diagnostics", headers=WRITE, json={"request": "查生产环境订单服务"})
        self.assertEqual(bad.status_code, 403)
        response = self.applicant.post("/diagnostics", headers=WRITE,
                                       json={"request": "帮我查一下测试环境发版前有哪些配置异常"})
        self.assertEqual(response.status_code, 201, response.text)
        diagnostic = response.json()
        report = diagnostic["report"]
        self.assertEqual({item["tool"] for item in report["evidence"]}, {"ReadConfiguration", "ReadEvents"})
        self.assertTrue(all(item["status"] == "OK" and item["collected_at"] for item in report["evidence"]))
        event = next(item for item in report["observations"] if item["evidence"] == "ReadEvents")
        self.assertEqual((event["actual"], event["threshold"]), (1, "= 0"))
        self.assertIn("OPS-05", event["source"])
        self.assertEqual(report["hypotheses"][0]["status"], "待验证")
        self.assertEqual(self.approver.get(f"/diagnostics/{diagnostic['id']}").status_code, 404)

        path = self.create({"diagnostic_id": diagnostic["id"]})
        v1 = self.latest(self.wait(path, "PENDING_APPROVAL"))
        self.assertEqual(v1["material"]["diagnosis"]["id"], diagnostic["id"])
        self.assertEqual(v1["material"]["plan"]["action"], "inspect")
        self.assertEqual(self.decision(path, v1).status_code, 200)
        final = self.wait(path, "SUCCEEDED")
        self.assertEqual(final["result"]["handler"], "inspect")

    @unittest.skipUnless(LIFECYCLE, "Requires an isolated Compose project.")
    def test_04_running_change_restart_requires_confirmation(self):
        path = self.create({"request": "把测试环境的订单服务扩容到 4 个副本"})
        v1 = self.latest(self.wait(path, "PENDING_APPROVAL"))
        self.assertEqual(self.decision(path, v1).status_code, 200)
        self.stream(path, until="STARTED")
        self.compose("kill", "-s", "SIGKILL", "agent")
        self.compose("start", "agent")
        self.ready()
        final = self.wait(path, "NEEDS_CONFIRMATION")
        self.assertEqual(final["run_count"], 1)
        self.assertEqual(final["change"]["execution"]["status"], "NEEDS_CONFIRMATION")
        self.assertEqual([e["action"] for e in final["events"]].count("STARTED"), 1)
        self.assertEqual(self.applicant.post(path + "/reconcile", headers=WRITE, json={}).status_code, 403)
        checked = self.approver.post(path + "/reconcile", headers=WRITE, json={})
        self.assertEqual(checked.status_code, 200, checked.text)
        self.assertEqual(checked.json()["expected_replicas"], 4)
        self.assertEqual(checked.json()["observed_replicas"], 5)
        self.assertEqual(self.detail(path)["change"]["reconciliations"][0]["version"], 1)

    @unittest.skipUnless(LIFECYCLE, "Requires an isolated Compose project.")
    def test_05_sandbox_container_limits_and_unavailable_status(self):
        container = self.compose("ps", "-q", "sandbox", capture_output=True).stdout.strip()
        data = json.loads(subprocess.check_output(["docker", "inspect", container], text=True))[0]
        host = data["HostConfig"]
        self.assertEqual((host["NetworkMode"], host["NanoCpus"], host["Memory"]), ("none", 500_000_000, 128 * 1024**2))
        self.assertTrue(host["ReadonlyRootfs"])
        self.assertEqual(host["CapDrop"], ["ALL"])
        self.assertEqual({(mount["Type"], mount["Destination"]) for mount in data["Mounts"]}, {("volume", "/exchange")})
        self.assertFalse(any("API_KEY=" in variable or "PASSWORD=" in variable for variable in data["Config"]["Env"]))
        self.compose("pause", "sandbox")
        try:
            path = self.create({"request": "把测试环境的订单服务扩容到 5 个副本，超时 5 秒"})
            v1 = self.latest(self.wait(path, "NEEDS_REVIEW"))
            self.assertEqual(v1["material"]["rounds"][0]["sandbox"]["status"], "TIMED_OUT")
            self.assertEqual(self.decision(path, v1).status_code, 409)
        finally:
            self.compose("unpause", "sandbox")
        self.compose("stop", "sandbox")
        try:
            time.sleep(6.2)
            path = self.create({"request": "把测试环境的订单服务扩容到 5 个副本"})
            v1 = self.latest(self.wait(path, "NEEDS_REVIEW"))
            self.assertEqual(v1["material"]["rounds"][0]["sandbox"]["status"], "UNAVAILABLE")
            self.assertEqual(self.decision(path, v1).status_code, 409)
        finally:
            self.compose("start", "sandbox")

    def test_06_legacy_route(self):
        response = httpx.get(BASE + "/legacy")
        self.assertEqual(response.status_code, 200)
        self.assertIn("订单运营工作台", response.text)
