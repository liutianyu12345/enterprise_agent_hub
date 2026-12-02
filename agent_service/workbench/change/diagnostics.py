"""Run registered read-only tools and ground diagnostics in returned evidence."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from .planner import fixture_extract, messages
from .policy import ENVIRONMENT, SERVICE, authorized


class ReadConfiguration(BaseModel):
    """Read replica configuration and monitoring metadata for a staging service."""
    model_config = ConfigDict(extra="forbid", strict=True)
    environment: Literal["staging"]
    service: Literal["order-service"]


class ReadEvents(ReadConfiguration):
    """Read the recorded Kubernetes event sample for a staging service."""


TOOLS = {tool.__name__: tool for tool in (ReadConfiguration, ReadEvents)}
THRESHOLD_SOURCE = "OPS-05 v1.0 §2.3"


async def collect(query, tenant, actor_role, read_resource, model=None):
    intent = fixture_extract(query)
    environment, service = intent.environment, intent.service or SERVICE
    if actor_role not in {"applicant", "approver"} or not authorized(tenant, environment, service):
        raise PermissionError("诊断范围限定为当前租户登记的测试环境订单服务。")

    scope = {"environment": environment, "service": service}
    if model:
        response = await model.bind_tools(list(TOOLS.values())).ainvoke(messages(
            "请为发布前检查选择 ReadConfiguration 和 ReadEvents 两个只读工具。工具参数必须使用给定的范围。",
            {"request": query, "scope": scope},
        ))
        calls = response.tool_calls[:4]
    else:
        # The fixture follows the same function-call contract and dispatcher as a model.
        calls = [{"name": name, "args": scope} for name in TOOLS]

    evidence = []
    seen = set()
    for call in calls:
        name = call.get("name")
        if name in seen:
            continue
        seen.add(name)
        item = {"tool": name, "source": "PostgreSQL 本地测试资源", "source_mode": "fixture",
                "collected_at": datetime.now(timezone.utc).isoformat(), "status": "DENIED"}
        try:
            args = TOOLS[name].model_validate(call.get("args"))
        except (KeyError, ValidationError):
            evidence.append(item)
            continue
        if authorized(tenant, args.environment, args.service):
            row = await read_resource(tenant, args.environment, args.service)
            if row:
                data = ({k: row[k] for k in ("replicas", "monitoring", "replica_quota", "revision")}
                        if name == "ReadConfiguration" else {"events": row["events"]})
                item.update(status="OK", data=data, observed_at=row["observed_at"])
            else:
                item["status"] = "UNAVAILABLE"
        evidence.append(item)

    for name in TOOLS.keys() - seen:
        evidence.append({"tool": name, "source": "PostgreSQL 本地测试资源", "source_mode": "fixture",
                         "status": "NOT_CALLED", "collected_at": datetime.now(timezone.utc).isoformat()})
    observed = []
    for item in evidence:
        if item["status"] != "OK":
            continue
        data = item["data"]
        if item["tool"] == "ReadConfiguration":
            observed.append({"evidence": item["tool"], "metric": "配置副本数", "actual": data["replicas"],
                             "threshold": "≥ 3", "source": THRESHOLD_SOURCE, "abnormal": data["replicas"] < 3})
        else:
            failures = sum(event["count"] for event in data["events"] if event["reason"] == "FailedScheduling")
            observed.append({"evidence": item["tool"], "metric": "调度失败事件计数", "actual": failures,
                             "threshold": "= 0", "source": THRESHOLD_SOURCE, "abnormal": failures > 0})
    return {
        "scope": scope, "model_source": "model" if model else "fixture",
        "evidence": evidence, "observations": observed,
        "hypotheses": [{"description": "可能有资源调度约束或容量不足，需核对服务和节点的实际事件。",
                        "status": "待验证", "evidence": "ReadEvents"}] if any(
                            finding["abnormal"] and finding["evidence"] == "ReadEvents" for finding in observed
                        ) else [],
        "recommendation": "先审批一份只读复查计划，核对当前订单服务配置和调度记录。",
        "promotable": bool(observed),
    }
