# Windows 研究助手后端

Node.js 22 或更新版本。安装构建依赖后执行 `npm ci`、`npm run build` 和 `npm test`。`dist/agent.mjs` 是独立 ESM 构建，运行时只需要 Node，不需要 `node_modules`；发行时须同时携带第三方许可文件 `dist/THIRD_PARTY_NOTICES.txt`。源码及本项目文档采用 Apache-2.0；第三方包适用各自许可。

从安装根目录运行 `node desktop/agent/main.mjs`（发行时以构建产物替换该路径）。标准输入传入一行 UTF-8 JSON；标准输出逐行返回 JSON。`search` 接收关键词和显式 `python`、`config`；`ask` 还接收 `baseUrl`、`model`、`apiKey` 和可选 `history`；`test` 只测试模型连接，只需模型接口参数。本机 HTTP 接口可以不提供 key，其他接口必须为 HTTPS 并提供 key。`source` 事件只来自已回读且通过 inspect 的正文。服务、配置和语料都必须实际存在，不会自动构建或选择其他语料。

`test` 和 `ask` 可传 `apiProtocol`，取值为 `responses` 或 `chat-completions`。`baseUrl` 填服务基础地址，保留网关路径前缀。省略协议时，`api.openai.com` 默认使用 Responses，其他地址默认使用 Chat Completions。显式选择优先，未知协议会报错。

测试使用合成 MCP 服务和本机 OpenAI 兼容接口，并不代表真实语料、第三方模型服务、安装器或完整 Windows 发布验收。模型研究仅向配置的接口发送问题、历史和工具结果；API key 不交给 MCP 子进程。取消由调用方终止进程。

打包脚本按 esbuild 的实际输入收集相应的许可证和 NOTICE。对单独分发的 Pi 许可、README 内的许可和 AWS SDK 的 Apache-2.0 许可另行处理。构建检查不能代替发布前的第三方许可复核。
