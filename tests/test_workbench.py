"""End-to-end tests for the gateway, FastAPI worker and real PostgreSQL."""

import concurrent.futures
import json
import os
import subprocess
import threading
import time
import unittest
from uuid import UUID, uuid4

import httpx

BASE_URL = os.getenv("WORKBENCH_TEST_URL", "")
API = "/api/v1/workbench"
TEST_RESTART = os.getenv("WORKBENCH_TEST_RESTART") == "1"
COMPOSE_PROJECT = os.getenv("WORKBENCH_TEST_COMPOSE_PROJECT")
WRITE_HEADERS = {"X-Workbench-Request": "1"}
TERMINAL = {"SUCCEEDED", "FAILED", "REJECTED", "NEEDS_CONFIRMATION", "TIMED_OUT"}


@unittest.skipUnless(BASE_URL, "Set WORKBENCH_TEST_URL to an isolated Compose workbench.")
class WorkbenchIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.applicant = self.login("applicant", os.getenv("WORKBENCH_APPLICANT_PASSWORD", "apply-demo-2026"))
        self.approver = self.login("approver", os.getenv("WORKBENCH_APPROVER_PASSWORD", "review-demo-2026"))

    def login(self, username, password):
        client = self.enterContext(httpx.Client(base_url=BASE_URL + API, timeout=15))
        response = client.post("/login", headers=WRITE_HEADERS, json={"username": username, "password": password})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["role"], "approver" if username == "approver" else "applicant")
        return client

    def submit(self, component="api", limit="150", template="service_health"):
        parameters = (
            {"component": component, "latency_limit_ms": limit}
            if template == "service_health" else {"component": component, "log_level": "INFO"}
        )
        body = {"template_id": template, "parameters": parameters, "reason": f"接口验收 {uuid4().hex[:8]}"}
        key = str(uuid4())
        response = self.applicant.post("/tasks", json=body, headers={**WRITE_HEADERS, "Idempotency-Key": key})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["status"], "PENDING_APPROVAL")
        return response.json()["id"], key, body

    def decide(self, task_id, approved=True, comment="范围已核对，同意检查"):
        return self.approver.post(f"/tasks/{task_id}/decision", headers=WRITE_HEADERS,
                                  json={"approved": approved, "comment": comment})

    def detail(self, task_id, client=None):
        response = (client or self.applicant).get(f"/tasks/{task_id}")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def wait_for(self, task_id, states, seconds=18):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            detail = self.detail(task_id)
            if detail["status"] in states:
                return detail
            time.sleep(0.12)
        self.fail(f"Task did not reach {states}: {self.detail(task_id)['status']}")

    def read_stream(self, client, task_id, last_id=None, stop_at=None):
        headers = {} if last_id is None else {"Last-Event-ID": str(last_id)}
        with client.stream("GET", f"/tasks/{task_id}/events", headers=headers) as stream:
            self.assertEqual(stream.status_code, 200)
            self.assertTrue(stream.headers["content-type"].startswith("text/event-stream"))
            events = []
            for line in stream.iter_lines():
                if line.startswith("data: "):
                    event = json.loads(line[6:])
                    events.append(event)
                    if stop_at == event["action"]:
                        break
            return events

    def compose(self, *arguments):
        subprocess.run(["docker", "compose", "-p", COMPOSE_PROJECT, *arguments], check=True, timeout=70)

    def wait_ready(self):
        end = time.monotonic() + 45
        while time.monotonic() < end:
            try:
                response = self.applicant.get("/ready", timeout=3)
                if response.status_code == 200:
                    return
            except httpx.RequestError:
                pass
            time.sleep(0.4)
        self.fail("Workbench was not ready after restart")

    def test_registration_login_and_applicant_record_isolation(self):
        name = f"Dev_{uuid4().hex[:10]}"
        password = "sample account passphrase"
        other_task, _, body = self.submit()
        guest = self.enterContext(httpx.Client(base_url=BASE_URL + API, timeout=15))
        response = guest.post("/register", headers=WRITE_HEADERS, json={"username": name, "password": password})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json(), {"username": name.lower(), "role": "applicant", "label": "申请人"})
        self.assertEqual(guest.get("/me").status_code, 401)
        bad_login = guest.post("/login", headers=WRITE_HEADERS, json={"username": name, "password": "wrong"})
        self.assertEqual(bad_login.status_code, 401)
        self.assertEqual(guest.post("/login", headers=WRITE_HEADERS,
                                    json={"username": name, "password": password}).status_code, 200)
        self.assertEqual(guest.get("/me").json()["username"], name.lower())
        self.assertEqual(guest.get("/tasks?scope=mine").json()["items"], [])
        self.assertEqual(guest.get(f"/tasks/{other_task}").status_code, 404)
        self.assertEqual(guest.get(f"/tasks/{other_task}/events").status_code, 404)
        self.assertEqual(guest.get("/tasks?scope=inbox").status_code, 403)
        created = guest.post("/tasks", json=body, headers={**WRITE_HEADERS, "Idempotency-Key": str(uuid4())})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(self.detail(created.json()["id"], self.approver)["applicant"], name.lower())
        self.assertEqual(guest.post("/logout", headers=WRITE_HEADERS, json={}).status_code, 200)
        self.assertEqual(guest.get("/me").status_code, 401)

    def test_registration_rejects_role_override_and_concurrent_duplicates(self):
        name = f"dev_{uuid4().hex[:10]}"
        body = {"username": name, "password": "another sample passphrase"}
        guest = self.enterContext(httpx.Client(base_url=BASE_URL + API, timeout=15))
        self.assertEqual(guest.post("/register", headers=WRITE_HEADERS, json={**body, "role": "approver"}).status_code, 422)
        self.assertEqual(guest.post("/register", headers=WRITE_HEADERS, json={**body, "username": "APPROVER"}).status_code, 409)
        short = guest.post("/register", headers=WRITE_HEADERS, json={**body, "password": "short"})
        self.assertEqual(short.status_code, 422)
        self.assertNotIn('"short"', short.text)
        barrier = threading.Barrier(2)

        def register_at_once(username):
            barrier.wait(timeout=3)
            return guest.post("/register", headers=WRITE_HEADERS, json={**body, "username": username}).status_code

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sorted(workers.map(register_at_once, (name, name.upper()))), [201, 409])

    def test_submit_and_replay_validate_parameters_and_enforce_roles(self):
        task_id, key, body = self.submit(template="config_check")
        headers = {**WRITE_HEADERS, "Idempotency-Key": key}
        replay = self.applicant.post("/tasks", headers=headers, json=body)
        self.assertEqual((replay.status_code, replay.json()["id"]), (200, task_id))
        clash = self.applicant.post("/tasks", headers=headers, json={**body, "reason": "不同申请"})
        self.assertEqual(clash.status_code, 409)
        invalid = self.applicant.post("/tasks", headers={**WRITE_HEADERS, "Idempotency-Key": str(uuid4())},
                                      json={**body, "parameters": {"component": "unknown", "log_level": "INFO"}})
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(self.approver.post("/tasks", headers=headers, json=body).status_code, 403)
        self.assertEqual(self.applicant.post(f"/tasks/{task_id}/decision", headers=WRITE_HEADERS,
                                             json={"approved": True, "comment": "越权"}).status_code, 403)
        self.assertEqual(self.applicant.get("/tasks?scope=inbox").status_code, 403)
        self.assertEqual(self.approver.get("/tasks?scope=mine").status_code, 403)
        self.assertEqual(httpx.get(BASE_URL + API + f"/tasks/{task_id}").status_code, 401)
        self.assertEqual(httpx.get(BASE_URL + API + f"/tasks/{task_id}/events").status_code, 401)
        self.assertEqual(self.applicant.post("/logout", json={}).status_code, 403)
        self.assertIn(task_id, [task["id"] for task in self.applicant.get("/tasks?scope=mine").json()["items"]])
        self.assertIn(task_id, [task["id"] for task in self.approver.get("/tasks?scope=inbox").json()["items"]])

    def test_concurrent_approval_duplicate_and_sse_reconnection_for_both_roles(self):
        task_id, _, _ = self.submit()
        preflight = self.detail(task_id, self.approver)["preflight"]
        self.assertTrue(preflight["risk"])
        self.assertEqual(preflight["checks"][0]["label"], "参数校验")
        before = self.read_stream(self.applicant, task_id, stop_at="SUBMITTED")
        self.assertEqual([event["action"] for event in before], ["SUBMITTED"])
        cursor = before[-1]["id"]

        barrier = threading.Barrier(2)

        def decide_at_once(approved):
            barrier.wait(timeout=3)
            return self.decide(task_id, approved=approved)

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
            live_applicant = workers.submit(self.read_stream, self.applicant, task_id, cursor)
            live_approver = workers.submit(self.read_stream, self.approver, task_id, cursor)
            first = workers.submit(decide_at_once, True)
            second = workers.submit(decide_at_once, True)
            results = [first.result(timeout=8), second.result(timeout=8)]
            self.assertEqual(sorted(response.status_code for response in results), [200, 409])
            applicant_events = live_applicant.result(timeout=18)
            approver_events = live_approver.result(timeout=18)

        actions = [event["action"] for event in applicant_events]
        self.assertEqual(actions, ["APPROVED", "STARTED", "PROGRESS", "PROGRESS", "PROGRESS", "SUCCEEDED"])
        self.assertEqual(applicant_events, approver_events)
        self.assertTrue(all(event["id"] > cursor for event in applicant_events))
        final = self.detail(task_id)
        self.assertEqual((final["status"], final["run_count"]), ("SUCCEEDED", 1))
        self.assertEqual(final["review"]["comment"], "范围已核对，同意检查")
        self.assertTrue(final["result"]["passed"])
        self.assertEqual(self.decide(task_id, approved=False).status_code, 409)
        self.assertEqual(self.read_stream(self.approver, task_id, applicant_events[-2]["id"]), applicant_events[-1:])

    def test_rejection_records_comment_and_does_not_execute(self):
        task_id, _, _ = self.submit()
        response = self.decide(task_id, False, "缺少值班记录")
        self.assertEqual((response.status_code, response.json()["status"]), (200, "REJECTED"))
        final = self.detail(task_id)
        self.assertEqual((final["status"], final["run_count"]), ("REJECTED", 0))
        self.assertIsNone(final["result"])
        self.assertFalse(final["review"]["approved"])
        self.assertEqual(final["review"]["comment"], "缺少值班记录")
        self.assertEqual(self.decide(task_id).status_code, 409)

    def test_failed_check_keeps_observed_values(self):
        task_id, _, _ = self.submit(component="worker", limit="50")
        self.assertEqual(self.decide(task_id).status_code, 200)
        final = self.wait_for(task_id, TERMINAL)
        self.assertEqual((final["status"], final["run_count"]), ("FAILED", 1))
        self.assertFalse(final["result"]["passed"])
        self.assertEqual(final["result"]["checks"][1]["observed"], "128 ms")

    @unittest.skipUnless(TEST_RESTART and COMPOSE_PROJECT, "Requires explicit opt-in for Compose lifecycle commands.")
    def test_pending_completed_and_sessions_survive_restart(self):
        pending_id, _, _ = self.submit()
        complete_id, _, _ = self.submit()
        self.assertEqual(self.decide(complete_id, comment="重启前确认").status_code, 200)
        before = self.wait_for(complete_id, {"SUCCEEDED"})
        self.compose("stop", "agent")
        try:
            self.compose("restart", "workbench-db")
        finally:
            self.compose("start", "agent")
        self.wait_ready()
        self.assertEqual(self.applicant.get("/me").status_code, 200)
        self.assertIn(pending_id, [task["id"] for task in self.approver.get("/tasks?scope=inbox").json()["items"]])
        self.assertEqual(self.detail(pending_id)["status"], "PENDING_APPROVAL")
        self.assertEqual(self.detail(complete_id, self.approver), before)

    @unittest.skipUnless(TEST_RESTART and COMPOSE_PROJECT, "Requires explicit opt-in for Compose lifecycle commands.")
    def test_crash_marks_running_task_for_confirmation_without_retry(self):
        task_id, _, _ = self.submit()
        self.assertEqual(self.decide(task_id).status_code, 200)
        events = self.read_stream(self.applicant, task_id, stop_at="STARTED")
        self.assertEqual(events[-1]["action"], "STARTED")
        self.compose("kill", "-s", "SIGKILL", "agent")
        self.compose("start", "agent")
        self.wait_ready()
        final = self.wait_for(task_id, {"NEEDS_CONFIRMATION"})
        self.assertEqual(final["run_count"], 1)
        self.assertIsNone(final["result"])
        self.assertEqual([event["action"] for event in final["events"]].count("STARTED"), 1)
        self.assertEqual(final["events"][-1]["action"], "NEEDS_CONFIRMATION")

    @unittest.skipUnless(TEST_RESTART and COMPOSE_PROJECT, "Requires opt-in to adjust a disposable test task deadline.")
    def test_execution_timeout_is_persisted(self):
        task_id, _, _ = self.submit()
        self.assertEqual(self.decide(task_id).status_code, 200)
        self.wait_for(task_id, {"RUNNING"})
        self.compose("exec", "-T", "workbench-db", "psql", "-U", "workbench", "-d", "workbench",
                     "-v", "ON_ERROR_STOP=1", "-c",
                     f"UPDATE workbench_tasks SET deadline_at=clock_timestamp() WHERE id='{UUID(task_id)}'")
        final = self.wait_for(task_id, {"TIMED_OUT"})
        self.assertIsNone(final["result"])
        self.assertEqual(final["events"][-1]["status"], "TIMED_OUT")
