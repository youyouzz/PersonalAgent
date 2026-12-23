---
name: macro-analysis
description: 增量更新中国宏观数据，分析人口年龄结构、出生率与老龄化情景，以及货币、债务、财政税收、物价、收入和实体经济。用于宏观分析、离线复盘和美元、港元兑人民币回报测算。
---

# 中国宏观分析

用户要“跑一次中国宏观分析”时，在仓库根目录运行下方第一条命令，读 JSON 和其中 `report.path` 指向的中文报告。默认不读取个人账户或记账数据。结合既往研究时先用 [recall](../recall/SKILL.md) 查相关原文，私人材料只在本地使用。

```sh
python3 -B agent.py skill macro-analysis run
python3 -B agent.py skill macro-analysis run --module population
python3 -B agent.py skill macro-analysis status
python3 -B agent.py skill macro-analysis update --module forex
python3 -B agent.py skill macro-analysis analysis --offline
python3 -B agent.py skill macro-analysis run --module fiscal,tax,debt
python3 -B agent.py skill macro-analysis run --as-of 2026-12-23
python3 -B agent.py skill macro-analysis backtest
```

## 如何运行

- `run` 先读本地库，按期补缺，再复用没有变化的报告章节。`update` 只更新。`status` 只读，列出每组首尾期、缺期、最新期缺项和未确认有报价的工作日。`analysis` 和 `run --offline` 禁止联网。
- `--module` 按整份公报选择，支持 `forex, population, economy, prices, employment, property, income, money, debt, fiscal, tax, trade`。专项报告不覆盖综合报告。按 `--help` 中的名称传参，逗号两侧不留空格。
- 真实采集器在 [sources/macro](../../sources/macro/safe.py) 中，直接请求官方公开页面。首次运行回填默认窗口，网络请求较多。不要在宿主中再搜一遍同样的数据。来源故障保留成功期次和原数据，默认冷却一小时。修复后用 `run --retry` 立即补缺，遇登录、限流或验证请停用该来源并注明。`--force` 用于明确要求重查选中序列整个默认窗口时。
- 默认写入仓库根目录下的 `data/macro/`，可用 `--data-dir` 单独指定目录。SQLite 文件 `macro.sqlite3` 存公报观测、修订、预测与检查状态，不存网页。综合报告为 `latest.md`，新版本归档到 `reports/`。不要另行入库或提交本地数据。
- `--as-of YYYY-MM-DD` 按北京时间只使用当日结束前已发布且确实已入本地库的版本。首次采集前没有可复原的快照，不能用今天的值冒充历史。历史报告单独写出，不会追加预测。回测用首次取得的公布值，尚未到期与无法验证分开说明。
- 输出同时看 `coverage`、`missing`、`errors`、`revisions`。退出码 1 表示至少一个来源未成功，仍应读其余结果。退出码 2 表示参数、锁或本地运行错误。无增量时报告保留原生成时间，本次检查日期看 JSON 的 `as_of`。

## 人口年龄结构与老龄化

综合报告默认含人口分析。只问出生率、育龄女性或老龄化时用 `run --module population`，只看本地数据用 `analysis --module population`。打开返回的报告，先看最新年报和五岁分组，再比较低、基准、高三种生育情景及 65 岁、80 岁以上人口的年均净变化。说明老年抚养比的年龄口径，分清人口比例、实际缴费负担和护理需求。

年报更新会重算情景。年龄权重和递推系数取自[固定版本的公开资料](references/methodology.md#人口年龄结构与情景)，没有自动抓取新年鉴。区分年报实绩、分龄估算、到 2050 年的条件推算和下一年机械基线。报告提示缺年、口径异常或版本不适用时，说明缺口，不沿用过期情景。

需要交叉核对时，按[搜索选源](../search/SKILL.md)补查教育部在园幼儿数与毛入园率、民政部结婚登记等。注意入园年龄差、婚育间隔和再婚，旁证只支持方向判断。说明联合国参照与本模型共用数据，避免据此认定出生数准确或虚报。

## 人民币口径的外币回报

```sh
python3 -B agent.py skill macro-analysis fx --currency USD --entry 6.80 --exit 6.55 --foreign-return 3 --cny-return 1.5 --cost 0.4
python3 -B agent.py skill macro-analysis fx --currency HKD --entry 0.87 --entry 0.85 --capital 10000 --foreign-return 4
```

`fx` 只读，不保存私人持仓。汇率为每单位外币的人民币元，未给的买入或卖出价取本地最新中间价。多次 `--entry` 假设等额人民币分批购汇、外币收益率相同。收益与成本输入百分数，3 代表 3%，使用整个持有期的收益，不能直接混用不同期限年化率。已用实际成交价时不要重复计入点差。`pnl_cny` 是人民币盈亏，`vs_domestic_cny` 是相对人民币方案的差额，`break_even` 和 `required_foreign` 分别是追平该方案所需的期末汇率和外币收益率。两种货币分别核算，不能把美元和港元当两次独立分散风险。

## 如何解读

1. 先报新增、修订、缺口及 USD、HKD 的人民币影响，再选最能改变判断的两三项证据。指出家庭收入、房地产、地方财力、融资成本之间的联系和可能反例。报告表中的变动按原发布值重算，官方可比增速单列。不同基期、单位和范围不能直接作差。
2. 数据来源及计算见[口径说明](references/methodology.md)。官方发布、机械基线、用户假设与独立推断分开。不同机构转载同一数字不增加独立证据。没有旁证不能给统计数据随意打折。
3. 深度核查交给宿主。只有用户要求深度分析或发现异常时，按 [investigate](../investigate/SKILL.md) 追原始公告和反例。需要并行时让不同研究者各自看汇率与购买力、财政信用、人口与实体经济，再独立复核最有争议的结论。共用已取得的数据和版本，不重复执行更新。命令行本身不调用模型。
