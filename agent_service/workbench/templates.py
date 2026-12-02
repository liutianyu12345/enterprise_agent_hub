"""Versioned template catalog. The checks operate on controlled staging samples."""

from copy import deepcopy

VERSION = 1
COMPONENTS = {
    "api": {"log_level": "INFO", "debug": False, "healthy": True, "latency_ms": 42},
    "worker": {"log_level": "WARN", "debug": False, "healthy": True, "latency_ms": 128},
}

TARGET = {
    "key": "component",
    "label": "测试环境服务",
    "options": [{"value": "api", "label": "API 服务"}, {"value": "worker", "label": "任务 Worker"}],
    "default": "api",
}

TEMPLATES = {
    "service_health": {
        "name": "服务健康检查",
        "description": "按设定阈值检查测试环境服务的状态与响应耗时。",
        "approval": "检查会读取测试服务的状态样本，由值班审批人确认检查范围后运行。",
        "expected": "输出可用状态、测得耗时、阈值和每项检查结论。",
        "fields": [TARGET, {
            "key": "latency_limit_ms", "label": "耗时上限",
            "options": [{"value": str(value), "label": f"{value} ms"} for value in (50, 150, 300)],
            "default": "150",
        }],
    },
    "config_check": {
        "name": "测试环境配置检查",
        "description": "核对服务配置样本的日志级别与调试开关。",
        "approval": "检查会读取测试环境配置样本，由值班审批人确认服务范围后运行。",
        "expected": "逐项输出日志级别与调试开关的预期值、观察值和结论。",
        "fields": [TARGET, {
            "key": "log_level", "label": "预期日志级别",
            "options": [{"value": value, "label": value} for value in ("INFO", "WARN")],
            "default": "INFO",
        }],
    },
}


def catalog() -> list[dict]:
    return [{"id": key, "version": VERSION, **deepcopy(template)} for key, template in TEMPLATES.items()]


def prepare(template_id: str, parameters: dict[str, str]) -> tuple[dict, dict]:
    template = TEMPLATES.get(template_id)
    if not template:
        raise ValueError("请选择受支持的任务模板。")

    if set(parameters) != {field["key"] for field in template["fields"]}:
        raise ValueError("请填写模板要求的参数。")
    labels = {}
    for field in template["fields"]:
        options = {option["value"]: option["label"] for option in field["options"]}
        value = parameters[field["key"]]
        if value not in options:
            raise ValueError(f"{field['label']}超出允许范围。")
        labels[field["label"]] = options[value]

    return template, {
        "checks": [
            {"label": "参数校验", "detail": "必填项齐全，参数符合模板允许值。"},
            {"label": "执行范围", "detail": f"测试环境 · {labels[TARGET['label']]} · 只读样本"},
        ],
        "parameters": labels,
        "risk": template["approval"],
        "expected": template["expected"],
    }


def execute(template_id: str, version: int, parameters: dict[str, str]) -> dict:
    if version != VERSION or template_id not in TEMPLATES:
        raise ValueError("当前执行环境缺少对应的模板版本。")
    sample = COMPONENTS[parameters["component"]]
    if template_id == "service_health":
        limit = int(parameters["latency_limit_ms"])
        checks = [
            {"label": "可用状态", "observed": "可用" if sample["healthy"] else "不可用",
             "expected": "可用", "passed": sample["healthy"]},
            {"label": "响应耗时", "observed": f"{sample['latency_ms']} ms",
             "expected": f"≤ {limit} ms", "passed": sample["latency_ms"] <= limit},
        ]
    else:
        expected = parameters["log_level"]
        checks = [
            {"label": "日志级别", "observed": sample["log_level"], "expected": expected,
             "passed": sample["log_level"] == expected},
            {"label": "调试开关", "observed": "开启" if sample["debug"] else "关闭",
             "expected": "关闭", "passed": not sample["debug"]},
        ]
    return {"passed": all(check["passed"] for check in checks), "checks": checks, "source": "内置测试环境样本"}
