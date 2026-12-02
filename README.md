# Enterprise Agent Hub · 研发运维审批助手

在同一个工作台提交自然语言变更、补充缺失参数、核对规范、预演和审批。获批后由服务端执行登记的操作，申请人和审批人都能通过 SSE 查看进度及审计记录。

## 启动

在仓库根目录执行。首次构建需要联网拉取基础镜像与依赖。

```sh
docker compose -p agent-hub-workbench up -d --build --wait
```

打开 [审批工作台](http://127.0.0.1:18081/)。Compose 启动 Vue、Go/Gin、FastAPI、PostgreSQL、Redis 和独立预演容器。`WORKBENCH_PORT` 可在环境中覆盖。

| 角色 | 演示账号 | 演示密码 |
| --- | --- | --- |
| 申请人 | `applicant` | `apply-demo-2026` |
| 值班审批人 | `approver` | `review-demo-2026` |

也可在[注册页](http://127.0.0.1:18081/#register)创建自己的申请人账号。演示环境默认使用模型替身和本地测试资源。

## 演示一 · 测试环境订单服务扩容

1. 用申请人账号打开「新建申请 → 自然语言」，输入「把订单服务扩容到 5 个副本」。系统会询问缺失的环境，选择「提交澄清」并填写「测试环境」即可。也可以一次输入「把测试环境的订单服务扩容到 5 个副本」。
2. 等待状态到「待审批」。打开审批材料，可查看 K8s YAML 草案、引用条款、预计影响、实际样本观测、静态规则和容器预演结果。
3. 用另一个浏览器会话登录审批人，打开「待我审批」。可直接复核通过，也可输入「把超时时间改为 60 秒」并选择「让 Agent 修订」。新版计划会重新校验，历史版本和参数差异可回查。
4. 对当前版本填写意见并通过。首次运行时，执行器将 PostgreSQL 中测试订单服务的副本数从 2 改为 5。详情保存获批版本、执行处理器、实际结果和审计时间线。

生产环境越权或请求 20 个副本会被静态规则拦截。请求 9 个副本会超过本地样本配额 8，连续三轮预演失败后进入「待人工核对」。

## 演示二 · 发版前诊断

1. 申请人打开 [发版前诊断](http://127.0.0.1:18081/#diagnosis)，输入「帮我查一下测试环境发版前有哪些配置异常」。
2. 工作台显示配置与调度事件的采集状态、来源及时间，并列出观测数值、阈值和规范依据。样本中调度失败事件 1 次，阈值为 0，原因标为「待验证」。
3. 点击「生成待审计划」。系统将诊断证据带入一份只读复查申请，进入同一套预演和审批流程。

「新建申请 → 手动模板」提供原有检查。[/legacy](http://127.0.0.1:18081/legacy) 保留原订单运营控制台和 LangGraph 演示。

## 架构与迁移

```mermaid
flowchart LR
    UI["申请人 / 审批人"] --> Gateway["Go / Gin + SSE"]
    Gateway --> API["FastAPI"]
    Gateway -.-> Redis[("Redis")]
    API --> Planner["LangGraph · 澄清 / BM25 + 向量 / 草案"]
    Planner --> Sandbox["无网络容器 · 结构化预演"]
    Planner --> DB[("PostgreSQL · 版本 / 证据 / 审批 / 审计")]
    API --> DB
    DB --> Worker["共享执行队列 · 登记处理器"]
    Worker --> DB
```

启动会自动应用迁移。已有 PostgreSQL 可配置 `WORKBENCH_DATABASE_URL` 后执行：

```sh
docker compose -p agent-hub-workbench run --rm agent python -m agent_service.workbench.migrate
```

迁移 `003` 增加计划和执行记录，并保留手动审批为版本 0。迁移 `004` 保存逐轮预演和核实记录，并保护计划版本为追加写入。审批绑定版本与 SHA-256 摘要。执行中断或观测状态改变时进入「待确认」，审批人可以读取并记录目标现状。

访问 [Agent 流程、隔离与联调边界](docs/agent-delivery.md)、[审批系统与 API](docs/approval-workbench.md) 或 [旧版原型](docs/architecture.md)。

## 验证

推荐使用独立的 Compose 项目。接口测试会重启测试服务、强制中断运行任务和暂停预演服务。

```powershell
$env:WORKBENCH_PORT = "18082"
$env:WORKBENCH_MODEL_MODE = "fixture"
$env:WORKBENCH_STEP_SECONDS = "2"
docker compose -p agent-hub-test up -d --build --wait
$env:WORKBENCH_TEST_URL = "http://127.0.0.1:18082"
$env:WORKBENCH_TEST_COMPOSE_PROJECT = "agent-hub-test"
$env:WORKBENCH_TEST_RESTART = "1"
python -m pip install httpx
python -m unittest discover -s tests -p test_agent_change.py -v
python -m unittest discover -s tests -p test_workbench.py -v
docker compose -p agent-hub-test exec -T -e WORKBENCH_DATABASE_URL= agent python -m unittest discover -s tests -p test_planning_unit.py -v
docker compose -p agent-hub-test exec -T -e WORKBENCH_DATABASE_URL= agent python -m unittest discover -s tests -p test_workflow.py -v
```
