# PersonalAgent

把你常用的平台接给现有的 AI 助手。**平台源负责读取，技能负责判断，个人工作区保留你明确要求记住的进度。** 换助手时，只要能访问同一工作区，就能继续上次的任务。

| 技能 | 任务 | 材料或平台 |
|---|---|---|
| [search](skills/search/SKILL.md) | 查公开资料或[找现成技能](skills/search/SKILL.md#寻找现成技能) | 宿主网页、[Wikidata](sources/wikidata/hosts.md)、[Telegram 搜索群](sources/telegram/hosts.md)、[PanSou 网盘搜索](sources/pansou/hosts.md)和既有平台 |
| [shopping](skills/shopping/SKILL.md) | 核对同款规格、材质和评价，比较整单支出、会员和平替，按需跟价。[普通人生活成本研究所](skills/shopping/references/cost.md)核算三年总成本和换方案的临界价 | 默认查[淘宝／天猫](sources/taobao/hosts.md)和[拼多多](sources/pinduoduo/hosts.md)。批发加查 [1688](sources/1688/hosts.md)，二手加查[闲鱼](sources/xianyu/hosts.md) |
| [xhs-rent](skills/xhs-rent/SKILL.md) | 从[片区找小区](skills/xhs-rent/references/communities.md)，再找业主本人出租的线索，跟踪费用，准备[看房和交接](skills/xhs-rent/references/visit.md) | 住建名录和贝壳公开介绍辅助核名。[小红书](sources/xiaohongshu/hosts.md)找帖，明确接受引荐才开启 `--include-referrals` |
| [social-news](skills/social-news/SKILL.md) | 汇总国内外社媒新闻，合并同源转载，核对新进展和更正。默认看北京时间近 24 小时 | 小红书、知乎、Reddit、X、B 站、YouTube 等可用来源，结合公开网页和原始公告 |
| [recall](skills/recall/SKILL.md) | 找回旧笔记或收藏，跨主题定位到小节和 CSV 记录 | P-LifeLibrary 实时目录和原文，只读 |
| [thread-memory](skills/thread-memory/SKILL.md) | 继续上次讨论，核对历史决定和待办 | 仅按需读取本项目的 T3 对话原文 |
| [collect](skills/collect/SKILL.md) | 对照旧笔记整理资料，授权入库后维护标签、摘要和索引 | 链接、摘录、图片和 P-LifeLibrary |
| [investigate](skills/investigate/SKILL.md) | 核查具体说法，追溯同源转载，找出反例和适用条件 | 原始网页、[知乎](sources/zhihu/hosts.md)、小红书、[Reddit](sources/reddit/hosts.md) 和 [X](sources/x/hosts.md) 等 |
| [wrap-up](skills/wrap-up/SKILL.md) | 总结这轮改了什么决定、为什么、下一步从哪继续 | 当前对话、指定的交接材料或任务记录 |
| [library-maintenance](skills/library-maintenance/SKILL.md) | 检查索引、标签、摘要、断链、重复、导航遗漏和需要复核的旧内容 | 本地 P-LifeLibrary，只读检查 |
| [travel](skills/travel/SKILL.md) | 安排行程，核对时间、交通、预算、预约和天气备选 | [携程集团 Trip.com 国际站](sources/trip/hosts.md)只读查酒店、机票、火车票和租车报价，结合用户材料、官方信息和亲历帖 |
| [video-digest](skills/video-digest/SKILL.md) | 读完可用字幕，由助手按主题总结结论、论据、数据、分歧和适用条件 | [B 站](sources/bilibili/hosts.md)、[YouTube](sources/youtube/hosts.md) 和给定字幕 |

平台也可以单独用，读取范围和局限见各来源指南。首版的选型调研、实施计划和验收记录已从仓库移除，需要时查看[归档版本](https://github.com/youyouzz/PersonalAgent/tree/be4c9b9406657c2bce24f5bf5148de63d6cda90c/docs)。

经济分析、金融数据和投资研究不在本仓库，统一由 FinQc 处理。

## 从哪里开始

用助手打开仓库，按 [AGENTS.md](AGENTS.md) 选择技能。可以直接这样说。

- “我准备买这个东西，帮我算算未来三年的总成本，有没有更便宜的方案？”附型号、链接或报价即可。也可以问“搬远两站，每月少付多少房租才值得？”
- “有没有能批量写入飞书多维表格的现成技能？看看需要哪些权限，先别安装。”
- “用 social-news 看看国内外社媒过去 24 小时有什么新闻。挑五条，附原始出处，把没核实的单列。”
- “如果持续降息，我以前怎么考虑退休安排的？只看旧笔记，把假设和做过的决定分开。”
- “用 collect 整理这两篇文章。和库里的旧笔记对照，只给我看值得补的内容，先别写。”
- “用 investigate 查查这款杯子是不是真的能进洗碗机。只看我贴的说明书和评论，找出例外。”
- “用 wrap-up 给下个对话做个交接。只说上次交接后改变的决定、理由和待办。”
- “我想住高新园站附近，先列小区，选出通勤方便的，再去小红书找一手房东。”
- “两个人去杭州，周日晚上要回来。核实末班车，算上去车站的时间和雨天备选。”
- “总结这两条视频，讲清续航差异有多大、怎么测的、什么条件下结论会变。”

新闻简报、整理、核查和交接默认只在对话里交付。要写入个人知识库时，明确说把哪些内容存入 P-LifeLibrary。

在仓库根目录使用 Python 3.9+。下列命令都在本机运行，不需要模型密钥、登录或后台服务。

```sh
# 快速浏览知识库、平台和技能简介
python3 -B agent.py list --brief

# 查看完整 JSON 目录，包含平台动作、技能依赖和指南路径
python3 -B agent.py list

# 离线检查所有登记项、适配器说明和技能依赖
python3 -B agent.py doctor

# 只显示技能说明，不会启动模型、访问网页或写入笔记
python3 -B agent.py skill social-news
python3 -B agent.py skill recall --help

# 查询接口要求，再按本机具备且获准的能力生成步骤
python3 -B agent.py source taobao describe --action reviews
python3 -B agent.py source xiaohongshu route --local --action search --have host.browser --query "深圳 二手沙发"

# 查看八类生活成本案例并换成自己的参数。案例含公开报价和明确假设
python3 -B agent.py skill shopping cost
python3 -B agent.py skill shopping cost 深圳宽带 --set split.mobile=39

# 用虚构样例离线回放购物比价和租房筛选
python3 -B agent.py skill shopping compare < tests/fixtures/shopping.json
python3 -B agent.py skill xhs-rent rank --today 2026-12-18 --budget 5600 < tests/fixtures/xhs-out-of-order.json
```

各技能的完整用法见对应的 `SKILL.md`。各平台的参数、登录要求、额度和失败处理见 `sources/<平台>/hosts.md`，`describe` 的输出也会说明各字段含义。实际读取前先确认宿主已获准访问该平台，离线回放不能证明线上页面或账号可用。

### 本地密钥与公开仓库

克隆后请使用自己的凭据。优先通过系统钥匙串或当前进程的环境变量提供密钥。不要把密钥粘贴到聊天、源码、示例、个人笔记或提交说明里。项目不会自动加载 `.env`。[Telegram 搜索群](sources/telegram/hosts.md#配置)要用自己的机器人令牌，存在系统钥匙串里。

[`.gitignore`](.gitignore) 会忽略常见的本地凭据文件，但无法保护已经跟踪的文件。安装 [Gitleaks](https://github.com/gitleaks/gitleaks) 后，可在仓库根目录执行 `gitleaks git --staged --redact=100` 检查暂存内容。发现已公开的密钥时，先在签发平台撤销并更换。

### 个人生活知识库

[P-LifeLibrary 的查询规则](AGENTS.md#个人生活知识库)适用于已有笔记回顾、选购和日常生活决策。知识库在仓库外独立维护，保存长期笔记。指定任务的跟踪进度仍从[个人记录](#个人记录)读取，现价和库存另向平台核实。

`python3 -B agent.py list` 在 `knowledge_bases.life-library` 下列出配置，不访问个人文件。默认入口是仓库根目录下的软链接 `./P-LifeLibrary`。助手需要有原库的读取权限。设置环境变量 `PERSONAL_AGENT_LIFE_LIBRARY` 可优先使用指定的绝对路径。

Git 忽略这个软链接。新克隆仓库后，如果原库与仓库在同一父目录下，在仓库根目录运行以下命令即可创建入口。通过软链接编辑文件会直接修改原库。

```sh
if [ -f ../P-LifeLibrary/README.md ] && [ ! -e ./P-LifeLibrary ] && [ ! -L ./P-LifeLibrary ]; then
  ln -s ../P-LifeLibrary ./P-LifeLibrary
fi
```

检索、入库和体检分别见 [recall](skills/recall/SKILL.md)、[collect](skills/collect/SKILL.md) 和 [library-maintenance](skills/library-maintenance/SKILL.md)。查询默认只读，不写入任务历史。只在用户明确要求更新知识库时改动原库，笔记、附件和真实索引留在库内。

### 判断读到了多少

新回执在 `source-result/1` 中增加 `coverage`。`returned` 只数整理后保留的条目，读帖时数摘录，视频数字幕段。`limit` 仅在上限和条目单位一致时给出。`missing` 仍说明哪些部分没核实。旧回执缺少 `coverage` 时，读取范围未知。

小红书用 `requested_parts` 和 `covered_parts` 分别记录请求和实际核实的部分。未要求读取作者回复时，不能断言作者没有回复。PanSou 补查受阻时会保留首查取得的链接，`status` 为 `partial`，`attempts` 记录两次结果。应同时检查 `error.code`，遇到受阻码就停止本轮同一来源的自动读取。

例如淘宝 OpenCLI 返回 3 条评价、请求上限为 20 时，会得到以下范围信息。结合 `missing` 中的 `negative_reviews` 和 `followups`，可以报告“只读了第一页的 3 条评价，未单独核查差评和追评”。

```json
{"returned": 3, "limit": 20, "window": "first_page", "stop_reason": "tool_limit"}
```

| `stop_reason` | 可以得出的结论 |
|---|---|
| `user_limit` | 已达到本次请求的条数上限，是否还有更多未知 |
| `tool_limit` | 工具限制了范围，如淘宝评价第一页或拼多多搜索首屏 |
| `host_cutoff` | 宿主明确报告了截断 |
| `end_of_list` | 有明确的末页信号。知乎 CLI 回答仍然是摘要 |
| `unknown` | 没有足够信息解释停止原因 |
| `empty`、`blocked`、`failed`、`not_attempted` | 分别表示确认空结果、受阻、失败、未执行。后三者都不能解释成零匹配 |

## 仓库结构

| 目录或文件 | 用途 |
|---|---|
| [agent.py](agent.py) 和 [catalog.json](catalog.json) | 统一命令入口，登记来源、个人知识库、技能、依赖和指南 |
| [core/](core/) | [平台入口](core/platforms.py)、[适配器协议](core/adapters.py)、[路由](core/routing.py)、[本机预检](core/preflight.py)、[执行](core/execution.py)、[错误分类](core/errors.py)、[回执](core/receipts.py)、[工作区](core/workspace.py)、[知识库](core/library.py)和[目录校验](core/catalog.py) |
| [sources/](sources/) | 每个平台维护自己的读取动作、许可名单、ID 解析和回执格式。[小红书](sources/xiaohongshu/hosts.md)通过适配器接入公共接口，保留独立的多路径命令 |
| [skills/](skills/) | 每项任务维护一套判断规则和操作说明。见[购物比价](skills/shopping/references/workflow.md)、[租房跟踪](skills/xhs-rent/references/workflow.md)和[租房试跑示例](skills/xhs-rent/references/example.md) |
| [tests/](tests/) | 离线回归、[测试样例](tests/fixtures/)和[直签多轮回放](tests/scenarios/xhs-rent/README.md) |

### 使用和扩展

所有宿主共用 [skills/](skills/) 下的源码和仓库中的 `core/`、`sources/`，无需创建 `.agents/skills` 或 `.claude/skills`。

在仓库根目录用 `python3 -B agent.py skill <技能名> …` 查看指令型技能或运行技能脚本，用 `python3 -B agent.py source <平台名> …` 调用平台工具。技能说明中的相对路径以该技能目录为准。解析分享二维码可选装 Pillow 和 zxing-cpp。直接读取 YouTube 已有字幕可选用 [youtube-transcript-api 1.2.6](https://pypi.org/project/youtube-transcript-api/1.2.6/)，未安装时仍可整理给定字幕。

新增平台时，只在 [catalog.json](catalog.json) 的 `sources` 登记名称、说明、入口和指南。普通入口为 `adapter.py`。在该模块声明 `ACTIONS` 和 `DESCRIBE`，实现 `routes` 和 `parse`。需要专门校验归属时实现 `validate_receipt`，固定的首屏范围写在 `READ_WINDOWS`。需要按商品或视频标识去重时，登记 `citation_domains` 并实现 `citation_url`。独立命令可参照[小红书适配器](sources/xiaohongshu/adapter.py)实现同一接口。

`list --brief` 只读取目录。普通命令按需校验选中的入口，完整 `list` 和 `doctor` 从适配器生成动作列表并核对技能声明。根目录的 `doctor` 不会访问个人知识库、检查登录或请求平台。检查某个平台本机依赖时用 `source <平台名> doctor`（限提供该子命令的来源）。

新增技能时，在 `skills/<技能名>/` 写 `SKILL.md`，登记所用来源。指令型技能的 `entry` 和 `guide` 都指向这一个文件。需要本地计算时才把 `entry` 指向 Python 脚本，并补充样例。脚本直接导入共用模块，不复制代码或创建链接。

### T3 跨线程检索

问“上次为什么选这个方案？”时，助手按[检索规则](skills/thread-memory/SKILL.md)搜索本项目的历史线程，回读相关原文并给出出处。新线程不预读历史，检索不保存摘要或进度。需要长期保存的内容可明确要求用 [collect](skills/collect/SKILL.md) 写入个人知识库。

### 个人记录

只查询时不写入任务历史。用户要求跟踪后，本机按个人、技能和任务隔离，默认路径为 `~/.local/share/personal-agent/<profile>/<skill>/<task>.jsonl`。用 `PERSONAL_AGENT_HOME` 指定独立的绝对路径。

记录是本机明文，不自动同步。只保留可复查的标识和脱敏摘要。凭据、作者账号、门牌、联系方式、截图和整篇原文不入库。用户明确要求后才能导出、导入或清除。站内动作只读，不发私信、不代付款、不后台轮询。

### 验证

在仓库根目录运行 `python3 -B -m unittest discover -s tests`。测试使用虚构材料和临时目录，已在 macOS 上执行。Linux 尚未实机复验。离线测试不衡量线上平台可用性或现实找房命中率。
