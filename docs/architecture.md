# 订单运营原型的架构与接口

## 模块职责

| 模块 | 职责 |
| --- | --- |
| [业务场景](../agent_service/scenarios.py) | 固定演示输入、脚本草案和只读样本分析。支付金额以整数分存储 |
| [规约检索](../agent_service/rag/) | 按标题和正文做 BM25 检索，按业务标签做第二路匹配。用 RRF 融合候选，默认用分词交集重排 |
| [任务编排](../agent_service/graph/) | 保存任务状态，处理重新生成与静态校验，按风险规则决定是否暂停 |
| [FastAPI 接口](../agent_service/server.py) | 校验参数，处理任务 ID 冲突与审批状态，统一编码 SSE 事件 |
| [Go 网关](../gateway/) | 托管工作台，转发两种任务请求，保留上游 HTTP 状态，并控制流式连接生命周期 |

## 任务状态

```mermaid
flowchart TD
    START(["提交"]) --> RAG["检索规约"]
    RAG --> DRAFT["准备脚本草案"]
    DRAFT --> VALIDATE["静态校验"]
    DRAFT -->|"模型调用失败"| FAIL["任务失败"]
    VALIDATE -->|"校验失败且可重试"| REPAIR["记录错误并增加重试次数"]
    REPAIR --> DRAFT
    VALIDATE -->|"达到重试上限"| FAIL
    VALIDATE -->|"通过"| RISK["检查变更风险"]
    RISK -->|"常规分析"| REPORT["生成业务结果"]
    RISK -->|"需要复核"| WAIT["保存检查点并暂停"]
    WAIT -->|"批准"| REPORT
    WAIT -->|"驳回"| REJECT["结束任务"]
```

风险来自预设场景、业务描述和脚本规则。批量关单场景即使更换描述也会进入复核。提交后由任务 ID 关联检查点，审批只能作用于待复核任务。批准从检查点恢复并生成结果。驳回后会关闭后续节点，重复审批返回冲突。

## API

网关入口为 `http://127.0.0.1:8080`。

| 方法与路径 | 用途 |
| --- | --- |
| `GET /health` | 检查网关进程是否响应 |
| `POST /api/v1/agent/stream` | 发起任务，按节点推送 SSE |
| `POST /api/v1/agent/approve` | 批准或驳回待复核任务，并推送处理结果 |

支付对账请求可以使用如下 JSON。

```json
{
  "prompt": "对账已支付订单，核对支付流水和实收金额",
  "scenario": "reconciliation"
}
```

内置场景标识为 `reconciliation`、`order_close` 和 `payment_incidents`。选择场景后，报告按固定业务规则计算样本。省略 `scenario` 时使用自定义需求的模型模式。可选的 `thread_id` 由客户端指定或由服务生成。同一个 ID 用于联结审批且只能提交一次。

收到 `INTERRUPT` 后，将事件中的 `thread_id` 与布尔值 `approved` 提交到审批接口。

```json
{
  "thread_id": "从待复核事件中获取",
  "approved": true
}
```

每个事件包含 `thread_id`、`node` 和 `status`，并按节点附带 `sources`、`code`、`error`、`retry_count`、`risk_reasons` 或 `output`。每条正常关闭的流以一条 `data: [DONE]` 结束，此标记表示传输结束。业务结果以 `COMPLETED`、`WAITING_APPROVAL`、`REJECTED` 或 `FAILED` 为准。

- `404` 表示审批目标不存在。
- `409` 表示任务 ID 已使用，审批目标仍在处理，或任务已经离开待复核状态。
- `422` 表示参数不符，或未启用模型模式却提交了自定义需求。
- 网关对两条流式路由使用 120 秒超时，并将请求取消向下游传递。

## 可选组件

自定义需求使用 OpenAI 兼容模型。从 `.env.example` 复制配置至仓库根目录的 `.env`，填写密钥并设置 `AGENT_MODE=model`。模型输出供人工审阅，静态校验检查语法及编译约束。内置演示的脚本和数据来自本地，异常日报的首次语法错误由样本预设触发。

Redis 用于网关限流。执行 `docker compose up -d redis` 后，在 Go 进程环境设置 `REDIS_ADDR=127.0.0.1:6379`。网关对 Agent 接口按 `X-Tenant-ID` 或客户端 IP 应用 30 次/分钟固定窗口限流，Redis 出错时放行请求。该请求头仅用于演示限流维度。网关监听地址和 Agent 上游可分别通过 `GATEWAY_ADDR` 和 `AGENT_URL` 设置。

安装 FlagEmbedding 后，可通过 `BGE_RERANKER_PATH` 指定本地 BGE 模型。Compose 中的 Qdrant、Langfuse 和 Postgres 属于 `extensions` 配置组，默认工作流使用本地规约及内存检查点。

## 部署边界

默认地址绑定本机回环接口。当前以单 Python 进程运行，检查点与任务 ID 记录随进程重启清除。要用于真实业务，需要持久化审批记录、认证及角色权限管理，再按业务系统授权范围接入受控接口。
