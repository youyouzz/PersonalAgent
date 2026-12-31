# PersonalAgent

用现有 AI 助手打开本仓库，按 [AGENTS.md](AGENTS.md) 选择技能，直接用自然语言交办。平台负责读取，技能负责判断。普通查询只读，明确要求跟踪的事项保存在本机。

## 从哪里开始

| 想做什么 | 可以直接这样说 |
|---|---|
| [项目总管](skills/chief/SKILL.md) | 总管，看所有登记项目最近的 Agent 回复，哪些在等我拍板？ |
| [搜索选源](skills/search/SKILL.md) | 找能批量写入飞书多维表格的[现成技能](skills/search/SKILL.md#寻找现成技能)，核对权限，先别安装。 |
| [购物比价](skills/shopping/SKILL.md) | 对比这两份报价，算上会员费和耗材，[三年下来](skills/shopping/references/cost.md)哪个更省？ |
| [租房](skills/xhs-rent/SKILL.md) | 先找高新园站附近[通勤合适的小区](skills/xhs-rent/references/communities.md)，再找直租线索，列出[看房要问的事](skills/xhs-rent/references/visit.md)。 |
| [社媒新闻](skills/social-news/SKILL.md) | 近 24 小时有什么新进展？挑五条，附原始出处。 |
| [回顾笔记](skills/recall/SKILL.md) | 只看我的旧笔记，当时考虑过哪些方案？最后定了什么？ |
| [回顾对话](skills/thread-memory/SKILL.md) | 上次在这个项目里为什么选了这个方案？ |
| [整理收藏](skills/collect/SKILL.md) | 对照旧笔记提炼这两篇文章的新内容，先别写入。 |
| [核查说法](skills/investigate/SKILL.md) | 只看这份说明书和评论，杯子能进洗碗机吗？有哪些例外？ |
| [对话交接](skills/wrap-up/SKILL.md) | 给下一次对话留个交接，只写有变化的决定、理由和待办。 |
| [知识库体检](skills/library-maintenance/SKILL.md) | 检查索引、断链、重复笔记和需要复核的旧内容。 |
| [旅行](skills/travel/SKILL.md) | 两个人周末去杭州，核实末班车，留出到车站的时间和雨天备选。 |
| [视频总结](skills/video-digest/SKILL.md) | 根据两条视频的字幕，比较续航测试的条件和结果。 |

经济分析、金融数据和投资研究由 FinQc 处理。平台清单、登录要求和参数见[目录](catalog.json)中各来源的 `guide`。

### 在 T3 Code 中使用 Trip.com

旅行查价由 Codex 直接调用 [Trip.com 插件](https://chatgpt.com/apps/trip-com/asdk_app_69c4d4163c8c819183a9bdcf6d2ac262)，无需在本仓库配置密钥或启动服务。用与该 Codex 实例相同的 ChatGPT 账号和工作区打开插件页，安装并连接。详见 [OpenAI 插件指南](https://learn.chatgpt.com/docs/plugins)。

T3 Code 配有多个 Codex 实例时，先核对当前对话选中的实例。同一模型可以由不同账号提供。要更改当前对话的实例，等本轮回复结束后再切换。只检查连接时，可说「直接调用 Trip.com 的 `flight_tools_intro`，确认能读到指南，不查价」。

查价示例「用 Trip.com 查下周五北京到上海的直飞机票，1 位成人，只查不订」。

如果找不到工具，确认插件已启用，再用同一个 Codex 实例开新会话。如果工具返回 `USER_NOT_LOGGED_IN`，优先检查两端登录的账号、工作区和应用连接。插件已安装和网页能查价都不能证明当前会话已连接。[旅行技能](skills/travel/SKILL.md)说明了报价核对方法。

### 项目总管

在 PA 里说“总管”看简报，也可以问“导出功能在哪个仓库？”或说“记一下，周五跟进演示”。按 [Chief 指南](skills/chief/SKILL.md) 登记项目后，无需在各仓库维护进度文件。

- **普通巡查**查看获准项目的 Git 活动、文件夹修改时间和 T3 任务状态，不读聊天正文。
- **明确要求看近期回复**时，先列出正在等你输入的任务，再从已结束任务的最后一条 Agent 回复中找待决定的问题，附原线程链接。默认范围是过去 24 小时，最多 10 条。
- **工作台摘要**按明确授权分别导出一个项目的个人跟进或本机活动，详见[总管导出说明](skills/chief/SKILL.md#工作台摘要)。本机摘要留在忽略提交的 `工作台摘要/` 中，不会随日常查询自动生成。
- **定时巡查**可交给 T3 Code 执行同一句提示。PA 不启动后台服务，也不自动创建日程。

## 本机命令

在仓库根目录使用 Python 3.9+。以下命令无需模型密钥、登录或网络。

```sh
python3 -B agent.py list --brief             # 快速查看技能和平台
python3 -B agent.py list                     # 完整 JSON 目录、动作和依赖
python3 -B agent.py doctor                   # 离线校验目录和适配器
python3 -B agent.py skill social-news        # 显示指令型技能的指南
python3 -B agent.py skill chief view --find 导出

# 先核对参数，再按获准能力生成计划
python3 -B agent.py source taobao describe --action reviews
python3 -B agent.py source xiaohongshu route --local --action search --have host.browser --query "深圳 二手沙发"

# 用自定义参数或虚构样例离线试跑
python3 -B agent.py skill shopping cost 深圳宽带 --set split.mobile=39
python3 -B agent.py skill shopping compare < tests/fixtures/shopping.json
python3 -B agent.py skill xhs-rent rank --today 2026-12-18 --budget 5600 < tests/fixtures/xhs-out-of-order.json
```

`list --brief` 只读目录。检查某个平台的本机依赖用 `source <平台名> doctor`（如支持）。本机检查和执行计划都不验证登录、额度或线上可用性。实搜前先确认权限，遇到登录墙、验证码或限流就停止该来源本轮的自动读取。

### 判断读到了多少

看回执的 `coverage` 和 `missing`。`returned` 是保留的条目数，可能是摘录或字幕段。`limit` 只在单位一致时给出。缺少范围信息按未知处理，不能根据条数推断末页。

| `stop_reason` | 含义 |
|---|---|
| `user_limit` / `tool_limit` / `host_cutoff` | 达到用户上限、工具限制或宿主截断，可能还有更多 |
| `end_of_list` / `empty` | 已确认末页或空结果。读完列表仍可能只拿到摘要 |
| `blocked` / `failed` / `not_attempted` / `unknown` | 受阻、失败、未执行或原因未知，均不能断言零匹配 |

例如淘宝只读到第一页的 3 条评价，且 `missing` 包含 `negative_reviews` 和 `followups`，就说明差评和追评未单独核查。其他平台的限制见各自的 `hosts.md`。

## 本机数据

### 个人记录

跟踪记录默认保存在 `~/.local/share/personal-agent/<profile>/<skill>/<task>.jsonl`。用 `PERSONAL_AGENT_HOME` 指定绝对路径。不同助手使用同一目录和 profile 即可接续任务。记录为本机明文，不自动同步，只保留必要标识和脱敏摘要。导入、导出和清除都需明确授权。

新会话不预读项目清单或历史。按需[回顾本项目的 T3 对话](skills/thread-memory/SKILL.md)不会保存聊天记录。站内操作只读，不发私信、不代付款、不后台轮询。

### 个人生活知识库

长期笔记、附件和真实索引留在仓库外的 P-Life，按[知识库规则](AGENTS.md#个人生活知识库)访问。优先使用 `PERSONAL_AGENT_LIFE_LIBRARY` 指定的绝对路径，默认入口是 Git 忽略的 `./P-Life`。原库与 PA 同级时可在仓库根目录创建入口。

```sh
if [ -f ../P-Life/README.md ] && [ ! -e ./P-Life ] && [ ! -L ./P-Life ]; then
  ln -s ../P-Life ./P-Life
fi
```

通过软链接编辑会直接修改原库。只有明确要求入库时才写入。

### 本地密钥与公开仓库

使用自己的凭据，优先用系统钥匙串或进程环境变量。项目不自动加载 `.env`。[Telegram 搜索群](sources/telegram/hosts.md#配置)的令牌放在系统钥匙串里。不要把密钥贴进聊天、代码、笔记或提交说明。

[忽略规则](.gitignore)无法保护已跟踪的文件。可用 [Gitleaks](https://github.com/gitleaks/gitleaks) 执行 `gitleaks git --staged --redact=100` 检查暂存区。已泄露的密钥应立即撤销并更换。

## 仓库结构

所有助手共用 [agent.py](agent.py)、[目录](catalog.json) 和下列源码，无需复制技能或创建额外的发现目录。

- [core/](core/) 维护公共逻辑，包括[路由](core/routing.py)、[回执](core/receipts.py)、[工作区](core/workspace.py)和[知识库](core/library.py)。
- [sources/](sources/) 维护平台规则。按[适配器协议](core/adapters.py)实现 `routes` 和 `parse`，声明 `ACTIONS` 和 `DESCRIBE`，在目录的 `sources` 登记入口和指南。按需提供 `validate_receipt`、`READ_WINDOWS`。按标识去重须同时声明 `citation_domains` 和 `citation_url`。独立命令参考[小红书适配器](sources/xiaohongshu/adapter.py)。
- [skills/](skills/) 维护领域判断。在目录的 `skills` 登记依赖。指令型技能的 `entry` 和 `guide` 都指向 `SKILL.md`，需要本机计算时才将 `entry` 指向脚本。指南中的相对路径以技能目录为准。
- [tests/](tests/) 包含[虚构样例](tests/fixtures/)和[多轮回放](tests/scenarios/xhs-rent/README.md)。[首版设计与验收记录](https://github.com/youyouzz/PersonalAgent/tree/be4c9b9406657c2bce24f5bf5148de63d6cda90c/docs)已归档。

可选依赖包括分享二维码解析用的 Pillow 和 zxing-cpp，以及读取 YouTube 已有字幕的 [youtube-transcript-api 1.2.6](https://pypi.org/project/youtube-transcript-api/1.2.6/)。

### 验证

在仓库根目录运行 `python3 -B -m unittest discover -s tests`。测试使用临时目录和虚构材料，已在 macOS 上执行，Linux 尚未实机复验。离线测试不衡量线上平台可用性或现实找房命中率。
