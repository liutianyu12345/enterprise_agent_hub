"""Integration coverage for the buyer conversation against a local workbench."""

from concurrent.futures import ThreadPoolExecutor
import os
import time
import unittest
from uuid import uuid4

import httpx

BASE_URL = os.getenv("WORKBENCH_TEST_URL", "")
DATABASE_URL = os.getenv("WORKBENCH_TEST_DATABASE_URL", "")
WRITE_HEADERS = {"X-Workbench-Request": "1"}


@unittest.skipUnless(BASE_URL, "Set WORKBENCH_TEST_URL to an isolated workbench.")
class BuyerSupportTests(unittest.TestCase):
    def client(self, username, password, register=False):
        client = self.enterContext(httpx.Client(base_url=f"{BASE_URL}/api/v1/workbench", timeout=15))
        credentials = {"username": username, "password": password}
        if register:
            response = client.post("/register", json=credentials, headers=WRITE_HEADERS)
            self.assertEqual(response.status_code, 201, response.text)
        response = client.post("/login", json=credentials, headers=WRITE_HEADERS)
        self.assertEqual(response.status_code, 200, response.text)
        return client

    def send(self, client, body, key=None):
        response = client.post("/support/messages", json=body,
                               headers={**WRITE_HEADERS, "Idempotency-Key": key or str(uuid4())})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def decision(self, client, ticket, approved=True):
        return client.post(f"/tasks/{ticket['id']}/decision", headers=WRITE_HEADERS,
                           json={"approved": approved, "comment": "已核对样本订单" if approved else "这笔订单需补充配送证明"})

    def sample_order(self, username):
        import psycopg

        order_id = f"O-{uuid4().int % 10**10:010d}"
        with psycopg.connect(DATABASE_URL) as db:
            db.execute("""
                INSERT INTO workbench_support_orders
                    (id, buyer, title, paid_cents, delivery_status, last_event, last_event_at)
                VALUES (%s, %s, '退款验收订单', 15700, 'IN_TRANSIT', '物流四天未更新', now() - interval '4 days')
            """, (order_id, username))
        return order_id

    def create_refund(self):
        username = f"buyer_{uuid4().hex[:12]}"
        buyer = self.client(username, "sample buyer passphrase", register=True)
        order_id = self.sample_order(username)
        self.send(buyer, {"order_id": order_id})
        ticket = self.send(buyer, {"text": "那就退吧"})["ticket"]
        reviewer = self.client("approver", os.getenv("WORKBENCH_APPROVER_PASSWORD", "review-demo-2026"))
        return buyer, reviewer, ticket, username

    def wait_for(self, reviewer, ticket, status):
        path = f"/tasks/{ticket['id']}"
        for _ in range(80):
            response = reviewer.get(path)
            self.assertEqual(response.status_code, 200, response.text)
            detail = response.json()
            if detail["status"] == status:
                return detail
            time.sleep(0.1)
        self.fail(f"Refund did not reach {status}: {detail['status']}")

    def payments(self, ticket):
        import psycopg

        with psycopg.connect(DATABASE_URL) as db:
            return db.execute("""
                SELECT amount_cents, payment_id FROM workbench_support_refund_ledger WHERE order_id = %s
            """, (ticket["order_id"],)).fetchall()

    def test_selected_order_survives_relogin_and_refund_is_idempotent(self):
        password = os.getenv("WORKBENCH_APPLICANT_PASSWORD", "apply-demo-2026")
        buyer = self.client("applicant", password)
        self.send(buyer, {"text": "换个订单"})
        state = self.send(buyer, {"text": "我的包裹到哪了？"})
        self.assertEqual([item["id"] for item in state["turns"][-1]["reply"]["choices"]], ["O-1001", "O-1002"])
        self.assertEqual(state["turns"][-1]["reply"]["decision"]["next_step"], "choose_order")

        state = self.send(buyer, {"order_id": "O-1001"})
        self.assertEqual(state["selected_order"]["id"], "O-1001")
        self.assertEqual(state["selected_order"]["paid_cents"], 12900)
        self.assertEqual(state["turns"][-1]["reply"]["decision"]["order_source"], "explicit")
        tracking = state["turns"][-1]["reply"]["tracking"]
        self.assertEqual(tracking["delivery_status"], "IN_TRANSIT")
        self.assertTrue(tracking["last_event_at"])

        buyer = self.client("applicant", password)
        response = buyer.get("/support/conversation")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), state)

        informational = self.send(buyer, {"text": "可以退款吗？"})
        self.assertEqual(informational["ticket"], state["ticket"])
        self.assertEqual(informational["turns"][-1]["reply"]["decision"], {
            "intent": "refund_info", "order_id": "O-1001", "order_source": "session", "next_step": "explain_refund",
        })
        body = {"text": "那就退吧"}
        key = str(uuid4())
        submitted = self.send(buyer, body, key)
        ticket = submitted["ticket"]
        self.assertEqual((ticket["order_id"], ticket["amount_cents"], ticket["status"]),
                         ("O-1001", 12900, "PENDING_APPROVAL"))
        self.assertEqual(submitted["turns"][-1]["reply"]["decision"]["intent"], "refund")
        self.assertEqual(submitted["turns"][-1]["reply"]["decision"]["order_source"], "session")
        self.assertEqual(self.send(buyer, body, key), submitted)
        repeated = self.send(buyer, body)
        self.assertEqual(repeated["ticket"], ticket)
        self.assertEqual(repeated["turns"][-1]["reply"]["decision"]["next_step"], "existing_refund")

        response = buyer.post("/support/messages", json={"text": "帮我看看物流"},
                              headers={**WRITE_HEADERS, "Idempotency-Key": key})
        self.assertEqual(response.status_code, 409, response.text)

        another_buyer = self.client(f"Buyer_{uuid4().hex[:12]}", "sample buyer passphrase", register=True)
        response = another_buyer.get("/support/conversation")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"selected_order": None, "ticket": None, "turns": []})
        denied = self.send(another_buyer, {"order_id": "O-1001"})
        self.assertIsNone(denied["selected_order"])
        self.assertIsNone(denied["ticket"])
        self.assertNotIn("tracking", denied["turns"][-1]["reply"])

    @unittest.skipUnless(DATABASE_URL, "Set WORKBENCH_TEST_DATABASE_URL to isolated sample PostgreSQL.")
    def test_approved_refund_is_applied_once_and_arrives_in_original_chat(self):
        buyer, reviewer, ticket, username = self.create_refund()
        non_refund = buyer.post(
            "/tasks", headers={**WRITE_HEADERS, "Idempotency-Key": str(uuid4())},
            json={"template_id": "service_health", "parameters": {"component": "api", "latency_limit_ms": "150"},
                  "reason": "验证退款待办排除运维任务"},
        )
        self.assertEqual(non_refund.status_code, 201, non_refund.text)
        inbox = reviewer.get("/tasks?scope=inbox")
        self.assertEqual(inbox.status_code, 200, inbox.text)
        self.assertIn(non_refund.json()["id"], [task["id"] for task in inbox.json()["items"]])
        refund_inbox = reviewer.get("/tasks?scope=inbox&kind=refund")
        self.assertEqual(refund_inbox.status_code, 200, refund_inbox.text)
        refund_items = refund_inbox.json()["items"]
        self.assertIn(ticket["id"], [task["id"] for task in refund_items])
        self.assertTrue(all(task["kind"] == "refund" for task in refund_items))
        self.assertEqual(buyer.get("/tasks?scope=inbox&kind=refund").status_code, 403)
        readonly = self.wait_for(reviewer, ticket, "PENDING_APPROVAL")["refund"]
        self.assertEqual(readonly["order_id"], ticket["order_id"])
        self.assertEqual(readonly["evidence"]["last_event"], "物流四天未更新")
        self.assertEqual(self.decision(buyer, ticket).status_code, 403)

        other_order = self.sample_order(username)
        snapshot = self.send(buyer, {"order_id": other_order})
        last_seen = snapshot["turns"][-1]["id"]
        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(lambda _: self.decision(reviewer, ticket), range(2)))
        self.assertEqual(sorted(response.status_code for response in responses), [200, 409])
        detail = self.wait_for(reviewer, ticket, "SUCCEEDED")
        self.assertEqual(detail["run_count"], 1)
        self.assertEqual(detail["result"]["amount_cents"], 15700)
        reviewed = reviewer.get("/tasks?scope=reviewed&kind=refund")
        self.assertEqual(reviewed.status_code, 200, reviewed.text)
        self.assertIn(ticket["id"], [task["id"] for task in reviewed.json()["items"]])
        observed = buyer.get("/support/conversation").json()
        self.assertEqual(observed["selected_order"]["id"], other_order)
        success = [turn for turn in observed["turns"] if "已完成模拟退款" in turn["reply"]["text"]]
        self.assertEqual(len(success), 1)
        self.assertIsNone(success[0]["buyer_message"])
        self.assertIn(ticket["order_id"], success[0]["reply"]["text"])

        with buyer.stream("GET", "/support/conversation/events",
                          headers={"Last-Event-ID": str(last_seen)}) as stream:
            self.assertEqual(stream.status_code, 200)
            events = (int(line[4:]) for line in stream.iter_lines() if line.startswith("id: "))
            first = next(events)
            self.assertGreater(first, last_seen)
            if first != success[0]["id"]:
                self.assertEqual(next(events), success[0]["id"])

        self.send(buyer, {"order_id": ticket["order_id"]})
        repeated = self.send(buyer, {"text": "那就退吧"})["ticket"]
        self.assertEqual(repeated, {**ticket, "status": "SUCCEEDED"})
        self.assertEqual([(amount, str(payment_id)) for amount, payment_id in self.payments(ticket)],
                         [(15700, detail["result"]["payment_id"])])

    @unittest.skipUnless(DATABASE_URL, "Set WORKBENCH_TEST_DATABASE_URL to isolated sample PostgreSQL.")
    def test_rejected_refund_reports_reason_without_creating_payment(self):
        buyer, reviewer, ticket, _ = self.create_refund()
        response = self.decision(reviewer, ticket, approved=False)
        self.assertEqual(response.status_code, 200, response.text)
        snapshot = buyer.get("/support/conversation").json()
        self.assertEqual(snapshot["ticket"]["status"], "REJECTED")
        self.assertIn("这笔订单需补充配送证明", snapshot["turns"][-1]["reply"]["text"])
        self.assertEqual(self.payments(ticket), [])

    @unittest.skipUnless(DATABASE_URL, "Set WORKBENCH_TEST_DATABASE_URL to isolated sample PostgreSQL.")
    def test_delivery_change_after_submission_pauses_refund(self):
        import psycopg

        buyer, reviewer, ticket, _ = self.create_refund()
        with psycopg.connect(DATABASE_URL) as db:
            db.execute("""
                UPDATE workbench_support_orders
                SET delivery_status = 'DELIVERED', last_event = '包裹已签收', last_event_at = now()
                WHERE id = %s
            """, (ticket["order_id"],))
        response = self.decision(reviewer, ticket)
        self.assertEqual(response.status_code, 200, response.text)
        detail = self.wait_for(reviewer, ticket, "NEEDS_CONFIRMATION")
        self.assertEqual(detail["result"]["last_event"], "包裹已签收")
        snapshot = buyer.get("/support/conversation").json()
        self.assertEqual(snapshot["ticket"]["status"], "NEEDS_CONFIRMATION")
        self.assertIn("重新核对时发现包裹已签收", snapshot["turns"][-1]["reply"]["text"])
        self.assertEqual(self.payments(ticket), [])
