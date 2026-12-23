# Exa

[官方说明](https://exa.ai/mcp) · [官方仓库](https://github.com/exa-labs/exa-mcp-server)。仅连接匿名端点 `https://mcp.exa.ai/mcp`，有每日免费限额。只用 `web_search_exa`。不运行 Agent、抓取任意地址、登录、付费或上传私人材料。

先按 [search](../../skills/search/SKILL.md) 选择来源。寻找相关研究、相似观点、研究原文或反例时，用公开自然语言说明概念与理想证据，不发送整段对话、私人笔记、账号或凭据。适配器通过固定的 `objective` 优先找原始研究、报告及反面证据。不要同时向其他引擎发送同一请求。

```sh
python3 -B agent.py source exa describe --action search
python3 -B agent.py source exa route --local --have exa-mcp --action search --query "urban heat island tree canopy field studies" --limit 3
python3 -B agent.py source exa run --via exa-mcp --action search --query "urban heat island tree canopy field studies" --limit 3
```

宿主已连接服务时可代替 `run`。将 `route` 的单步交给 `check-call` 核对，按原参数调用一次，再把完整 MCP 返回传给 `normalize --via exa-mcp`。检查与整理均保留原查询参数。用户提供的条目可用 `normalize --via manual`，格式为 `{"items":[{"url":"https://example.org/paper","title":"示例","excerpt":"摘要","date":"2026-01-01"}],"truncated":false}`。

摘要只作线索。回看原文核对结论、限制和日期。同一原文经多个搜索渠道出现仍只算一个出处。检查 `coverage` 和 `missing`，缺链接、格式不符、工具错误和明确空结果分别处理。条目数不能证明已读完。遇到登录、验证码、配额、限流或访问限制就停止该来源。
