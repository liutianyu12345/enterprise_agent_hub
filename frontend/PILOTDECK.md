# PilotDeck Web 组件

商家服务台基于 [OpenBMB/PilotDeck](https://github.com/OpenBMB/PilotDeck/tree/8492d17be5e497c9dc11b4b57191fa3448eb5984/ui) 的 React Web 前端，固定到提交 `8492d17be5e497c9dc11b4b57191fa3448eb5984`。

`src/pilotdeck` 保留上游按钮、输入法事件处理、会话滚动窗口及其依赖。商家消息行和输入框分别从上游 `MessageRow.tsx` 与 `Composer.tsx` 的纯文本交互改造。业务页面使用当前项目的同源 FastAPI 接口及 SSE，Compose 提供静态构建产物。

该前端在 [AGPL-3.0](LICENSE) 下提供。第三方依赖保留各自的许可。
