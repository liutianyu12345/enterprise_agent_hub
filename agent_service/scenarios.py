"""电商订单运营的内置样本和只读分析。"""

from collections import Counter
from textwrap import dedent
from typing import Literal

ScenarioID = Literal["reconciliation", "order_close", "payment_incidents"]

# 订单号、业务状态、应收金额（分）、滞留天数
ORDERS = (
    ("O-1001", "已支付", 12900, 1),
    ("O-1002", "已支付", 8900, 2),
    ("O-1003", "已支付", 25900, 1),
    ("O-1004", "待支付", 6900, 12),
    ("O-1005", "待支付", 15900, 9),
    ("O-1006", "待支付", 4900, 3),
)
PAYMENTS = {"O-1001": 12900, "O-1002": 7900}
FAILURES = ("渠道超时", "签名失败", "渠道超时", "余额不足", "渠道超时")

SCRIPT_PREVIEWS = {
    "reconciliation": dedent('''\
        from agent_service.scenarios import ORDERS, PAYMENTS

        for order_id, status, expected, _ in ORDERS:
            if status == "已支付" and PAYMENTS.get(order_id) != expected:
                print(order_id, expected, PAYMENTS.get(order_id))
    ''').strip(),
    "order_close": dedent('''\
        from agent_service.scenarios import ORDERS

        for order_id, status, _, age_days in ORDERS:
            if status == "待支付" and age_days >= 7:
                print(order_id, age_days)
    ''').strip(),
    "payment_incidents": dedent('''\
        from collections import Counter
        from agent_service.scenarios import FAILURES

        for reason, count in Counter(FAILURES).most_common():
            print(reason, count)
    ''').strip(),
}


def reconciliation_report() -> str:
    paid = [order for order in ORDERS if order[1] == "已支付"]
    differences = []
    for order_id, _, expected, _ in paid:
        received = PAYMENTS.get(order_id)
        if received is None:
            differences.append(f"{order_id} 缺少支付流水，应收 ¥{expected / 100:.2f}")
        elif received != expected:
            differences.append(
                f"{order_id} 金额不符，应收 ¥{expected / 100:.2f}，实收 ¥{received / 100:.2f}"
            )
    return "\n".join([
        f"已核对 {len(paid)} 笔已支付订单，发现 {len(differences)} 笔差异。",
        *differences,
        "处理建议：将差异订单交运营复核，并补查支付渠道流水。",
    ])


def order_close_report() -> str:
    candidates = [order for order in ORDERS if order[1] == "待支付" and order[3] >= 7]
    return "\n".join([
        f"样本中有 {len(candidates)} 笔待支付订单滞留至少 7 天。",
        *(f"{order_id} 滞留 {age_days} 天" for order_id, _, _, age_days in candidates),
        "评估范围：只读样本。订单状态和资金流水均保持原值。",
    ])


def payment_incidents_report() -> str:
    return "\n".join([
        f"样本共 {len(FAILURES)} 条支付异常记录。",
        *(f"{reason}：{count} 次" for reason, count in Counter(FAILURES).most_common()),
        "处理建议：优先排查支付渠道超时并跟踪重试结果。",
    ])


REPORTS = {
    "reconciliation": reconciliation_report,
    "order_close": order_close_report,
    "payment_incidents": payment_incidents_report,
}
