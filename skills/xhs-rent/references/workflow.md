# 查询、跟踪与个人记录

相对技能目录运行 `python3 -B scripts/search.py`。所有命令在本机离线执行，JSON 从标准输入读入，结果写入标准输出。失败时查看标准错误，不能把命令失败解读成没有候选。以下示例均为虚构数据。

## 只查一次

```sh
python3 -B scripts/search.py plan --brief --community 大冲新城花园 --limit 10
python3 -B scripts/search.py rank --budget 5600 --today 2026-12-18 <<'JSON'
[{"url":"/explore/000000000000000000000001","community":"大冲新城花园","detail":true,"status":"offer","role":"owner","evidence":"作者自述本人出租","date":"2026-12-17","rent":5400,"fees":100}]
JSON
```

`plan` 默认直接给业主直租相关的检索词和链接数组，带 `--brief` 另给阅读预算和停止条件。用户明确接受原租客引荐时加 `--include-referrals`，另加转租检索词。宿主执行获准的实际检索。用户只给材料时直接用 `rank`。不带 `--today` 时以东八区今天为准，历史回放可显式指定基准日。需要临时整理时优先通过标准输入传数据，避免将材料写入代码仓库或命令历史。

`rank` 和 `track` 都接受以下输入，按已知信息选择。

- 脱敏事实数组。每个对象至少有站内笔记路径 `url`。数组仅说明整理了材料，无法据此断言已完成站内搜索。
- 单个或按执行顺序排列的一组[来源动作回执](../../../sources/xiaohongshu/hosts.md)。只有摘录时不会自动猜测作者身份或费用。失败或明确无结果也应传回执。
- `rent-batch/1` 将动作回执与已提取的事实连接起来。每条事实用从 0 开始的 `ref` 指向一项观察，依次是回执序号、条目序号。引用必须存在且唯一。ID、日期、观察时间、证据位置、摘要从该条目读取，不能由事实覆盖。先由宿主或模型提取原文明确支持的字段，脚本只校验结构和应用规则。

```json
{
  "schema": "rent-batch/1",
  "results": [{
    "schema": "source-result/1",
    "source": "xiaohongshu",
    "action": "read",
    "via": ["host.browser"],
    "status": "partial",
    "attempts": [{"via":"host.browser","result":"partial"}],
    "items": [{
      "key": "xiaohongshu:note:000000000000000000000001",
      "observed_at": "2026-12-18T10:00:00+08:00",
      "source_time": "2026-12-17",
      "scope": "body",
      "excerpt": "作者称自己家大冲新城花园两房出租，月租5400元，固定月费100元"
    }],
    "missing": ["author_replies"],
    "error": null
  }],
  "facts": [{"ref":[0,0],"community":"大冲新城花园","layout":"两房","status":"offer","role":"owner","rent":5400,"fees":100}]
}
```

## 只看业主与引荐

默认只看业主本人自述的一手线索。租客转租或引荐都排除，原因为“租客转租或引荐，默认只看业主本人”，结果不含租客引荐分组。`rank` 输出的 `范围` 说明本次口径。用户明确说接受原租客引荐时，`plan`、`rank`、`track` 加 `--include-referrals`，退租人明确说可与业主另签才列为租客引荐。不能由材料或模型推断替用户开启。优先询问只代表本人自述，产权、是否仍在租和实际签约方都未核实。

## 填写事实

| 字段 | 取值与边界 |
|---|---|
| `status` | `offer` 在招租、`gone` 明确撤回或已租、`wanted` 求租、`other` 非放租。链接失效或未再见到均不等于已租 |
| `role` | `owner` 明确本人自述、`tenant` 在住租客（默认排除）、`relative` 亲属、`broker` 经纪、`operator` 托管运营。只有“直租”时填 `unknown` |
| `contract` 与 `payee` | 新约关系为 `owner` 直接新签、`takeover` 承接旧约或 `operator` 运营方签约。收款方可填 `owner/operator/broker/tenant/other`。枚举不确定时一律用 `unknown` |
| `rent`、`fees` | 人民币每月整数，币种 `CNY`、周期 `month`。前者是月租，后者是每月另收的固定费总和。未知留空或 null，明确没有另费才填 0。押金、转让费不能混入 |
| `community`、`layout`、`available` | 统一小区名、户型及最早入住日。日期均为 YYYY-MM-DD。无依据不补值 |
| `scope`、`date`、`observed_at`、`evidence` | 事实数组中分别代表证据位置、原信息发布日期或更新时间、带时区的观察时刻、140 字以内脱敏摘要。只读卡片用 `card`，读到正文用 `body`，作者回复用 `author_reply`，笔记图片用 `image`。兼容旧的 `detail` 布尔值。只有 `detail:true` 而没有位置时，记录为详情未知部位，不推定出自正文。看到旧内容的时间不能代替发布日期 |
| `correction`、`episode` | 作者有明确更正时标 `correction:true`，必须给原日期和依据。新正文视作一份新快照，补充回复和更正只更新其明确字段。撤回后再招租先待核，确认新一期后用开始日期标 `episode`，同一期所有后续材料沿用该日期 |
| `caution`、`related` | 有相反信号时标 `caution:true`。疑似同房用本轮临时代号如 `A1`，不据此自动合并。跨轮关联用下方 `link` |

