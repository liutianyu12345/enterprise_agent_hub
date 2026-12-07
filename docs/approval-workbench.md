# 研发运维审批工作台

## 模板

| 模板 | 参数 | 审批条件 | 结果 |
| --- | --- | --- | --- |
| 服务健康检查 | 测试环境服务、耗时上限 | 值班审批人确认检查范围 | 可用状态、观察耗时、设定阈值和检查结论 |
| 测试环境配置检查 | 测试环境服务、预期日志级别 | 值班审批人确认配置样本范围 | 日志级别、调试开关及各项结论 |

模板元数据、允许值和检查逻辑集中在 [templates.py](../agent_service/workbench/templates.py)。任务保存参数、模板版本和提交时的校验快照。执行器读取受控样本，阈值或配置不满足时保留具体观察值。

## 审批与恢复

```mermaid
stateDiagram-v2
    [*] --> PENDING_APPROVAL
    PENDING_APPROVAL --> REJECTED
    PENDING_APPROVAL --> QUEUED
    QUEUED --> RUNNING
    QUEUED --> TIMED_OUT
    RUNNING --> SUCCEEDED
    RUNNING --> FAILED
    RUNNING --> TIMED_OUT
    RUNNING --> NEEDS_CONFIRMATION
```

- 申请人可查看自己的任务。审批人可查看分配给自己的待办和历史。后端对详情、决定与 SSE 都检查会话和业务对象权限。
- 同一申请人使用相同 `Idempotency-Key` 重发相同内容时返回原任务。使用相同键提交不同内容返回 `409`。
- 审批事务锁定任务行，写入唯一决定、意见、状态和事件。第二次审批返回 `409`。执行器用 `FOR UPDATE SKIP LOCKED` 领取已批准任务，并在同一事务中写开始记录、设置执行令牌和增加执行次数。 [PostgreSQL 行锁文档](https://www.postgresql.org/docs/15/sql-select.html#SQL-FOR-UPDATE-SHARE)
- 批准后开始计时，默认时限 30 秒。排队超时或运行中达到时限时写入 `TIMED_OUT`。进程重启后，排队任务仍能领取。运行任务的执行器租约过期后，由轮询器标记为 `NEEDS_CONFIRMATION`，保留执行记录以供人工核对。
- 每条 SSE 消息同审计事件使用一个递增 ID。详情 API 先返回完整快照，后续事件从 `after` 或 `Last-Event-ID` 中较大的位置读取。收到终态后停止持续订阅。

## API 概览

前缀为 `/api/v1/workbench`。登录后使用 HttpOnly、SameSite 会话 Cookie。所有 POST 请求需要 `X-Workbench-Request: 1`。

| 接口 | 说明 |
| --- | --- |
| `POST /register` | 创建申请人账号。用户名由 3–24 个字母、数字或下划线组成，以字母开头，不区分大小写。密码为 15–128 个字符 |
| `POST /login`、`POST /logout`、`GET /me` | 建立、撤销和读取角色会话 |
| `GET /templates` | 模板目录、参数选项、审批条件和预期结果 |
| `POST /tasks` | 申请人提交 `template_id`、`parameters`、`reason`，请求头携带 UUID 型 `Idempotency-Key` |
| `GET /tasks?scope=mine` | 申请人列表 |
| `GET /tasks?scope=inbox`、`GET /tasks?scope=reviewed` | 审批人的待办及已处理记录。传 `kind=refund` 时仅查询退款任务，再按原规则分页 |
| `GET /tasks/{id}` | 状态、校验、审批、结果和按事件顺序排序的记录 |
| `POST /tasks/{id}/decision` | 审批人提交 `approved` 布尔值及必填 `comment` |
| `GET /tasks/{id}/events?after=0` | 已持久化的 SSE 事件，支持 `Last-Event-ID` |
| `GET /ready` | PostgreSQL 就绪探针 |

列表默认每页 30 条，响应的 `next_offset` 可用于加载下一页。

## 数据库迁移

[版本化 SQL](../agent_service/workbench/migrations/) 创建工作台任务、审批、审计和会话表，通过 `workbench_schema_migrations` 记录已应用版本。执行迁移会获得事务级迁移锁。应用启动时自动应用缺失版本，也可使用具备建表权限的连接先执行迁移，适用于已经存在的 PostgreSQL 数据库。

```sh
docker compose -p agent-hub-workbench run --rm agent python -m agent_service.workbench.migrate
```

为已有数据库设置 `WORKBENCH_DATABASE_URL`，并将连接用户的数据库与 schema 权限按部署环境配置。初始化的工作台表使用 `workbench_` 前缀。旧联调控制台的检查点存于原进程内存，升级后新任务由工作台 API 落盘。Compose 默认的工作台数据卷为 `workbench_data`，与原型的扩展数据库分开保存。

## 部署边界

默认配置适合本地演示，服务配置提供两个演示账号。注册只创建申请人，密码由 PostgreSQL 保存为独立随机盐和 scrypt 哈希。会话有效期 8 小时，登录和注册共用 Redis 的 IP 限流。 [OWASP 密码存储指南](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)

对外部署需要配置 HTTPS、`WORKBENCH_SECURE_COOKIE=1`、组织身份与权限管理，并设定数据保留和运维责任。本项目的执行器只检查内置样本。待确认记录供人工核对，处理后的业务结论需在外部流程留档。
