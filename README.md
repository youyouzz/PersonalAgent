# PersonalAgent

把你常用的平台接给现有的 AI 助手。**平台源负责读取，技能负责判断，个人工作区保留你明确要求记住的进度。** 换助手时，只要能访问同一工作区，就能继续上次的任务。

目前支持一个平台源 [小红书](sources/xiaohongshu/) 和一个完整技能 [xhs-rent](skills/xhs-rent/SKILL.md)。同一个小红书源也能处理[二手家具样例](tests/fixtures/furniture.json)，不要求输入租金、合同或户型。家具尚无独立技能。

## 从哪里开始

在仓库根目录使用 Python 3.9+。下列命令都在本机运行，不需要模型密钥、登录或后台服务。

```sh
# 看当前有哪些来源和技能
python3 -B agent.py list

# 单独使用平台源，为指定能力生成搜索步骤
python3 -B agent.py source xiaohongshu route --action search --have host.browser --query "深圳 二手沙发"

# 使用租房技能生成检索计划，并回放一批虚构材料
python3 -B agent.py skill xhs-rent plan --brief --community 大冲新城花园
python3 -B agent.py skill xhs-rent rank --today 2026-12-18 --budget 5600 < tests/fixtures/xhs-out-of-order.json
```

`route` 和 `plan` 只生成计划。实际搜索由宿主使用已获准的 CLI、MCP、浏览器或视觉工具完成。服务没有配置时仍可整理用户给的材料。遇到登录、验证码、限流或平台限制，应停止该来源的自动访问。

## 仓库结构

| 目录或文件 | 用途 |
|---|---|
| [agent.py](agent.py) 和 [catalog.json](catalog.json) | 统一命令入口，登记来源、技能、指南及依赖 |
| [core/](core/) | [能力选择与降级](core/routing.py)、[回执校验与观察编号](core/receipts.py)、[个人工作区](core/workspace.py)、[注册和打包](core/catalog.py) |
| [sources/](sources/) | 每个平台维护自己的读取动作、许可名单、ID 解析和回执格式。见[小红书接入](sources/xiaohongshu/hosts.md) |
| [skills/](skills/) | 每项任务维护一套判断规则和操作说明。见[租房跟踪](skills/xhs-rent/references/workflow.md) |
| [tests/](tests/) | 离线回归、[测试样例](tests/fixtures/)和[直签多轮回放](tests/scenarios/xhs-rent/README.md) |
| [docs/](docs/) | [架构与实施计划](docs/通用个人助手实施计划.md)、[15 个参考项目](docs/通用个人助手源码取舍.md)、[实测范围](docs/首版验收记录.md)、[租房核验与跟踪示例](docs/renting/README.md) |

### 安装和扩展

仓库只维护一份 [skills/](skills/) 源码。使用整个仓库时，从 [AGENTS.md](AGENTS.md) 或技能的 [SKILL.md](skills/xhs-rent/SKILL.md) 开始。前者说明如何使用整个项目，后者只描述一项任务。`skills/xhs-rent/agents/openai.yaml` 提供技能的显示名称和默认提示。

仓库默认不创建 `.agents/skills` 和 `.claude/skills`。依赖这些路径自动发现技能的宿主，可显式加载 `SKILL.md`，也可按需安装独立包。直接使用命令行不需要任何隐藏目录。

独立安装时，在根目录运行 `python3 -B agent.py pack xhs-rent`，再将 `dist/xhs-rent.zip` 解压到目标宿主的技能目录。包内包含共用模块和声明的平台依赖。单独拷贝源码中的技能子目录会缺少这些依赖。安装包可重新生成，不提交到 Git。只有解析分享二维码需要 Pillow 和 zxing-cpp。

新增平台时，在 `sources/<平台名>/` 实现只读动作和回执校验，在 [catalog.json](catalog.json) 登记入口、指南及打包所需的其他模块。新增技能时，在 `skills/<技能名>/` 写 `SKILL.md`、脚本和样例，登记所用来源。脚本直接导入共用模块，不复制代码或创建链接。

### 个人记录

只查询时不写入任务历史。用户要求跟踪后，本机按个人、技能和任务隔离，默认路径为 `~/.local/share/personal-agent/<profile>/<skill>/<task>.jsonl`。用 `PERSONAL_AGENT_HOME` 指定独立的绝对路径。租房技能兼容旧的 `RENTAGENT_HOME` 和已有的 `~/.local/share/rentagent/`，不会自动迁移或删除旧数据。

记录是本机明文，不自动同步。只保留可复查的标识和脱敏摘要。凭据、作者账号、门牌、联系方式、截图和整篇原文不入库。用户明确要求后才能导出、导入或清除。站内动作只读，不发私信、不代付款、不后台轮询。

### 验证

在仓库根目录运行 `python3 -B -m unittest discover -s tests`。测试使用虚构材料和临时目录，已在 macOS 上执行。Linux 尚未实机复验。离线测试不衡量线上平台可用性或现实找房命中率。
