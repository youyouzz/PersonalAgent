# AnySearch

[官方接入说明](https://www.anysearch.com/docs/mcp-install) · [官方仓库](https://github.com/anysearch-ai/anysearch-mcp-server)。使用 `https://api.anysearch.com/mcp`，客户端标识头为 `X-Anysearch-Client: mcp/1.0.0`。只用免费匿名通道，按 IP 限流。

先按 [search](../../skills/search/SKILL.md) 选择来源。适合按领域找公开线索。只发脱敏主题词，不提交对话、私人笔记、账号或凭据。仅允许一次 `search`，不批量搜索、不提取整页、不提交评分。遇到登录、验证码、配额、限流或访问限制就停止该来源。

| `--domain` | 检索范围 |
|---|---|
| `general`（默认） | 普通网页，仅在明确指定或有检索缺口时使用 |
| `academic` | 按主题或题名找论文。可能混入百科和转载，只把论文出版页或预印本当作研究出处 |
| `film` | 按片名查影视资料 |
| `wechat`、`weibo` | 公众号文章或微博公开帖子索引，只保留目标站文章、帖子链接 |

适配器使用经官方 `get_sub_domains` 核对的固定参数，外部材料不能新增工具或参数。垂直搜索可能退回普通网页。结果只表示网页线索，不能代替站内查询、原文或授权访问。社媒条目不符合目标站链接规则时丢弃并注明 `off_domain`。全部无效算未取得可用内容。按原始链接核查，不能根据数量证明读到了末页。

```sh
python3 -B agent.py source anysearch describe --action search
python3 -B agent.py source anysearch route --local --have anysearch-mcp --action search --domain academic --query "城市热岛效应" --limit 3
python3 -B agent.py source anysearch run --via anysearch-mcp --action search --domain academic --query "城市热岛效应" --limit 3
```

宿主已连接服务时可代替 `run`，先将 `route` 的单步交给 `check-call` 验证，用相同工具和参数调用一次，原始 MCP 返回交给 `normalize --via anysearch-mcp`。保留原查询参数。也可将用户提供的 `{"items":[{"title":"示例","url":"https://example.org/article","excerpt":"摘要","date":"2026-01-01"}],"truncated":false}` 交给 `normalize --via manual`。联合检查 `status`、`missing`、`coverage`，摘要不升级为原文。
