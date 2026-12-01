# Enterprise Agent Hub · 订单运营工作台

面向电商运营与研发协作的 Agent 项目。运营人员选择业务场景，系统检索作业规范、准备 Python 脚本草案，并给出样本分析结果。涉及批量关单时，负责人先复核影响范围，系统收到批准后再生成只读报告。

## 可演示的业务场景

| 场景 | 解决的问题 | 样本结果 |
| --- | --- | --- |
| 支付对账 | 从已支付订单中找出金额不符和流水缺失 | 3 笔订单中发现 2 笔差异，列出订单号及差异类型 |
| 批量关单评估 | 复核超期订单范围，再出具变更评估 | 审批前暂停。批准后列出 2 笔滞留至少 7 天的订单，也可以驳回任务 |
| 支付异常日报 | 按失败原因汇总支付异常，确定排查顺序 | 第一次静态校验失败，修复一次后汇总 5 条记录，渠道超时 3 次 |

![订单运营工作台中的批量关单复核页面](docs/workbench.png)

## 本地启动

需要 **Python 3.11+** 和 **Go 1.26+**。首次安装依赖需要联网。内置场景只读本地样本，无需模型密钥、Docker 或 Redis。

```powershell
git clone https://github.com/liutianyu12345/agent.git
cd agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r agent_service/requirements.txt
.\.venv\Scripts\python.exe -m uvicorn agent_service.server:app --host 127.0.0.1 --port 8000
```

另开一个终端，在仓库根目录运行下面两行。

```text
cd gateway
go run .
```

打开 [订单运营工作台](http://127.0.0.1:8080/)。macOS 或 Linux 使用 `./.venv/bin/python` 运行依赖安装、服务启动和测试命令。

如果默认端口已被占用，用 `--port` 调整 Python 服务端口，再通过 Go 进程的 `AGENT_URL` 和 `GATEWAY_ADDR` 指定上游地址与网关监听地址。

面试演示可以先跑「支付对账」，展示规约引用与差异明细。切到「批量关单评估」，在待复核状态批准生成报告或驳回。最后跑「支付异常日报」，查看首次校验错误、修复记录和最终汇总。

## 架构

```mermaid
flowchart LR
    UI["运营工作台"] -->|"提交任务和复核决定"| GW["Go / Gin 网关"]
    GW -->|"HTTP 转发和 SSE"| API["FastAPI"]
    GW -.->|"可选限流"| REDIS[("Redis")]
    API --> LG["LangGraph 工作流"]
    LG --> KB["业务规约检索"]
    LG --> DATA["内置样本分析"]
    LG -.-> MODEL["可选兼容模型"]
    LG --> CP[("内存检查点")]
```

- **业务层**以样本订单、支付流水和异常记录生成可核对的业务结果。
- **编排层**用 BM25、业务标签和 RRF 检索作业规范。LangGraph 负责脚本静态校验、最多 3 次修复、复核暂停和断点恢复。
- **接入层**由 FastAPI 校验参数和发布任务事件，Go 网关转发 SSE，工作台展示规约来源、脚本草案、复核决定和报告。

项目以本地演示为目标。脚本草案只做静态校验，所有场景均保持真实业务数据原样。复核检查点保存在 Python 进程内，重启后清除。接口约定和扩展边界见 [架构与接口](docs/architecture.md)。

## 运行测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
cd gateway
go test ./...
```
