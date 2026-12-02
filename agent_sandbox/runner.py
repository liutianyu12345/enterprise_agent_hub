"""Consume trusted, JSON-only requests from the dedicated rehearsal volume."""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import UUID

INBOX = Path("/exchange")


def atomic_result(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def process(path):
    token = UUID(path.name.removesuffix(".request.json"))
    raw = path.read_bytes()
    path.unlink(missing_ok=True)
    target = INBOX / f"{token}.result.json"
    if len(raw) > 32768:
        atomic_result(target, {"status": "FAILED", "code": "SIZE", "output": "预演请求过大。"})
        return
    request = json.loads(raw)
    try:
        with tempfile.TemporaryDirectory(prefix="rehearsal-") as temp:
            result = subprocess.run(
                [sys.executable, "-I", "-B", "/sandbox/check.py"],
                input=raw, cwd=temp, capture_output=True, timeout=min(5, int(request["timeout_seconds"])),
                env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"},
            )
        if result.returncode == 0:
            value = json.loads(result.stdout)
        else:
            value = {"status": "FAILED", "code": "CHECKER", "output": "隔离检查器退出异常。"}
    except subprocess.TimeoutExpired:
        value = {"status": "TIMED_OUT", "code": "CHECKER_TIMEOUT", "output": "隔离检查器超时。"}
    atomic_result(target, value)


while True:
    (INBOX / "ready").touch()
    for path in sorted(INBOX.glob("*.request.json")):
        try:
            process(path)
        except (ValueError, TypeError, KeyError, OSError):
            path.unlink(missing_ok=True)
    for path in INBOX.glob("*.result.json"):
        try:
            if time.time() - path.stat().st_mtime > 120:
                path.unlink(missing_ok=True)
        except FileNotFoundError:
            pass
    time.sleep(0.15)
