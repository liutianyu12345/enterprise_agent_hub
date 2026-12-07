# Enterprise Agent Hub · PilotDeck 商家服务台

商家在对话中查询物流和提交退款。平台客服核对证据并审批，退款结果通过 SSE 回到原对话。前端采用 [PilotDeck React Web 组件](frontend/PILOTDECK.md)，演示使用本地订单、物流和模拟退款流水。

## 启动

在仓库根目录执行。首次构建需要联网拉取镜像与依赖。

```sh
docker compose -p agent-hub-workbench up -d --build --wait
```

打开 [商家服务台](http://127.0.0.1:18081/#/support) 或 [退款审批台](http://127.0.0.1:18081/#/inbox)。Compose 启动 React 前端、Go 网关、FastAPI、PostgreSQL、Redis 和预演容器。可通过 `WORKBENCH_PORT` 覆盖宿主机端口。

| 角色 | 演示账号 | 演示密码 |
| --- | --- | --- |
| 商家 | `applicant` | `apply-demo-2026` |
| 平台客服 | `approver` | `review-demo-2026` |

## 演示物流停滞退款

1. 商家登录后点击「查询物流」，选中「无线鼠标 · O-1001」。对话和订单区显示最新物流。
2. 先问「这个订单可以退款吗？」，再输入「那就退吧」。前一句解释条件，后一句沿用已选订单提交退款。展开「对话调试」可查看本轮意图和订单来源。
3. 用另一个浏览器会话登录平台客服，在「待我审批」打开「物流停滞退款」。核对订单、金额、物流和规则，填写审批意见后批准或驳回。
4. 获批后执行器重新核对物流和退款记录。条件仍满足时写入一笔模拟退款。若发现已签收或物流更新，转入「待客服核对」。结果实时回到商家原对话，刷新页面后仍可查看。

同一订单只会产生一条模拟退款流水。登录、订单归属、审批权限和退款资格均由服务端检查。

## 架构

```mermaid
flowchart LR
    UI["PilotDeck React · 商家 / 客服"] --> Gateway["Go / Gin · 同源 API 与 SSE"]
    Gateway --> API["FastAPI · 会话与审批"]
    API --> Support["LangGraph · 意图、选单、退款条件"]
    API --> DB[("PostgreSQL · 会话、工单、审核与流水")]
    DB --> Worker["共享执行队列 · 核对并模拟退款"]
    Worker --> DB
```

启动会自动应用已有迁移，前端替换无需迁移会话或退款记录。[审批 API](docs/approval-workbench.md) 与 [既有运维后端能力](docs/agent-delivery.md) 保留供接口调用。

## 验证

用独立 Compose 项目测试。退款集成测试会创建隔离订单样本并更新样本物流状态。

```powershell
$env:WORKBENCH_PORT = "18082"
$env:WORKBENCH_MODEL_MODE = "fixture"
docker compose -p agent-hub-test up -d --build --wait
docker compose -p agent-hub-test exec -T -e WORKBENCH_TEST_URL=http://gateway:8080 -e WORKBENCH_TEST_DATABASE_URL=postgresql://workbench@workbench-db:5432/workbench agent python -m unittest discover -s tests -p test_support.py -v
```

前端单独开发时，先启动相同配置的后端入口，再在 `frontend` 下执行 `corepack pnpm install --frozen-lockfile` 和 `corepack pnpm dev`。Vite 会将 `/api` 转发到 `WORKBENCH_PORT` 指定的本地网关，默认 `18081`。
