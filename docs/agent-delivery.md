# Agent 变更与发版前诊断

## 规划、版本与执行

| 阶段 | 已接入 |
| --- | --- |
| 意图与澄清 | LangGraph 提取操作、环境、服务、副本数和超时。对话与缺项持久化，申请人可重新打开任务继续 |
| 规范与草案 | 对版本化规范做 BM25 和稠密向量排序，用 RRF 融合。向量使用本地字符二元组哈希特征。服务端渲染登记的 Deployment 补丁，保存文档、条款、版本和摘要 |
| 校验和预演 | 保存规则编号、位置、严重级别、预演结果、YAML 以及参数差异。缺失或冲突规范、越权和禁止字段阻断执行。可重试的预演失败最多三轮 |
| 人工审批 | 通过、驳回及退回写入原审批事务。自然语言修订保留历史计划并生成新的版本摘要 |
| 受控执行 | 使用原队列、任务锁、执行令牌和事件游标。执行前验证审批记录、计划摘要、租户、目标、允许操作和资源修订号 |
| 核实 | 值班审批人可对待确认任务读取目标现状，结果追加到审计。后续变更可发起新申请并重新审批 |

执行器只登记 `scale` 和 `inspect`，目标为演示租户 `demo` 的 `staging/order-service`。扩容对 PostgreSQL 本地测试资源做一次带锁更新，操作结果和审计在同一事务提交。YAML 草案用于评审。资源修订号与预演证据不一致时转待确认。

每轮完成后将结果写入预演记录表，版本材料也保留最终审批所见的各轮结果。规划因重启失去租约时可以重新进行只读规划。执行阶段的任务在租约失效时进入「待确认」。

## 容器隔离

预演在独立容器内运行可信检查器。请求通过专用 Docker 命名卷交换，内容仅为结构化 JSON。每轮在独立 tmpfs 临时目录中操作本地资源副本。Compose 设置 `network_mode: none`、只读根文件系统、非 root、移除 capabilities、禁用新增权限，限制为 0.5 CPU、128 MiB 内存和 32 个进程。容器仅挂载交换卷，凭据留在任务服务。检查器记录 UID、网络接口、根文件系统和权限标志，测试再通过 Docker inspect 验证外部配置。 [Docker 运行参数](https://docs.docker.com/reference/cli/docker/container/run/) · [无网络驱动](https://docs.docker.com/engine/network/drivers/none/)

预演界面区分成功、失败、超时、环境不可用和静态阻断。可信检查器与调用端分别应用超时。预演验证的是内置测试对象与配额，实际 Kubernetes API Server 和准入策略需单独联调。

## 模型与诊断的当前边界

默认 `WORKBENCH_MODEL_MODE=fixture`。演示替身生成结构化意图和工具调用，实际 LangGraph、规范索引、隔离预演、数据库、审批和 SSE 都照常使用。诊断工具返回的是 PostgreSQL 本地测试资源中的配置与 Kubernetes Events 样本，报告保留样本来源、采集时间和获取状态。

配置 `WORKBENCH_MODEL_MODE=model`、`WORKBENCH_MODEL_API_KEY`、`WORKBENCH_MODEL_NAME` 和 `WORKBENCH_MODEL_BASE_URL` 后，意图和计划草案可调用兼容 Function Calling 的模型，诊断由模型选择封闭工具集合。工具调度器重新验证参数、租户和目标。计划草案只接收登记字段，明确申请参数锁定，由服务端根据证据生成审批简报。

接入真实测试环境需要配置并验证模型端点与 Function Calling、发布真实带版本规范、实现目标环境的只读配置与 Events 适配器，以及由登记处理器执行的测试集群变更。集群对接还需验证最小权限、资源版本前置条件、准入预演和执行后核实。

## API 增量

| 接口 | 说明 |
| --- | --- |
| `POST /changes` | 申请人持 `Idempotency-Key` 提交自然语言 `request` 或 `diagnostic_id` |
| `POST /tasks/{id}/revise` | 补充说明或提交修订。已有计划须带 `version` 和 `digest` |
| `POST /tasks/{id}/decision` | 复用审批接口，Agent 计划须带版本、摘要和意见。退回时传 `return_for_changes=true` |
| `POST /tasks/{id}/reconcile` | 值班审批人对待确认任务执行只读核实 |
| `POST /diagnostics`、`GET /diagnostics/{id}` | 生成和回查自己的诊断报告 |
| `GET /tasks/{id}`、`GET /tasks/{id}/events` | 沿用已授权的任务详情和 SSE 事件游标 |

以上路径相对 `/api/v1/workbench`。权限、Cookie、写请求标识和旧版接口见 [审批系统文档](approval-workbench.md)。
