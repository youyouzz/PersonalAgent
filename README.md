# PersonalAgent

把你常用的平台接给现有的 AI 助手。**平台源负责读取，技能负责判断，个人工作区保留你明确要求记住的进度。** 换助手时，只要能访问同一工作区，就能继续上次的任务。

| 技能 | 任务 | 材料或平台 |
|---|---|---|
| [search](skills/search/SKILL.md) | 根据需要的证据选择一个来源，有缺口再补查 | 宿主网页、[AnySearch](sources/anysearch/hosts.md)、[Exa](sources/exa/hosts.md)、[Wikidata](sources/wikidata/hosts.md) 和既有平台 |
| [macro-analysis](skills/macro-analysis/SKILL.md) | 增量更新中国宏观指标，分析年龄结构、出生与老龄化情景，测算美元和港元的人民币回报，复核历史预测 | 外汇局、央行、财政部、统计局、海关数据和联合国人口参数 |
| [music-recommend](skills/music-recommend/SKILL.md) | 对照收藏和听歌报告，筛选歌曲、按场景推荐，排除已知收藏与重复版本 | [QQ 音乐官方接口与用户材料](sources/qqmusic/hosts.md)，仅按需读取，不写入账号 |
| [shopping](skills/shopping/SKILL.md) | 核对同款规格、材质和评价，按实际采购量比较含运费的总价，按需记住价格和取舍 | 默认查[淘宝／天猫](sources/taobao/hosts.md)和[拼多多](sources/pinduoduo/hosts.md)。批发加查 [1688](sources/1688/hosts.md)，二手加查[闲鱼](sources/xianyu/hosts.md) |
| [xhs-rent](skills/xhs-rent/SKILL.md) | 从[片区找小区](skills/xhs-rent/references/communities.md)，再找业主本人出租的线索，跟踪费用，准备[看房和交接](skills/xhs-rent/references/visit.md) | 住建名录和贝壳公开介绍辅助核名。[小红书](sources/xiaohongshu/hosts.md)找帖，明确接受引荐才开启 `--include-referrals` |
| [social-news](skills/social-news/SKILL.md) | 汇总国内外社媒新闻，合并同源转载，核对新进展和更正。默认看北京时间近 24 小时 | 小红书、知乎、Reddit、X、B 站、YouTube 等可用来源，结合公开网页和原始公告 |
| [recall](skills/recall/SKILL.md) | 找回旧笔记或收藏，跨主题定位到小节和 CSV 记录 | P-LifeLibrary 实时目录和原文，只读 |
| [collect](skills/collect/SKILL.md) | 对照旧笔记整理资料，授权入库后维护标签、摘要和索引 | 链接、摘录、图片和 P-LifeLibrary |
| [investigate](skills/investigate/SKILL.md) | 核查具体说法，追溯同源转载，找出反例和适用条件 | 原始网页、[知乎](sources/zhihu/hosts.md)、小红书、[Reddit](sources/reddit/hosts.md) 和 [X](sources/x/hosts.md) 等 |
| [wrap-up](skills/wrap-up/SKILL.md) | 总结这轮改了什么决定、为什么、下一步从哪继续 | 当前对话、指定的交接材料或任务记录 |
| [library-maintenance](skills/library-maintenance/SKILL.md) | 检查索引、标签、摘要、断链、重复、导航遗漏和需要复核的旧内容 | 本地 P-LifeLibrary，只读检查 |
| [travel](skills/travel/SKILL.md) | 安排行程，核对时间、交通、预算、预约和天气备选 | [携程集团 Trip.com 国际站](sources/trip/hosts.md)只读查酒店、机票、火车票和租车报价，结合用户材料、官方信息和亲历帖 |
| [video-digest](skills/video-digest/SKILL.md) | 读完可用字幕，由助手按主题总结结论、论据、数据、分歧和适用条件 | [B 站](sources/bilibili/hosts.md)、[YouTube](sources/youtube/hosts.md) 和给定字幕 |

