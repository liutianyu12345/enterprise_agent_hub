"""Role-scoped FastAPI endpoints and resumable SSE from committed task events."""

import asyncio
import hashlib
import hmac
import json
import os
import secrets
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, StringConstraints
from starlette.concurrency import run_in_threadpool

from agent_service.workbench.change.diagnostics import collect
from agent_service.workbench.change.jobs import planning_loop
from agent_service.workbench.change.planner import configured_model
from agent_service.workbench.change.policy import TENANT
from agent_service.workbench.change.repository import ChangeConflict, ChangeMissing
from agent_service.workbench.migrate import migrate
from agent_service.workbench.repository import Conflict, MissingTask, PAGE_SIZE, Repository, TERMINAL
from agent_service.workbench.support import MessageConflict, conversation_events_after, read_conversation, send_message
from agent_service.workbench.templates import VERSION, catalog, prepare
from agent_service.workbench.worker import worker_loop

SESSION_COOKIE = "workbench_session"
API_PATH = "/api/v1/workbench"
MAX_CURSOR = 2**63 - 1
DUMMY_SALT = secrets.token_bytes(16)


@dataclass(frozen=True)
class Account:
    username: str
    role: str
    label: str

    def public(self):
        return {"username": self.username, "role": self.role, "label": self.label}


ACCOUNTS = {
    "applicant": Account("applicant", "applicant", "申请人"),
    "approver": Account("approver", "approver", "值班审批人"),
}
RESERVED_USERNAMES = {*ACCOUNTS, "system"}


@dataclass
class Workbench:
    repository: Repository
    passwords: dict[str, str]
    secure_cookie: bool
    timeout_seconds: int
    password_slots: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(4))


@asynccontextmanager
async def lifespan(app):
    app.state.workbench = None
    url = os.getenv("WORKBENCH_DATABASE_URL")
    if not url:
        yield
        return

    passwords = {name: os.getenv(f"WORKBENCH_{name.upper()}_PASSWORD", "") for name in ACCOUNTS}
    if any(len(password) < 8 for password in passwords.values()):
        raise RuntimeError("Set both workbench account passwords (at least 8 characters).")
    step_seconds = float(os.getenv("WORKBENCH_STEP_SECONDS", "1"))
    timeout_seconds = int(os.getenv("WORKBENCH_TIMEOUT_SECONDS", "30"))
    if not (0 <= step_seconds <= 3 and 1 <= timeout_seconds <= 300):
        raise RuntimeError("Invalid workbench timing configuration.")

    async with AsyncConnectionPool(
        url, open=False, kwargs={"row_factory": dict_row, "connect_timeout": 5},
        min_size=1, max_size=8, timeout=8,
    ) as pool:
        await pool.wait(timeout=12)
        async with pool.connection() as connection:
            await migrate(connection)
        repository = Repository(pool)
        app.state.workbench = Workbench(repository, passwords, os.getenv("WORKBENCH_SECURE_COOKIE") == "1",
                                       timeout_seconds)
        worker = asyncio.create_task(worker_loop(repository, step_seconds))
        planner = asyncio.create_task(planning_loop(repository))
        try:
            yield
        finally:
            worker.cancel()
            planner.cancel()
            for running in (worker, planner):
                with suppress(asyncio.CancelledError):
                    await running
            app.state.workbench = None


async def request_policy(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if request.method == "POST" and request.headers.get("X-Workbench-Request") != "1":
        raise HTTPException(403, "缺少工作台请求标识。")


router = APIRouter(prefix=API_PATH, dependencies=[Depends(request_policy)])


def workbench(request: Request) -> Workbench:
    service = getattr(request.app.state, "workbench", None)
    if service is None:
        raise HTTPException(503, "审批工作台尚未配置 PostgreSQL。")
    return service


Service = Annotated[Workbench, Depends(workbench)]


def digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def account(request: Request, service: Service) -> Account:
    token = request.cookies.get(SESSION_COOKIE)
    session = await service.repository.get_session(digest(token)) if token else None
    if session:
        username = session["username"]
        if username in ACCOUNTS:
            return ACCOUNTS[username]
        if session["registered"]:
            return Account(username, "applicant", "申请人")
    raise HTTPException(401, "请登录审批工作台。")


CurrentAccount = Annotated[Account, Depends(account)]


def require_role(user: Account, role: str) -> None:
    if user.role != role:
        raise HTTPException(403, "当前角色没有此操作权限。")


Username = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z][A-Za-z0-9_]{2,23}$")]


class Login(BaseModel):
    username: Username
    password: SecretStr


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Username
    password: SecretStr


async def hash_password(service: Workbench, password: str, salt: bytes) -> bytes:
    async with service.password_slots:
        return await run_in_threadpool(
            hashlib.scrypt, password.encode(), salt=salt, n=2**15, r=8, p=3, dklen=32, maxmem=64 * 1024**2,
        )


