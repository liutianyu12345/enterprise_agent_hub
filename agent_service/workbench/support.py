"""Store sample support turns and submit refunds to the review queue."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from .events import record_event
from .support_graph import POLICY_VERSION, STALL_HOURS, support_graph


class MessageConflict(Exception):
    pass


async def read_conversation(db, buyer):
    row = await (await db.execute("""
        SELECT
            CASE WHEN o.id IS NOT NULL THEN jsonb_build_object(
                'id', o.id, 'title', o.title, 'paid_cents', o.paid_cents,
                'delivery_status', o.delivery_status, 'last_event', o.last_event, 'last_event_at', o.last_event_at
            ) END AS selected_order,
            CASE WHEN r.id IS NOT NULL THEN jsonb_build_object(
                'id', r.id, 'order_id', r.order_id, 'amount_cents', r.amount_cents, 'status', t.status
            ) END AS ticket,
            COALESCE((
                SELECT jsonb_agg(message ORDER BY message.id)
                FROM (
                    SELECT id, buyer_message, reply FROM workbench_support_turns
                    WHERE buyer = c.buyer ORDER BY id DESC LIMIT 50
                ) message
            ), '[]'::jsonb) AS turns
        FROM workbench_support_conversations c
        LEFT JOIN workbench_support_orders o ON o.buyer = c.buyer AND o.id = c.selected_order_id
        LEFT JOIN workbench_support_refunds r ON r.buyer = c.buyer AND r.order_id = c.selected_order_id
        LEFT JOIN workbench_tasks t ON t.id = r.id
        WHERE c.buyer = %s
    """, (buyer,))).fetchone()
    return row or {"selected_order": None, "ticket": None, "turns": []}


async def conversation_events_after(pool, buyer, cursor):
    async with pool.connection() as db:
        events = await (await db.execute("""
            SELECT id FROM workbench_support_turns WHERE buyer = %s AND id > %s ORDER BY id LIMIT 50
        """, (buyer, cursor))).fetchall()
    return {"events": events}


async def notify_buyer(db, task_id, text):
    # Serialize with buyer turns so SSE cursors follow commit order in this conversation.
    refund = await (await db.execute("""
        SELECT r.buyer, r.order_id
        FROM workbench_support_refunds r JOIN workbench_support_conversations c ON c.buyer = r.buyer
        WHERE r.id = %s FOR UPDATE OF c
    """, (task_id,))).fetchone()
    if refund:
        await db.execute("""
            INSERT INTO workbench_support_turns (buyer, reply) VALUES (%s, %s)
        """, (refund["buyer"], Jsonb({"text": f"订单 {refund['order_id']} {text}"})))


async def record_refund(db, buyer, order, text):
    evidence = {
        "delivery_status": order["delivery_status"],
        "last_event": order["last_event"],
        "last_event_at": order["last_event_at"],
        "minimum_stall_hours": STALL_HOURS,
    }
    created = await (await db.execute("""
        INSERT INTO workbench_support_refunds
            (id, buyer, order_id, amount_cents, policy_version, buyer_request, evidence)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (order_id) DO NOTHING
        RETURNING id
    """, (uuid4(), buyer, order["id"], order["paid_cents"], POLICY_VERSION, text, Jsonb(evidence)))).fetchone()
    if created:
        await db.execute("""
            INSERT INTO workbench_tasks (
                id, applicant, reviewer, submission_key, template_id, template_version, template_name,
                parameters, reason, preflight, status, kind
            ) VALUES (%s, %s, 'approver', %s, 'delivery_stall_refund', 1, '物流停滞退款',
                      '{}'::jsonb, %s, '{}'::jsonb, 'PENDING_APPROVAL', 'refund')
        """, (created["id"], buyer, uuid4(), text))
        await record_event(db, created["id"], buyer, "SUBMITTED", "PENDING_APPROVAL", "买家已提交物流停滞退款工单。")
        return {"text": f"订单 {order['id']} 的退款工单已提交，正在等待客服审核。"}, True
    return {"text": f"订单 {order['id']} 已有一笔退款工单，可以在当前订单下查看。"}, False


def describe_turn(state, previous_order_id, reply, refund_created):
    order_id = state["selected_order_id"]
    order_source = "none"
    if order_id:
        if state["requested_order_id"]:
            order_source = "explicit"
        else:
            order_source = "session" if order_id == previous_order_id else "single_order"

    if refund_created is not None:
        next_step = "refund_review" if refund_created else "existing_refund"
    elif reply.get("choices"):
        next_step = "choose_order"
    elif reply.get("tracking"):
        next_step = "show_tracking"
    elif state.get("order") and state["action"] in {"refund_info", "refund"}:
        next_step = "explain_refund"
    else:
        next_step = "reply"
    return {
        "intent": state["action"] or "unknown", "order_id": order_id,
        "order_source": order_source, "next_step": next_step,
    }


async def send_message(db, buyer, key, message):
    # Make conversation state, the user turn, and any new refund case commit together.
    await db.execute("""
        INSERT INTO workbench_support_conversations (buyer) VALUES (%s) ON CONFLICT (buyer) DO NOTHING
    """, (buyer,))
    conversation = await (await db.execute("""
        SELECT selected_order_id, pending_action FROM workbench_support_conversations
        WHERE buyer = %s FOR UPDATE
    """, (buyer,))).fetchone()
    existing = await (await db.execute("""
        SELECT input FROM workbench_support_turns WHERE buyer = %s AND request_key = %s
    """, (buyer, key))).fetchone()
    if existing:
        if existing["input"] != message:
            raise MessageConflict("消息标识已被另一条消息使用。")
        return await read_conversation(db, buyer)

    orders = await (await db.execute("""
        SELECT id, title, paid_cents, delivery_status, last_event, last_event_at,
            last_event_at <= now() - %s * interval '1 hour' AS stalled
        FROM workbench_support_orders WHERE buyer = %s ORDER BY id
    """, (STALL_HOURS, buyer))).fetchall()
    for order in orders:
        order["last_event_at"] = order["last_event_at"].isoformat()

    text = message.get("text", "")
    selection = message.get("order_id")
    state = await support_graph.ainvoke({
        **conversation, "orders": orders, "text": text, "requested_order_id": selection,
    })
    order = state.get("refund_order")
    reply, refund_created = await record_refund(db, buyer, order, text) if order else (state["reply"], None)
    reply["decision"] = describe_turn(state, conversation["selected_order_id"], reply, refund_created)
    await db.execute("""
        UPDATE workbench_support_conversations SET selected_order_id = %s, pending_action = %s WHERE buyer = %s
    """, (state["selected_order_id"], state["pending_action"], buyer))
    await db.execute("""
        INSERT INTO workbench_support_turns (buyer, request_key, input, buyer_message, reply)
        VALUES (%s, %s, %s, %s, %s)
    """, (buyer, key, Jsonb(message), f"选择订单 {selection}" if selection else text, Jsonb(reply)))
    return await read_conversation(db, buyer)