平台也可以单独用。接入选型和局限见[调研记录](docs/跨平台个人助手与租房技能调研.md#平台接入候选)。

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
- “根据我的 QQ 音乐月报、每日推荐和猜你喜欢挑 30 首，每位歌手最多两首。没有读到收藏就注明。”

新闻简报、整理、核查和交接默认只在对话里交付。要写入个人知识库时，明确说把哪些内容存入 P-LifeLibrary。

在仓库根目录使用 Python 3.9+。下列命令都在本机运行，不需要模型密钥、登录或后台服务。

```sh
# 查看已登记的平台源、个人知识库和技能
python3 -B agent.py list

# 只显示技能说明，不会启动模型、访问网页或写入笔记
python3 -B agent.py skill social-news
python3 -B agent.py skill collect
python3 -B agent.py skill investigate
python3 -B agent.py skill wrap-up
python3 -B agent.py skill travel
python3 -B agent.py skill video-digest
python3 -B agent.py skill recall --help
python3 -B agent.py skill library-maintenance --help

# 查询接口要求，再按本机具备且获准的能力生成步骤
python3 -B agent.py source taobao describe --action reviews
python3 -B agent.py source trip describe --action trains
python3 -B agent.py source taobao route --local --action sku --target 900000000001 --have opencli,host.browser
python3 -B agent.py source xiaohongshu route --local --action search --have host.browser --query "深圳 二手沙发"

# 生成购物检索步骤，回放五个虚构报价
python3 -B agent.py skill shopping plan --local --query '示例 A 四件套' --have host.browser
python3 -B agent.py skill shopping plan --local --query '示例 A 四件套' --include-1688 --overseas --have opencli
python3 -B agent.py skill shopping compare < tests/fixtures/shopping.json

# 查看外部 CLI 是否在 PATH，生成淘宝详情读取命令
python3 -B agent.py source taobao doctor
python3 -B agent.py source taobao route --local --action detail --target 900000000001 --have opencli

# 使用租房技能生成检索计划，并回放一批虚构材料
python3 -B agent.py skill xhs-rent plan --brief --community 大冲新城花园 --alias 大涌新城花园
python3 -B agent.py skill xhs-rent rank --today 2026-12-18 --budget 5600 < tests/fixtures/xhs-out-of-order.json
```

购物样例中，39 元的枕套单列，天猫四件套按 299 + 8 − 30 得到 277 元，与拼多多同款单买价 280.50 元同组。拼多多 257.90 元的券后拼单资格尚未确认，闲鱼缺交付成本，两条都留在待核区。可直接查看[输入样例](tests/fixtures/shopping.json)和[比价流程](skills/shopping/references/workflow.md)。

### 公开搜索

自然提问即可。助手按 [search](skills/search/SKILL.md) 识别证据类型，规划器按本轮获准的路径选一处。一般问题默认查宿主网页，找相关研究优先 Exa，查论文题名、影视资料或公众号线索优先 AnySearch，消歧和结构化关系优先 Wikidata。用户指定的来源、离线范围和个人知识库规则优先。

```sh
# 只做本机规划，不联网
python3 -B agent.py skill search plan --local --intent research --query "城市绿地降温 实地研究" --have host.websearch,exa-mcp
python3 -B agent.py skill search plan --local --intent research --query "城市绿地降温 实地研究" --tried exa --gap blocked --have host.websearch

# 实际查询公开实体，仅在已获准时执行
python3 -B agent.py source wikidata describe --action search
python3 -B agent.py skill search run --local --intent entity --query 上海 --have wikidata-mcp --limit 3
```

三条新路径可由宿主连接官方远程 MCP，也可由本机 Python 标准库直连。两种入口共用服务和匿名限额，同一查询只执行一次。连接地址及客户端标识见各来源指南。无需密钥，遇限流就停止该来源。脚本只执行选中的一次匿名检索，其他来源交回宿主执行。结果中的摘要只作线索。

### 宏观经济与换汇

在仓库根目录执行 `python3 -B agent.py skill macro-analysis run`。首次回填官方数据，后续只查到期和缺漏部分。打开本地 `data/macro/latest.md` 阅读报告。数据库、报告及历史版本均已排除在 Git 之外。

```sh
python3 -B agent.py skill macro-analysis status
python3 -B agent.py skill macro-analysis run --module population
python3 -B agent.py skill macro-analysis update --module forex
python3 -B agent.py skill macro-analysis analysis --offline
python3 -B agent.py skill macro-analysis fx --currency HKD --entry 0.87 --exit 0.85 --foreign-return 3
```

更多命令、来源和假设见[宏观分析技能](skills/macro-analysis/SKILL.md)。

### 本地密钥与公开仓库

克隆后请使用自己的凭据。优先通过系统钥匙串或当前进程的环境变量提供密钥。不要把密钥粘贴到聊天、源码、示例、个人笔记或提交说明里。项目不会自动加载 `.env`。

[`.gitignore`](.gitignore) 会忽略常见的本地凭据文件，但无法保护已经跟踪的文件。安装 [Gitleaks](https://github.com/gitleaks/gitleaks) 后，可在仓库根目录执行 `gitleaks git --staged --redact=100` 检查暂存内容。仓库的[扫描配置](.gitleaks.toml)保留默认规则，并补充了 QQ 音乐密钥格式。发现已公开的密钥时，先在签发平台撤销并更换。

### QQ 音乐个性化推荐

先用虚构样例离线回放。两条命令都不联网、不留存记录。

```sh
python3 -B agent.py skill music-recommend profile < tests/fixtures/qqmusic/demo.json
python3 -B agent.py skill music-recommend rank --scene 深夜 --strict-scene --count 3 < tests/fixtures/qqmusic/demo.json
```

在线查询按[接入指南](sources/qqmusic/hosts.md)配置进程环境变量 `QQMUSIC_API_KEY` 或 macOS 钥匙串，并逐项确认授权。以下示例只读月报、每日推荐和电台。要排除收藏，另用 `--playlist` 指定作为收藏的歌单 ID 或完整链接。可用 `--candidate-playlist` 提供候选，两种用途分开。没有提供「我喜欢」时，不承诺推荐曲目全部未收藏。

```sh
python3 -B agent.py source qqmusic describe --action report
python3 -B agent.py source qqmusic describe --action daily
python3 -B agent.py source qqmusic describe --action radio
python3 -B agent.py skill music-recommend plan --local --have qqmusic-api --period month --daily --radio
python3 -B agent.py skill music-recommend recommend --via qqmusic-api --period month --daily --radio --count 30
```

详见[排序、场景注释及回放](skills/music-recommend/references/workflow.md)。这里的 collect 子命令仅把指定数据的回执输出到标准输出。个人音乐数据不写入知识库或仓库。

### 个人生活知识库

[P-LifeLibrary 的查询规则](AGENTS.md#个人生活知识库)适用于研究回顾、理财、经济、宏观趋势、选购和个人决策。知识库在仓库外独立维护，保存长期笔记。指定任务的跟踪进度仍从[个人记录](#个人记录)读取，现价和库存另向平台核实。

`python3 -B agent.py list` 在 `knowledge_bases.life-library` 下列出配置，不访问个人文件。默认入口是仓库根目录下的软链接 `./P-LifeLibrary`。助手需要有原库的读取权限。设置环境变量 `PERSONAL_AGENT_LIFE_LIBRARY` 可优先使用指定的绝对路径。

Git 忽略这个软链接。新克隆仓库后，如果原库与仓库在同一父目录下，在仓库根目录运行以下命令即可创建入口。通过软链接编辑文件会直接修改原库。

```sh
if [ -f ../P-LifeLibrary/README.md ] && [ ! -e ./P-LifeLibrary ] && [ ! -L ./P-LifeLibrary ]; then
  ln -s ../P-LifeLibrary ./P-LifeLibrary
fi
```

助手先读库内导航，再按 [recall](skills/recall/SKILL.md) 跨目录查找资料。脚本只用 Python 标准库，在内存中生成目录。宿主助手根据问题理解主题、扩展检索词、选择原文和归纳证据。命令行也能独立筛选候选。

```sh
library="${PERSONAL_AGENT_LIFE_LIBRARY:-./P-LifeLibrary}"
cat "$library/README.md"
python3 -B agent.py skill recall index
python3 -B agent.py skill recall search 退休 降息 租金
python3 -B agent.py skill recall search --tag 养老
python3 -B agent.py skill recall search --literal 现金流 --limit 20
# 将示例路径和行号替换为查询返回的值
python3 -B agent.py skill recall read '示例/长期计划.md' --line 18 --count 12
python3 -B agent.py skill library-maintenance
```

检索会扫描可读的 Markdown 和 CSV，包括未列入导航的文件。根导航、助手规则、隐藏文件、附件和库内软链接不作为检索资料。多词查询取并集，标题、标签和小节优先，正文与 CSV 记录补漏。对较长的中文问句，`related` 标出字词重合的近似候选。使用 `--literal` 可关闭近似匹配。返回行号从 1 开始。结合 `coverage`、`missing`、`metadata_issues` 区分扫描缺口、返回条数限制、标签缺失和未命中。

笔记的标签和一句话摘要随正文保存，详见 [collect 入库格式](skills/collect/SKILL.md#入库时维护检索信息)。旧笔记无须迁移也可检索。CSV 保持原格式，目录只提取相对路径、文件标题和已有的标签列，不保存账单行。可选的 `index.json` 只保存在原库，供其他工具直接读目录。运行 `python3 -B skills/collect/scripts/index.py` 只检查快照。明确授权入库后加 `--write` 生成或刷新快照。查库不依赖快照，手动改过的笔记也能立即找到。

查询默认只读，不写入任务历史。目录不可访问或只读到部分资料时，说明限制并继续处理可用材料。只在用户明确要求更新知识库时改动原库，笔记、附件和真实索引留在库内。

### 实际读取平台

明确要求查看淘宝购物车时，按[购物车指南](sources/taobao/hosts.md#5-按需只读购物车)使用 OpenCLI 的只读动作 `cart`。默认购物搜索不读取购物车，也不把购物车展示价纳入比价。

- 用 `source <平台> describe --action <动作>` 查参数和示例。`paths` 按路径列出执行者、登录要求、额度消耗、可读部分和局限。`local` 的 `true` 表示本机依赖检查通过，`false` 表示确定缺少依赖，`null` 表示无法判断。登录、权限和剩余额度仍需宿主确认。
- 生成本机步骤时给 `route` 或购物 `plan` 加 `--local`。它只从 `--have` 声明的已授权路径中排除确定不可用的选项，原因见 `preflight`。例如缺少淘宝 SKU 命令时，声明了浏览器才会保留浏览器。为其他机器生成计划时可省略 `--local`。`describe`、`doctor` 和计划命令都不会访问平台。
- 电商来源和知乎支持用 `run --via opencli` 或 `run --via zhihu-cli` 显式执行相应只读动作。知乎 CLI 会识别 macOS 和 Linux 上的官方安装目录，可用 `PERSONAL_AGENT_ZHIHU_CLI` 指定其他绝对路径。调用可能消耗额度，另需 `--allow-metered`。浏览器和知乎 MCP 由宿主操作。小红书沿用[自己的接入流程](sources/xiaohongshu/hosts.md)。
- [Trip.com](sources/trip/hosts.md) 可用 `run --via trip-mcp` 通过 Python 标准库直连官方 MCP，无需账号或密钥。宿主已接入同一服务时，也可由宿主查询后用 `normalize` 整理结果。两种方式选一种。国际站报价仅供参考，预订前须复核价格和余量。
- 视频标题优先用宿主 WebSearch。获准使用对应平台的浏览器会话后，[B 站](sources/bilibili/hosts.md) 和 [YouTube](sources/youtube/hosts.md) 可用 `--via opencli-text` 直接读官方已有字幕，不打开首页或播放页。B 站原有 `--via opencli` 会打开首页，只有宿主已阻止媒体请求时才可声明 `--media-blocked`。YouTube 也支持单独选用匿名文本读取器。两者都支持直接整理给定字幕。
- 视频总结在 `run` 或 `normalize` 的 `--action read` 后加 `--for-digest`，把所选字幕轨的全部可用文本按编号交给当前助手。命令只准备材料，助手读完后跨段合并观点，默认不输出时间线。两边的文本读取器都可在明确要求时用 `--copy` 或 `--copy timed` 写入 macOS 剪贴板。
- 现成工具输出交给平台的 `normalize`，按顺序把回执数组交给购物技能的 `prepare`。宿主对照证据核实具体规格、价格条件和评论归属，再运行 `compare`。仅用户给材料时可以直接整理成商品事实，不需要安装外部 CLI。
- 登录、验证、额度、限流或平台限制会阻止继续访问该来源。空返回、读取不完整、明确没有匹配分别报告。离线回放验证接口和判断规则，不能保证线上页面或账号可用。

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
| `end_of_list` | 有明确的末页信号。知乎 CLI 回答仍然是摘要，QQ 音乐歌单还要核对页序和总数 |
| `unknown` | 没有足够信息解释停止原因 |
| `empty`、`blocked`、`failed`、`not_attempted` | 分别表示确认空结果、受阻、失败、未执行。后三者都不能解释成零匹配 |

## 仓库结构

| 目录或文件 | 用途 |
|---|---|
| [agent.py](agent.py) 和 [catalog.json](catalog.json) | 统一命令入口，登记平台动作、个人知识库、技能和指南 |
| [core/](core/) | [通用平台入口](core/platforms.py)、[能力选择与降级](core/routing.py)、[回执校验与观察编号](core/receipts.py)、[个人工作区](core/workspace.py)、[知识库读取与索引](core/library.py)、[目录校验](core/catalog.py) |
| [sources/](sources/) | 每个平台维护自己的读取动作、许可名单、ID 解析和回执格式。见[小红书接入](sources/xiaohongshu/hosts.md) |
| [skills/](skills/) | 每项任务维护一套判断规则和操作说明。见[购物比价](skills/shopping/references/workflow.md)和[租房跟踪](skills/xhs-rent/references/workflow.md) |
| [tests/](tests/) | 离线回归、[测试样例](tests/fixtures/)和[直签多轮回放](tests/scenarios/xhs-rent/README.md) |
| [docs/](docs/) | [架构与实施计划](docs/通用个人助手实施计划.md)、[15 个参考项目](docs/通用个人助手源码取舍.md)、[实测范围](docs/首版验收记录.md)、[租房核验与跟踪示例](docs/renting/README.md) |

### 使用和扩展

所有宿主共用 [skills/](skills/) 下的源码和仓库中的 `core/`、`sources/`，无需创建 `.agents/skills` 或 `.claude/skills`。

在仓库根目录用 `python3 -B agent.py skill <技能名> …` 查看指令型技能或运行技能脚本，用 `python3 -B agent.py source <平台名> …` 调用平台工具。技能说明中的相对路径以该技能目录为准。解析分享二维码可选装 Pillow 和 zxing-cpp。直接读取 YouTube 已有字幕可选用 [youtube-transcript-api 1.2.6](https://pypi.org/project/youtube-transcript-api/1.2.6/)，未安装时仍可整理给定字幕。

新增平台时，在 `sources/<平台名>/` 实现只读动作和回执校验，在适配器的 `DESCRIBE` 中声明调用示例与路径限制。固定的首屏或第一页范围写在 `READ_WINDOWS` 中，供说明和回执共用。使用公共平台入口的适配器在 [core/platforms.py](core/platforms.py) 的 `SOURCES` 登记，再在 [catalog.json](catalog.json) 声明入口、指南和支持的动作。

新增技能时，在 `skills/<技能名>/` 写 `SKILL.md`，登记所用来源。指令型技能的 `entry` 和 `guide` 都指向这一个文件。需要本地计算时才把 `entry` 指向 Python 脚本，并补充样例。脚本直接导入共用模块，不复制代码或创建链接。

### 个人记录

只查询时不写入任务历史。用户要求跟踪后，本机按个人、技能和任务隔离，默认路径为 `~/.local/share/personal-agent/<profile>/<skill>/<task>.jsonl`。用 `PERSONAL_AGENT_HOME` 指定独立的绝对路径。租房技能兼容旧的 `RENTAGENT_HOME` 和已有的 `~/.local/share/rentagent/`，不会自动迁移或删除旧数据。

记录是本机明文，不自动同步。只保留可复查的标识和脱敏摘要。凭据、作者账号、门牌、联系方式、截图和整篇原文不入库。用户明确要求后才能导出、导入或清除。站内动作只读，不发私信、不代付款、不后台轮询。

### 验证

在仓库根目录运行 `python3 -B -m unittest discover -s tests`。测试使用虚构材料和临时目录，已在 macOS 上执行。Linux 尚未实机复验。离线测试不衡量线上平台可用性或现实找房命中率。
