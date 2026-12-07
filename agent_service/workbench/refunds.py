"""Recheck approved refund cases and record local simulated payments."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from .events import record_event
from .support import notify_buyer
from .support_graph import POLICY_VERSION, STALL_HOURS


async def refund_outcome(db, task):
    result = {"kind": "refund", "source": "本地模拟退款"}
    order_id = task["order_id"]
    if task["overdue"]:
        return "TIMED_OUT", "退款执行超时，请等待客服核对。", result
    if not task["approved"] or task["policy_version"] != POLICY_VERSION:
        return "NEEDS_CONFIRMATION", "退款审批或规则状态需要客服核对。", result

    order = await (await db.execute("""
        SELECT delivery_status, paid_cents, last_event, last_event_at,
            last_event_at <= clock_timestamp() - %s * interval '1 hour' AS stalled
        FROM workbench_support_orders WHERE id = %s AND buyer = %s FOR UPDATE
    """, (STALL_HOURS, order_id, task["buyer"]))).fetchone()
    payment = await (await db.execute("""
        SELECT refund_id, payment_id, amount_cents FROM workbench_support_refund_ledger WHERE order_id = %s
    """, (order_id,))).fetchone()
    if payment:
        return payment_outcome(task, payment, result)
    if not order or order["paid_cents"] != task["amount_cents"]:
        return "NEEDS_CONFIRMATION", "订单的实付金额或归属发生变化，本次退款待客服核对。", result

    result.update(delivery_status=order["delivery_status"], last_event=order["last_event"],
                  last_event_at=order["last_event_at"].isoformat())
    if order["delivery_status"] != "IN_TRANSIT":
        return "NEEDS_CONFIRMATION", "重新核对时发现包裹已签收，本次退款待客服核对。", result
    if not order["stalled"]:
        return "NEEDS_CONFIRMATION", "重新核对时发现物流已有更新，本次退款待客服核对。", result

    payment = await (await db.execute("""
        INSERT INTO workbench_support_refund_ledger (order_id, refund_id, payment_id, amount_cents)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (order_id) DO NOTHING
        RETURNING refund_id, payment_id, amount_cents
    """, (order_id, task["id"], uuid4(), task["amount_cents"]))).fetchone()
    return payment_outcome(task, payment, result)


def payment_outcome(task, payment, result):
    if not payment or (payment["refund_id"], payment["amount_cents"]) != (task["id"], task["amount_cents"]):
        return "NEEDS_CONFIRMATION", "已有退款记录，本次申请待客服核对。", result
    amount = payment["amount_cents"]
    result.update(payment_id=str(payment["payment_id"]), amount_cents=amount)
    return "SUCCEEDED", f"已完成模拟退款 ¥{amount // 100}.{amount % 100:02d}。", result


async def run_refund(pool, job):
    async with pool.connection() as db:
        task = await (await db.execute("""
            SELECT t.id, r.buyer, r.order_id, r.amount_cents, r.policy_version,
                t.deadline_at <= clock_timestamp() AS overdue, (approval.decision = 'approve') AS approved
            FROM workbench_tasks t JOIN workbench_support_refunds r ON r.id = t.id
            LEFT JOIN workbench_reviews approval ON approval.task_id = t.id AND approval.version = 0
                AND approval.reviewer = t.reviewer
            WHERE t.id = %s AND t.kind = 'refund' AND t.status = 'RUNNING'
                AND t.worker_token = %s AND t.lease_until > clock_timestamp()
            FOR UPDATE OF t
        """, (job["id"], job["worker_token"]))).fetchone()
        if not task:
            return

        # Buyer turns can select this order, so lock the conversation before its order row.
        await db.execute("SELECT buyer FROM workbench_support_conversations WHERE buyer = %s FOR UPDATE",
                         (task["buyer"],))
        status, message, result = await refund_outcome(db, task)
        result["outcome"] = message
        await db.execute("""
            UPDATE workbench_tasks SET status = %s, result = %s, worker_token = NULL, lease_until = NULL,
                updated_at = clock_timestamp(), finished_at = clock_timestamp()
            WHERE id = %s
        """, (status, Jsonb(result), task["id"]))
        await record_event(db, task["id"], "system", status, status, message)
        await notify_buyer(db, task["id"], message)
