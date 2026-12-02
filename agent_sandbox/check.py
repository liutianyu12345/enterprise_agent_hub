"""Apply an allowlisted replica patch to a temporary local test object."""

import json
import os
import sys
from pathlib import Path


def isolation():
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
    root = next(line.split()[5].split(",") for line in Path("/proc/self/mountinfo").read_text().splitlines()
                if line.split()[4] == "/")
    return {
        "uid": os.getuid(),
        "interfaces": sorted(os.listdir("/sys/class/net")),
        "root_read_only": "ro" in root,
        "effective_capabilities": int(status["CapEff"].strip(), 16),
        "no_new_privileges": status["NoNewPrivs"].strip() == "1",
        "temporary_workspace": str(Path.cwd()).startswith("/tmp/rehearsal-"),
    }


def check(request):
    proof = isolation()
    if not (proof["uid"] != 0 and proof["interfaces"] == ["lo"] and proof["root_read_only"]
            and proof["effective_capabilities"] == 0 and proof["no_new_privileges"] and proof["temporary_workspace"]):
        return {"status": "UNAVAILABLE", "code": "ISOLATION", "output": "容器未满足预演隔离条件。", "isolation": proof}

    mode, resource = request["action"], request["resource"]
    def output(status, code, message, **data):
        return {"status": status, "code": code, "output": message, "isolation": proof, **data}

    if mode not in ("scale", "inspect") or resource["environment"] != "staging" or resource["service"] != "order-service":
        return output("FAILED", "TARGET", "目标不在隔离测试资源范围。")
    target = Path("object.json")
    target.write_text(json.dumps(resource), encoding="utf-8")
    initial = json.loads(target.read_text(encoding="utf-8"))
    if mode == "inspect":
        return output("PASSED", "INSPECT", "只读检查通过，样本对象可读取。", before=initial["replicas"],
                      after=initial["replicas"])
    manifest = request["manifest"]
    expected = {
        "apiVersion": "apps/v1", "kind": "Deployment",
        "metadata": {"name": "order-service", "namespace": "staging", "labels": {"monitoring": "enabled"}},
        "spec": {"replicas": request["replicas"]},
    }
    if manifest != expected or type(request["replicas"]) is not int or request["replicas"] < 1:
        return output("FAILED", "PATCH_SCHEMA", "补丁不符合隔离检查器接受的字段。")
    if request["replicas"] > initial["replica_quota"]:
        return output("FAILED", "QUOTA", "样本配额不足，请核对或修改变更目标。",
                      requested=request["replicas"], quota=initial["replica_quota"])
    modified = {**initial, "replicas": manifest["spec"]["replicas"]}
    target.write_text(json.dumps(modified), encoding="utf-8")
    after = json.loads(target.read_text(encoding="utf-8"))["replicas"]
    return output("PASSED", "APPLIED_TO_SAMPLE", "补丁已应用到隔离目录中的本地资源副本。",
                  before=initial["replicas"], after=after)


print(json.dumps(check(json.load(sys.stdin)), ensure_ascii=False))