class Submission(BaseModel):
    template_id: Annotated[str, StringConstraints(max_length=40)]
    parameters: dict[str, str] = Field(max_length=8)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


class Decision(BaseModel):
    approved: StrictBool
    comment: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    version: Annotated[int | None, Field(ge=1)] = None
    digest: Annotated[str | None, StringConstraints(pattern=r"^[a-f0-9]{64}$")] = None
    return_for_changes: StrictBool = False


RequestText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=800)]


class ChangeSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: RequestText | None = None
    diagnostic_id: UUID | None = None


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: RequestText
    version: Annotated[int | None, Field(ge=1)] = None
    digest: Annotated[str | None, StringConstraints(pattern=r"^[a-f0-9]{64}$")] = None


class DiagnosticRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: RequestText


class SupportText(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: RequestText


class SupportSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: Annotated[str, StringConstraints(pattern=r"^O-[0-9]{4,12}$")]


@router.get("/support/conversation")
async def support_conversation(user: CurrentAccount, service: Service):
    require_role(user, "applicant")
    async with service.repository.pool.connection() as db:
        return await read_conversation(db, user.username)


@router.get("/support/conversation/events")
async def support_events(
    request: Request, user: CurrentAccount, service: Service,
    after: Annotated[int, Query(ge=0, le=MAX_CURSOR)] = 0,
    last_event_id: Annotated[int | None, Header(alias="Last-Event-ID", ge=0, le=MAX_CURSOR)] = None,
):
    require_role(user, "applicant")
    cursor = max(after, last_event_id or 0)

    async def read_after(position):
        return await conversation_events_after(service.repository.pool, user.username, position)

    return event_stream(request, cursor, await read_after(cursor), read_after)


@router.post("/support/messages")
async def support_message(body: SupportText | SupportSelection, user: CurrentAccount, service: Service,
                          key: Annotated[UUID, Header(alias="Idempotency-Key")]):
    require_role(user, "applicant")
    try:
        async with service.repository.pool.connection() as db:
            return await send_message(db, user.username, key, body.model_dump())
    except MessageConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/ready")
async def ready(service: Service):
    async with service.repository.pool.connection() as db:
        await db.execute("SELECT 1")
    return {"status": "ok"}


@router.post("/login")
async def login(request: Request, body: Login, response: Response, service: Service):
    username = body.username.lower()
    password = body.password.get_secret_value()
    if not 1 <= len(password) <= 256:
        raise HTTPException(422, "请输入 1–256 个字符的密码。")
    signed_in = ACCOUNTS.get(username)
    if signed_in:
        valid = hmac.compare_digest(password.encode(), service.passwords[username].encode())
    else:
        credentials = await service.repository.applicant_credentials(username)
        salt = credentials["password_salt"] if credentials else DUMMY_SALT
        candidate = await hash_password(service, password, salt)
        valid = credentials is not None and hmac.compare_digest(candidate, credentials["password_hash"])
        signed_in = Account(username, "applicant", "申请人")
    if not valid:
        raise HTTPException(401, "账号或密码不正确。")
    existing = request.cookies.get(SESSION_COOKIE)
    if existing:
        await service.repository.close_session(digest(existing))
    token = secrets.token_urlsafe(32)
    await service.repository.open_session(digest(token), username)
    response.set_cookie(SESSION_COOKIE, token, max_age=8 * 60 * 60, httponly=True, samesite="strict",
                        secure=service.secure_cookie, path=API_PATH)
    return signed_in.public()


@router.post("/register", status_code=201)
async def register(body: Registration, service: Service):
    username = body.username.lower()
    if username in RESERVED_USERNAMES:
        raise HTTPException(409, "该用户名不可用，请换一个用户名。")
    password = body.password.get_secret_value()
    if not 15 <= len(password) <= 128:
        raise HTTPException(422, "请使用 15–128 个字符的密码。")
    salt = secrets.token_bytes(16)
    password_hash = await hash_password(service, password, salt)
    if not await service.repository.create_applicant(username, salt, password_hash):
        raise HTTPException(409, "该用户名不可用，请换一个用户名。")
    return Account(username, "applicant", "申请人").public()


@router.post("/logout")
async def logout(request: Request, response: Response, service: Service):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        await service.repository.close_session(digest(token))
    response.delete_cookie(SESSION_COOKIE, path=API_PATH, secure=service.secure_cookie,
                           httponly=True, samesite="strict")
    return {"status": "ok"}


@router.get("/me")
async def me(user: CurrentAccount):
    return user.public()


@router.get("/templates")
async def templates(user: CurrentAccount):
    return catalog()


@router.get("/tasks")
async def list_tasks(service: Service, user: CurrentAccount,
                     scope: Literal["mine", "inbox", "reviewed"], offset: Annotated[int, Query(ge=0)] = 0,
                     kind: Literal["refund"] | None = None):
    require_role(user, "applicant" if scope == "mine" else "approver")
    items = await service.repository.list_tasks(user.username, scope, offset, kind)
    return {"items": items[:PAGE_SIZE], "next_offset": offset + PAGE_SIZE if len(items) > PAGE_SIZE else None}


@router.post("/tasks", status_code=201)
async def submit(body: Submission, response: Response, user: CurrentAccount, service: Service,
                 key: Annotated[UUID, Header(alias="Idempotency-Key")]):
    require_role(user, "applicant")
    try:
        template, preflight = prepare(body.template_id, body.parameters)
        task, created = await service.repository.submit(
            user.username, "approver", key, body.template_id, VERSION, template["name"],
            body.parameters, body.reason, preflight,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    if not created:
        response.status_code = 200
    return task


@router.post("/changes", status_code=201)
async def create_change(body: ChangeSubmission, response: Response, user: CurrentAccount, service: Service,
                        key: Annotated[UUID, Header(alias="Idempotency-Key")]):
    require_role(user, "applicant")
    if bool(body.request) == bool(body.diagnostic_id):
        raise HTTPException(422, "请提供一条自然语言需求或选择一份诊断报告。")
    try:
        task, created = await service.repository.create_change(user.username, key, body.request, body.diagnostic_id)
    except ChangeMissing as exc:
        raise HTTPException(404, "没有找到可转换的诊断报告。") from exc
    except ChangeConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    if not created:
        response.status_code = 200
    return task


@router.post("/tasks/{task_id}/revise", status_code=202)
async def revise_change(task_id: UUID, body: Revision, user: CurrentAccount, service: Service):
    try:
        return await service.repository.revise_change(task_id, user.username, body.request, body.version, body.digest)
    except ChangeMissing as exc:
        raise HTTPException(404, "没有找到可修订的申请。") from exc
    except ChangeConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/diagnostics", status_code=201)
async def diagnose(body: DiagnosticRequest, user: CurrentAccount, service: Service):
    try:
        report = await collect(body.request, TENANT, user.role, service.repository.read_resource, configured_model())
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, "诊断模型或工具当前无法提供证据。") from exc
    return await service.repository.save_diagnostic(user.username, body.request, report)


@router.get("/diagnostics/{diagnostic_id}")
async def diagnostic_detail(diagnostic_id: UUID, user: CurrentAccount, service: Service):
    report = await service.repository.get_diagnostic(diagnostic_id, user.username)
    if not report:
        raise HTTPException(404, "没有找到可查看的诊断报告。")
    return report


@router.post("/tasks/{task_id}/reconcile")
async def reconcile(task_id: UUID, user: CurrentAccount, service: Service):
    require_role(user, "approver")
    try:
        return await service.repository.reconcile(task_id, user.username)
    except ChangeMissing as exc:
        raise HTTPException(404, "没有找到可核实的申请。") from exc
    except ChangeConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/tasks/{task_id}")
async def task_detail(task_id: UUID, user: CurrentAccount, service: Service):
    task = await service.repository.detail(task_id, user.username)
    if task is None:
        raise HTTPException(404, "没有找到可查看的申请。")
    return task


@router.post("/tasks/{task_id}/decision")
async def decide(task_id: UUID, body: Decision, user: CurrentAccount, service: Service):
    require_role(user, "approver")
    if body.approved and body.return_for_changes:
        raise HTTPException(422, "请选择通过、驳回或退回修改中的一项。")
    try:
        return await service.repository.decide(
            task_id, user.username, body.approved, body.comment, service.timeout_seconds,
            body.version, body.digest, body.return_for_changes,
        )
    except MissingTask as exc:
        raise HTTPException(404, "没有找到可审批的申请。") from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/tasks/{task_id}/events")
async def task_events(
    task_id: UUID, request: Request, user: CurrentAccount, service: Service,
    after: Annotated[int, Query(ge=0, le=MAX_CURSOR)] = 0,
    last_event_id: Annotated[int | None, Header(alias="Last-Event-ID", ge=0, le=MAX_CURSOR)] = None,
):
    cursor = max(after, last_event_id or 0)

    async def read_after(position):
        return await service.repository.events_after(task_id, user.username, position)

    first = await read_after(cursor)
    if first is None:
        raise HTTPException(404, "没有找到可查看的申请。")

    return event_stream(request, cursor, first, read_after)


def event_stream(request, cursor, first, read_after):
    async def stream():
        nonlocal cursor
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 40
        heartbeat = loop.time() + 8
        snapshot = first
        yield ": connected\n\n"
        while snapshot and not await request.is_disconnected():
            for event in snapshot["events"]:
                cursor = event["id"]
                yield f"id: {cursor}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
            if snapshot.get("status") in TERMINAL or loop.time() >= deadline:
                return
            if loop.time() >= heartbeat:
                yield ": keep-alive\n\n"
                heartbeat = loop.time() + 8
            await asyncio.sleep(0.3)
            snapshot = await read_after(cursor)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
