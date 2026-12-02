"""Review rules and versioned policy retrieval for the registered staging operations."""

import hashlib
import json
import math
from collections import defaultdict

import jieba
import yaml
from rank_bm25 import BM25Okapi

TENANT = "demo"
ENVIRONMENT = "staging"
SERVICE = "order-service"
MAX_REPLICAS = 10

POLICIES = (
    ("OPS-01", "2.1", "§2.1", "scope", "staging/order-service", "发布前检查和扩容仅允许测试环境订单服务。"),
    ("OPS-02", "1.4", "§3.2", "limit", "1–10", "订单服务扩容的副本数在 1 到 10 之间，并须符合目标资源配额。"),
    ("OPS-03", "2.0", "§4.1", "monitoring", "enabled", "扩容草案必须保留 monitoring=enabled 监控标签。"),
    ("OPS-04", "1.2", "§5.1", "approval", "dry-run+review", "预演应通过，审批人复核变更范围、预计影响和剩余风险。"),
    ("OPS-05", "1.0", "§2.3", "diagnostic", "replicas>=3;FailedScheduling=0",
     "发版前检查要求副本配置至少为 3，并核对调度失败事件。"),
)


def _vector(text):
    values = [0.0] * 256
    text = "".join(text.lower().split())
    for i in range(len(text)):
        token = text[i:i + 2].encode()
        bucket = hashlib.blake2s(token, digest_size=2).digest()
        values[bucket[0]] += 1 if bucket[1] & 1 else -1
    norm = math.sqrt(sum(value * value for value in values)) or 1
    return [value / norm for value in values]


def retrieve(query, action, policies=None):
    policies = POLICIES if policies is None else policies
    if not policies:
        return [], ["缺少可用的规范目录。"]
    query = query + (" 测试环境 订单服务 扩容 监控标签 预演 审批" if action == "scale" else " 发布前 配置 检查 测试环境 审批")
    vectors = [_vector(p[-1]) for p in policies]
    query_vector = _vector(query)
    dense = [sum(a * b for a, b in zip(query_vector, vector)) for vector in vectors]
    corpus = [list(jieba.cut(p[-1].lower())) for p in policies]
    sparse = BM25Okapi(corpus).get_scores(list(jieba.cut(query.lower())))
    fused = defaultdict(float)
    for scores in (sparse, dense):
        for rank, idx in enumerate(sorted(range(len(policies)), key=lambda i: scores[i], reverse=True), 1):
            fused[idx] += 1 / (60 + rank)
    refs = [
        {"id": p[0], "version": p[1], "clause": p[2], "key": p[3], "value": p[4],
         "summary": p[5], "rrf_score": round(fused[i], 5)}
        for i in sorted(fused, key=fused.get, reverse=True) for p in (policies[i],)
    ]
    required = {"scope", "approval"} | ({"limit", "monitoring"} if action == "scale" else {"diagnostic"})
    values = defaultdict(set)
    for reference in refs:
        values[reference["key"]].add(reference["value"])
    issues = [f"缺少必需规范条款 {key}。" for key in sorted(required - values.keys())]
    issues += [f"规范条款 {key} 的版本约束冲突，需人工复核。" for key in sorted(values) if len(values[key]) > 1]
    return refs, issues


def authorized(tenant, environment, service):
    return (tenant, environment, service) == (TENANT, ENVIRONMENT, SERVICE)


def fingerprint(material):
    canonical = json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def render(plan):
    if plan.action != "scale" or not authorized(TENANT, plan.environment, plan.service):
        return ""
    return yaml.safe_dump({
        "apiVersion": "apps/v1", "kind": "Deployment",
        "metadata": {"name": SERVICE, "namespace": ENVIRONMENT, "labels": {"monitoring": "enabled"}},
        "spec": {"replicas": plan.replicas},
    }, sort_keys=False)


def static_checks(plan, manifest, tenant, norm_issues):
    def check(code, location, valid, reason):
        return {"id": code, "severity": "BLOCK" if not valid else "INFO",
                "path": location, "passed": valid, "reason": reason}

    scope = authorized(tenant, plan.environment, plan.service)
    checks = [
        check("SCOPE-01", "environment/service", scope, "目标须为当前租户登记的测试环境订单服务。"),
        check("TIME-01", "timeout_seconds", 5 <= plan.timeout_seconds <= 120, "超时须在 5–120 秒内。"),
        check("POLICY-01", "references", not norm_issues,
              "必需规范齐全且一致。" if not norm_issues else " ".join(norm_issues)),
    ]
    if plan.action == "scale":
        try:
            parsed = yaml.safe_load(manifest) if manifest else None
        except yaml.YAMLError:
            parsed = None
        expected = {
            "apiVersion": "apps/v1", "kind": "Deployment",
            "metadata": {"name": SERVICE, "namespace": ENVIRONMENT, "labels": {"monitoring": "enabled"}},
            "spec": {"replicas": plan.replicas},
        }
        checks.extend([
            check("SCALE-01", "spec.replicas", plan.replicas is not None and 1 <= plan.replicas <= MAX_REPLICAS,
                  "扩容目标副本数须在 1–10 之间。"),
            check("K8S-01", "manifest", parsed == expected, "草案必须匹配受控 Deployment 补丁 Schema。"),
            check("MON-01", "metadata.labels.monitoring",
                  bool(parsed and isinstance(parsed, dict)
                       and parsed.get("metadata", {}).get("labels", {}).get("monitoring") == "enabled"),
                  "扩容草案须携带监控标签。"),
            check("DENY-01", "manifest", parsed == expected,
                  "补丁只允许登记字段，禁止附加权限、命令、镜像和主机配置。"),
        ])
    return checks
