"""Route one turn of the sample order support conversation."""

import re
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph

STALL_HOURS = 72
POLICY_VERSION = "delivery-stall-v1"
ORDER_NUMBER = re.compile(r"(?<![a-z0-9])O-[0-9]{4,12}(?![a-z0-9])", re.IGNORECASE)
TRACKING = re.compile(r"物流|快递|包裹|运单|到哪|在哪|没更新|没动|没收到|到货|配送|发货|查.*订单|换.*订单")
SWITCH_ORDER = re.compile(r"换.*订单|换一笔|选其他订单|重新选")
REFUND = re.compile(r"退款|退钱|退了|退掉|退一下|退吧|(?:(?:给|帮|替)我|我要|我想|直接|申请|确认)退")
NEGATED_REFUND = re.compile(r"不(?:要|用|想|必|准备|打算|申请)?退|别退|取消退款|先不.*退|(?:没|未)有?退款")
REFUND_QUESTION = re.compile(r"[?？]|能否|能不能|可以|怎么|如何|是否|什么时候|多久|退多少|进度|状态|吗|么")
REFUND_REQUEST = re.compile(
    r"(?:(?:那就|那|就)\s*)?(?:(?:麻烦|请|直接|我想|我要|我确认|确认)\s*)?"
    r"(?:(?:帮我|给我|替我)\s*)?(?:(?:申请|办理)\s*)?退(?:款|钱|掉|一下|了)?(?:吧|好了|就行)?"
)
Action = Literal["tracking", "refund_info", "refund"]


class Order(TypedDict):
    id: str
    title: str
    paid_cents: int
    delivery_status: str
    last_event: str
    last_event_at: str
    stalled: bool


class SupportState(TypedDict, total=False):
    text: str
    requested_order_id: str | None
    orders: list[Order]
    selected_order_id: str | None
    pending_action: Action | None
    action: Action | None
    order: Order | None
    reply: dict
    refund_order: Order


def interpret(state: SupportState) -> dict:
    text = state["text"]
    order_number = ORDER_NUMBER.search(text)
    requested = state["requested_order_id"] or (order_number[0].upper() if order_number else None)
    if not requested and SWITCH_ORDER.search(text):
        return {"action": "tracking", "requested_order_id": None, "selected_order_id": None}
    action = None
    if REFUND.search(text) and not NEGATED_REFUND.search(text):
        intent_text = ORDER_NUMBER.sub("", text).strip().removeprefix("订单").strip(" ，,：:。！!")
        action = "refund" if REFUND_REQUEST.fullmatch(intent_text) and not REFUND_QUESTION.search(text) else "refund_info"
    elif TRACKING.search(text):
        action = "tracking"
    elif requested:
        action = "refund_info" if state["pending_action"] in {"refund_info", "refund"} else "tracking"
    return {"action": action, "requested_order_id": requested}


def resolve_order(state: SupportState) -> dict:
    action = state["action"]
    orders = state["orders"]
    if not action:
        return {"reply": {"text": "我可以帮你查物流，或登记物流停滞的退款申请。你想查哪笔订单？"}}

    requested = state["requested_order_id"]
    selected = requested or state["selected_order_id"]
    if selected:
        order = next((item for item in orders if item["id"] == selected), None)
        if order:
            return {"order": order, "selected_order_id": order["id"], "pending_action": None}
        if requested:
            return {"selected_order_id": None, "pending_action": "tracking",
                    "reply": {"text": "没有找到你可查询的这笔订单，请核对订单号。"}}

    if len(orders) == 1:
        return {"order": orders[0], "selected_order_id": orders[0]["id"], "pending_action": None}
    if not orders:
        return {"reply": {"text": "当前账号没有可查询的订单。演示订单在申请人账号下。"}, "pending_action": None}
    choices = [{"id": order["id"], "title": order["title"]} for order in orders]
    return {"reply": {"text": "你想处理哪笔订单？请选择订单。", "choices": choices}, "pending_action": action}


def tracking(state: SupportState) -> dict:
    order = state["order"]
    return {"reply": {"text": f"查到了 {order['title']}（{order['id']}）的最新物流。",
                      "tracking": {key: order[key] for key in ("delivery_status", "last_event", "last_event_at")}}}


def assess_refund(state: SupportState) -> dict:
    order = state["order"]
    if order["delivery_status"] != "IN_TRANSIT":
        text = f"订单 {order['id']} 已签收，超出了物流停滞退款的受理范围。"
    elif not order["stalled"]:
        text = f"订单 {order['id']} 的物流还未达到 {STALL_HOURS} 小时未更新的申请条件。"
    elif state["action"] == "refund_info":
        text = f"订单 {order['id']} 符合提交退款审核的条件。需要办理的话，可以回复「那就退吧」。"
    else:
        return {"refund_order": order}
    return {"reply": {"text": text}}


def after_selection(state: SupportState) -> str:
    if not state.get("order"):
        return END
    return "tracking" if state["action"] == "tracking" else "assess_refund"


graph = StateGraph(SupportState)
graph.add_node("interpret", interpret)
graph.add_node("resolve_order", resolve_order)
graph.add_node("tracking", tracking)
graph.add_node("assess_refund", assess_refund)
graph.add_edge(START, "interpret")
graph.add_edge("interpret", "resolve_order")
graph.add_conditional_edges("resolve_order", after_selection, [END, "tracking", "assess_refund"])
graph.add_edge("tracking", END)
graph.add_edge("assess_refund", END)
support_graph = graph.compile()
