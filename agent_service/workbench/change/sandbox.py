"""Exchange structured dry-runs with the isolated Compose worker."""

import asyncio
import json
import os
import time
from pathlib import Path
from uuid import uuid4


async def rehearse(payload):
    setting = os.getenv("WORKBENCH_SANDBOX_DIR")
    unavailable = {"status": "UNAVAILABLE", "code": "WORKER", "output": "隔离预演环境不可用。"}
    if not setting:
        return unavailable
    root = Path(setting)
    token = uuid4()
    request = root / f"{token}.request.json"
    temporary = root / f"{token}.upload"
    result = root / f"{token}.result.json"
    try:
        if time.time() - (root / "ready").stat().st_mtime > 6:
            return unavailable
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temporary.replace(request)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + min(20, payload["timeout_seconds"])
        while loop.time() < deadline:
            if result.exists():
                return json.loads(result.read_text(encoding="utf-8"))
            await asyncio.sleep(0.15)
        return {"status": "TIMED_OUT", "code": "WAIT_TIMEOUT", "output": "等待隔离容器预演结果超时。"}
    except (OSError, ValueError):
        return unavailable
    finally:
        for path in (temporary, request, result):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