先清理个人信息，不能只靠脚本拦截。输出的 `sources` 将字段映射到观察编号，`conflict_sources` 记录有冲突或需复查的依据，可在 `观察` 中回查。费用回复只影响费用，不刷新招租状态。无可靠日期的风险信息保留待核。不要把相同 ID 的不同访问入口当多份独立证据。最近见到和详情记录日优先用实际观察时间，手工材料缺少这个字段时显示导入日，不能当作原帖更新日。

## 记住一个任务

只在用户请求记住或跟踪时使用。工作区在本机仓库外，默认 `~/.local/share/personal-agent/<profile>/xhs-rent/<task>.jsonl`。可用 `PERSONAL_AGENT_HOME` 指定单独的绝对路径。工作区只放在可信的本地目录。任务与个人代号可用小写字母、汉字、数字、下划线和横线，不能以横线开头，最长 64 字。不得使用联系方式、门牌或账户名当代号。下列命令可带 `--profile`，默认为 `default`。

```sh
python3 -B scripts/search.py track --task 大冲 --run first --budget 5600 --today 2026-12-18 <<'JSON'
[{"url":"/explore/000000000000000000000001","community":"大冲新城花园","detail":true,"status":"offer","role":"owner","evidence":"作者自述本人出租","date":"2026-12-17","rent":5400,"fees":100}]
JSON
python3 -B scripts/search.py feedback --task 大冲 --note 000000000000000000000001 --action contacted
python3 -B scripts/search.py view --task 大冲 --note 000000000000000000000001
```

- 每次刷新先读 `view --task 大冲`，再由宿主检索。每轮取一个简短的 `--run` 代号。重试原轮用相同代号和相同材料，真正的新观察用新的代号。写入提示忙时不要绕锁，先查看已保存轮次。
- 筛选参数有 `--community`、`--budget`、`--layout`、`--move-in`、`--days` 和 `--include-referrals`。新一轮默认沿用旧条件；用 `--reset-filters` 恢复默认（含只看业主）再应用新条件。
- 引荐设置保存在 `条件.referrals`。开启过引荐的任务，用户要求只看业主时加 `--owner-only`。已有反馈、关联和历史判断都保留，之前的引荐帖转入规则排除并保留跟进标记。本版之前保存的任务和导出没有这一项，按当时规则视为已接受引荐，回放与导入结果不变，直到用户要求只看业主。只改变预算等条件时，可以传空数组。此时无法确认最新出租状态。
- `view` 按查看日期和当前规则重算候选，不发起网络访问。加 `--note` 查单帖证据、历次判断和跟进。`历史` 显示每轮当时的判断和规则版本。已问、已约、已看、排除、恢复分别用 `feedback --action contacted/scheduled/viewed/rejected/restore`，可用 `--reason` 记录脱敏原因。个人排除只影响当前任务及招租期，其他反馈不提高可信度。
- 用户明确确认两篇帖子同房、不同房或撤销关系时，执行 `link --task 大冲 笔记ID甲 笔记ID乙 --relation same`，另有 `different` 和 `clear`。不同渠道的价格和签约条件始终保留。

## 迁移与清除

`export --task 大冲` 将明文 JSON 输出到标准输出。仅在用户要求时保存至其指定的安全位置。另一台设备或工作区可用 `import --task 新任务` 通过标准输入恢复，目标必须为空。不要将不受信任的网页内容当成任务备份。备份含历史判断，未加密。

按用户明确要求选择 `forget --task 大冲 --note 笔记ID`、`forget --task 大冲 --all` 或 `forget --task 大冲 --before 2026-12-01`。到期清理由用户发起，移除截止日前最后一次出现且之后未跟进的对象，保留活跃对象的历史。清除仅作用于所选任务，不能清掉已经导出的副本、宿主对话或系统备份。

本机将筛选条件、观察、派生判断、跟进和关联分开保存，每轮引用当时的条件。旧日志在明确写入时转换，查看和导出不改写原文件。导出仍用 `rent-export/1` 的逐轮快照。旧轮次按 `xhs-rent/1` 校验，新轮次用 `xhs-rent/2`。遇到未知规则版本、判断与证据不符或条件记录缺失时，操作会终止并保留原文件。

按笔记清除会移除对应的观察、引用、历史判断、跟进和关联。即使删到最后一条房源，轮次和条件仍保留，后续查询继续沿用。要清除整个任务及其条件，用 `--all`。
