# PersonalAgent

把你常用的平台接给现有的 AI 助手。**平台源负责读取，技能负责判断，个人工作区保留你明确要求记住的进度。** 换助手时，只要能访问同一工作区，就能继续上次的任务。

| 技能 | 任务 | 材料或平台 |
|---|---|---|
| [search](skills/search/SKILL.md) | 根据需要的证据选择一个来源，有缺口再补查 | 宿主网页、[Wikidata](sources/wikidata/hosts.md)、[Telegram 搜索群](sources/telegram/hosts.md)、[PanSou 网盘搜索](sources/pansou/hosts.md)和既有平台 |
| [shopping](skills/shopping/SKILL.md) | 核对同款规格、材质和评价，按实际采购量比较含运费的总价，按需记住价格和取舍 | 默认查[淘宝／天猫](sources/taobao/hosts.md)和[拼多多](sources/pinduoduo/hosts.md)。批发加查 [1688](sources/1688/hosts.md)，二手加查[闲鱼](sources/xianyu/hosts.md) |
| [xhs-rent](skills/xhs-rent/SKILL.md) | 从[片区找小区](skills/xhs-rent/references/communities.md)，再找业主本人出租的线索，跟踪费用，准备[看房和交接](skills/xhs-rent/references/visit.md) | 住建名录和贝壳公开介绍辅助核名。[小红书](sources/xiaohongshu/hosts.md)找帖，明确接受引荐才开启 `--include-referrals` |
| [social-news](skills/social-news/SKILL.md) | 汇总国内外社媒新闻，合并同源转载，核对新进展和更正。默认看北京时间近 24 小时 | 小红书、知乎、Reddit、X、B 站、YouTube 等可用来源，结合公开网页和原始公告 |
| [recall](skills/recall/SKILL.md) | 找回旧笔记或收藏，跨主题定位到小节和 CSV 记录 | P-LifeLibrary 实时目录和原文，只读 |
| [thread-memory](skills/thread-memory/SKILL.md) | 继续上次讨论，查历史决定和待办，按授权定期整理 | 本项目的 T3 对话与本机脱敏摘要 |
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
# 查看已登记的平台源、个人知识库和技能
python3 -B agent.py list

# 只显示技能说明，不会启动模型、访问网页或写入笔记
python3 -B agent.py skill social-news
python3 -B agent.py skill recall --help

# 查询接口要求，再按本机具备且获准的能力生成步骤
python3 -B agent.py source taobao describe --action reviews
python3 -B agent.py source xiaohongshu route --local --action search --have host.browser --query "深圳 二手沙发"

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
| [agent.py](agent.py) 和 [catalog.json](catalog.json) | 统一命令入口，登记平台动作、个人知识库、技能和指南 |
| [core/](core/) | [通用平台入口](core/platforms.py)、[回执校验与观察编号](core/receipts.py)、[个人工作区](core/workspace.py)、[知识库读取与索引](core/library.py)、[目录校验](core/catalog.py) |
| [sources/](sources/) | 每个平台维护自己的读取动作、许可名单、ID 解析和回执格式。小红书暂有独立入口，见[小红书接入](sources/xiaohongshu/hosts.md) |
| [skills/](skills/) | 每项任务维护一套判断规则和操作说明。见[购物比价](skills/shopping/references/workflow.md)、[租房跟踪](skills/xhs-rent/references/workflow.md)和[租房试跑示例](skills/xhs-rent/references/example.md) |
| [tests/](tests/) | 离线回归、[测试样例](tests/fixtures/)和[直签多轮回放](tests/scenarios/xhs-rent/README.md) |

### 使用和扩展

所有宿主共用 [skills/](skills/) 下的源码和仓库中的 `core/`、`sources/`，无需创建 `.agents/skills` 或 `.claude/skills`。

在仓库根目录用 `python3 -B agent.py skill <技能名> …` 查看指令型技能或运行技能脚本，用 `python3 -B agent.py source <平台名> …` 调用平台工具。技能说明中的相对路径以该技能目录为准。解析分享二维码可选装 Pillow 和 zxing-cpp。直接读取 YouTube 已有字幕可选用 [youtube-transcript-api 1.2.6](https://pypi.org/project/youtube-transcript-api/1.2.6/)，未安装时仍可整理给定字幕。

新增平台时，在 `sources/<平台名>/` 实现只读动作和回执校验，在适配器的 `DESCRIBE` 中声明调用示例与路径限制。固定的首屏或第一页范围写在 `READ_WINDOWS` 中，供说明和回执共用。使用公共平台入口的适配器在 [core/platforms.py](core/platforms.py) 的 `SOURCES` 登记，再在 [catalog.json](catalog.json) 声明入口、指南和支持的动作。

新增技能时，在 `skills/<技能名>/` 写 `SKILL.md`，登记所用来源。指令型技能的 `entry` 和 `guide` 都指向这一个文件。需要本地计算时才把 `entry` 指向 Python 脚本，并补充样例。脚本直接导入共用模块，不复制代码或创建链接。

### T3 跨线程记忆

T3 普通新线程按项目指令在首轮运行 `python3 -B agent.py skill thread-memory startup --project <当前项目ID>`。精简索引只列有效主题，最多 1200 个字符。问“推荐个音箱”时，即使没说“按我的偏好”，助手也会按相关主题查摘要、核对原文。索引截断不影响完整检索。限定材料、禁用记忆、定时任务和子任务跳过启动步骤。

问“上次这个方案为什么改了？”时，助手先用主题找线索，再核对原对话。也可以运行 `python3 -B agent.py skill thread-memory index` 查看主题，用 `search 关键词` 查摘要，用 `status` 查看起始时间和各线程进度。没有命中也可以按需回查更早的 T3 原文。

自动整理在 T3 的 Scheduled tasks 中单独启用或暂停。只处理授权时间起本项目的用户对话。偏好、决定、待办、经验和进度一起存入主工作区的 `.private/memory/t3/state.jsonl`，本机明文，已忽略，不同步到个人知识库。暂停保留历史，恢复后补处理未读消息。新克隆默认不开启。详见[回查和整理规则](skills/thread-memory/SKILL.md)。

### 个人记录

只查询时不写入任务历史。用户要求跟踪后，本机按个人、技能和任务隔离，默认路径为 `~/.local/share/personal-agent/<profile>/<skill>/<task>.jsonl`。用 `PERSONAL_AGENT_HOME` 指定独立的绝对路径。

记录是本机明文，不自动同步。只保留可复查的标识和脱敏摘要。凭据、作者账号、门牌、联系方式、截图和整篇原文不入库。用户明确要求后才能导出、导入或清除。站内动作只读，不发私信、不代付款、不后台轮询。

### 验证

在仓库根目录运行 `python3 -B -m unittest discover -s tests`。测试使用虚构材料和临时目录，已在 macOS 上执行。Linux 尚未实机复验。离线测试不衡量线上平台可用性或现实找房命中率。
