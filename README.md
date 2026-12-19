# PersonalAgent

把你常用的平台接给现有的 AI 助手。**平台源负责读取，技能负责判断，个人工作区保留你明确要求记住的进度。** 换助手时，只要能访问同一工作区，就能继续上次的任务。

| 技能 | 任务 | 平台 |
|---|---|---|
| [shopping](skills/shopping/SKILL.md) | 对齐同款规格，核对材质、差评和追评，计算含运费的到手价，按需保留价格历史 | 默认查[淘宝／天猫](sources/taobao/hosts.md)和[拼多多](sources/pinduoduo/hosts.md)，二手需求可加查[闲鱼](sources/xianyu/hosts.md)。使用体验可补查[知乎](sources/zhihu/hosts.md)和[小红书](sources/xiaohongshu/hosts.md)，公众号由技能直接使用宿主自带的网页搜索 |
| [xhs-rent](skills/xhs-rent/SKILL.md) | 默认只找业主本人出租的线索，跟踪费用与个人决定。仅明确接受租客引荐时开启 `--include-referrals` | 小红书 |

平台也可以单独用。接入选型和局限见[调研记录](docs/跨平台个人助手与租房技能调研.md#平台接入候选)。

## 从哪里开始

在仓库根目录使用 Python 3.9+。下列命令都在本机运行，不需要模型密钥、登录或后台服务。

```sh
# 查看已登记的平台源、个人知识库和技能
python3 -B agent.py list

# 单独使用平台源，为指定能力生成搜索步骤
python3 -B agent.py source xiaohongshu route --action search --have host.browser --query "深圳 二手沙发"

# 生成购物检索步骤，回放五个虚构报价
python3 -B agent.py skill shopping plan --query '示例 A 四件套' --have host.browser
python3 -B agent.py skill shopping compare < tests/fixtures/shopping.json

# 查看外部 CLI 是否在 PATH，生成淘宝详情读取命令
python3 -B agent.py source taobao doctor
python3 -B agent.py source taobao route --action detail --target 900000000001 --have opencli

# 使用租房技能生成检索计划，并回放一批虚构材料
python3 -B agent.py skill xhs-rent plan --brief --community 大冲新城花园
python3 -B agent.py skill xhs-rent rank --today 2026-12-18 --budget 5600 < tests/fixtures/xhs-out-of-order.json
```

购物样例中，39 元的枕套单列，天猫四件套按 299 + 8 − 30 得到 277 元，与拼多多同款单买价 280.50 元同组。拼多多 257.90 元的券后拼单资格尚未确认，闲鱼缺交付成本，两条都留在待核区。可直接查看[输入样例](tests/fixtures/shopping.json)和[比价流程](skills/shopping/references/workflow.md)。

### 个人生活知识库

[P-LifeLibrary 的查询规则](AGENTS.md#个人生活知识库)适用于选购、生活决策和个人经验回顾。知识库在仓库外独立维护，保存长期笔记。指定任务的跟踪进度仍从[个人记录](#个人记录)读取，现价和库存另向平台核实。

`python3 -B agent.py list` 在 `knowledge_bases.life-library` 下列出配置，不访问个人文件。默认入口是仓库根目录下的软链接 `./P-LifeLibrary`。助手需要有原库的读取权限。设置环境变量 `PERSONAL_AGENT_LIFE_LIBRARY` 可优先使用指定的绝对路径。

Git 忽略这个软链接。新克隆仓库后，如果原库与仓库在同一父目录下，在仓库根目录运行以下命令即可创建入口。通过软链接编辑文件会直接修改原库。

```sh
if [ -f ../P-LifeLibrary/README.md ] && [ ! -e ./P-LifeLibrary ] && [ ! -L ./P-LifeLibrary ]; then
  ln -s ../P-LifeLibrary ./P-LifeLibrary
fi
```

助手先读库内导航，再用本地文件搜索定位相关笔记。以查找人体工学椅为例，在仓库根目录用 `rg` 只列出匹配的文件名。

```sh
library="${PERSONAL_AGENT_LIFE_LIBRARY:-./P-LifeLibrary}"
cat "$library/README.md"
rg -l -F -g '*.md' -- '人体工学椅' "$library/购物"
```

查询默认只读，不写入任务历史。目录不可访问或只读到部分资料时，说明限制并继续处理可用材料。只在用户明确要求更新知识库时改动原库，笔记和附件留在库内。

### 实际读取平台

- `plan` 和 `route` 只列出步骤。用 `--have` 逐个声明宿主已获准的能力。`doctor` 只检查本地命令和配置，不检查账号或登录状态。
- 电商来源和知乎支持用 `run --via opencli` 或 `run --via zhihu-cli` 显式执行相应只读动作。知乎 CLI 会识别 macOS 和 Linux 上的官方安装目录，可用 `PERSONAL_AGENT_ZHIHU_CLI` 指定其他绝对路径。调用可能消耗额度，另需 `--allow-metered`。浏览器和 MCP 由宿主操作。小红书沿用[自己的接入流程](sources/xiaohongshu/hosts.md)。
- 现成工具输出交给平台的 `normalize`，按顺序把回执数组交给购物技能的 `prepare`。宿主对照证据核实具体规格、价格条件和评论归属，再运行 `compare`。仅用户给材料时可以直接整理成商品事实，不需要安装外部 CLI。
- 登录、验证、额度、限流或平台限制会阻止继续访问该来源。空返回、读取不完整、明确没有匹配分别报告。离线回放验证接口和判断规则，不能保证线上页面或账号可用。

## 仓库结构

| 目录或文件 | 用途 |
|---|---|
| [agent.py](agent.py) 和 [catalog.json](catalog.json) | 统一命令入口，登记平台动作、个人知识库、技能和指南 |
| [core/](core/) | [通用平台入口](core/platforms.py)、[能力选择与降级](core/routing.py)、[回执校验与观察编号](core/receipts.py)、[个人工作区](core/workspace.py)、[目录校验](core/catalog.py) |
| [sources/](sources/) | 每个平台维护自己的读取动作、许可名单、ID 解析和回执格式。见[小红书接入](sources/xiaohongshu/hosts.md) |
| [skills/](skills/) | 每项任务维护一套判断规则和操作说明。见[购物比价](skills/shopping/references/workflow.md)和[租房跟踪](skills/xhs-rent/references/workflow.md) |
| [tests/](tests/) | 离线回归、[测试样例](tests/fixtures/)和[直签多轮回放](tests/scenarios/xhs-rent/README.md) |
| [docs/](docs/) | [架构与实施计划](docs/通用个人助手实施计划.md)、[15 个参考项目](docs/通用个人助手源码取舍.md)、[实测范围](docs/首版验收记录.md)、[租房核验与跟踪示例](docs/renting/README.md) |

### 使用和扩展

用助手打开整个仓库，从 [AGENTS.md](AGENTS.md) 开始，按需读取 [购物](skills/shopping/SKILL.md)或[租房](skills/xhs-rent/SKILL.md)的操作说明。所有宿主共用 [skills/](skills/) 下的源码和仓库中的 `core/`、`sources/`，无需创建 `.agents/skills` 或 `.claude/skills`。

在仓库根目录用 `python3 -B agent.py skill <技能名> …` 运行技能，用 `python3 -B agent.py source <平台名> …` 调用平台工具。技能说明中的相对路径以该技能目录为准。只有解析分享二维码需要 Pillow 和 zxing-cpp。

新增平台时，在 `sources/<平台名>/` 实现只读动作和回执校验，使用公共平台入口的适配器在 [core/platforms.py](core/platforms.py) 的 `SOURCES` 登记，再在 [catalog.json](catalog.json) 声明入口、指南和支持的动作。新增技能时，在 `skills/<技能名>/` 写 `SKILL.md`、脚本和样例，登记所用来源。脚本直接导入共用模块，不复制代码或创建链接。

### 个人记录

只查询时不写入任务历史。用户要求跟踪后，本机按个人、技能和任务隔离，默认路径为 `~/.local/share/personal-agent/<profile>/<skill>/<task>.jsonl`。用 `PERSONAL_AGENT_HOME` 指定独立的绝对路径。租房技能兼容旧的 `RENTAGENT_HOME` 和已有的 `~/.local/share/rentagent/`，不会自动迁移或删除旧数据。

记录是本机明文，不自动同步。只保留可复查的标识和脱敏摘要。凭据、作者账号、门牌、联系方式、截图和整篇原文不入库。用户明确要求后才能导出、导入或清除。站内动作只读，不发私信、不代付款、不后台轮询。

### 验证

在仓库根目录运行 `python3 -B -m unittest discover -s tests`。测试使用虚构材料和临时目录，已在 macOS 上执行。Linux 尚未实机复验。离线测试不衡量线上平台可用性或现实找房命中率。
