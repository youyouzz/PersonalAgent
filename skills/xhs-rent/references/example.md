# 找业主直签，先确认谁能签新合同

> 帮我找深圳大冲新城花园的两房，租金加固定月费不超过 5600 元。只要一手房东，和业主本人签新合同，不接旧约。给我原帖、判断依据和最值得问的一句话。

技能默认只看业主本人自述的线索，转租和原租客引荐都不进候选。自述仍不等于产权已核实。如果你也接受原租客引荐，要明确说“原租客能引荐、业主同意直接跟我新签也可以”，技能才会开启引荐并补查转租帖。

单次查询不保存任务。想继续跟进时，可以补一句“记为任务『大冲』，B 已经问过。下次只说新增、改价和已租出的线索。”换助手后，也可以说“离线回顾『大冲』，上次为什么排除了 A？”开启过引荐的任务，之后说“『大冲』只看业主本人”即可改回，已问和排除的记录都会保留。

## 怎样看一条线索

| 帖子里看到了什么 | 下一步 |
|---|---|
| “业主本人出租”“免佣直租” | 分别问发帖人是谁、新合同谁签、租金谁收。自述只能作为待核线索，产权未核实 |
| 原租客说“可以转租” | 默认排除。你明确接受引荐时，问入住时能否请业主本人另签。必须先接旧约就排除，能引荐仍需业主确认 |
| 报价在预算内 | 用[问价小抄](price-questions.md)核对固定月费、首期付款和优惠到期后的价格。未知费用保留待核 |
| 只有卡片，或页面要求登录 | 列出未读的正文、图片或回复。只有搜索明确显示无匹配时才报零条 |

托管、收费和签约是三个独立问题。即使业主本人签字，也可能有机构参与服务。若在意渠道，再问谁带看、谁管理、谁收费。

## 用虚构材料试跑两轮

在仓库根目录执行。示例复用[直签场景](../../../tests/scenarios/xhs-rent/README.md)的每轮新增事实，不访问平台。记录写入独立临时目录，退出时清理。该场景的用户明确接受原租客引荐，所以第一轮加 `--include-referrals`，第二轮沿用。

```sh
(
  set -e
  demo_dir=$(mktemp -d) || exit 1
  trap 'rm -rf -- "$demo_dir"' EXIT
  export PERSONAL_AGENT_HOME="$demo_dir"
  cases=tests/scenarios/xhs-rent
  python3 -B agent.py skill xhs-rent track --task demo --run first --include-referrals \
    --budget 5600 --layout 两房 --move-in 2027-01-15 --today 2026-12-15 < "$cases/r1-facts.json"
  python3 -B agent.py skill xhs-rent track --task demo --run second \
    --today 2026-12-16 < "$cases/r2-facts.json"
  python3 -B agent.py skill xhs-rent view --task demo --today 2026-12-16
)
```

第二轮，01 的月租从 6000 元降到 5400 元，加上固定月费 100 元，首次进入预算。02 的原租客称业主同意另签，可以请他引荐。不加 `--include-referrals` 时，02 按默认只看业主排除。06 的作者已回复租出，旧卡片再次出现也不恢复推荐。

[技能入口](../SKILL.md) · [跟踪、反馈与清除](workflow.md) · [小红书读取方式](../../../sources/xiaohongshu/hosts.md)

## 深圳调研留下的两个提醒

- **看房时补问维修和退押。** 早期抽读的 [12 条 Wellcee 深圳整租帖](https://github.com/youyouzz/PersonalAgent/blob/39012fa171958a1ffda25f49bb5cbaddf2b24122/docs/renting/深圳租房信息平权调研.md#L34-L38)都列了租金和押金，只有两条写明朝向。没有一条写清家电正常损坏的维修责任，也没有一条说明退押期限和扣款条件。这是非随机小样本，不能代表整个市场。
- **把找到的帖子和市场供给分开。** [渠道调研](https://github.com/youyouzz/PersonalAgent/blob/39012fa171958a1ffda25f49bb5cbaddf2b24122/docs/renting/深圳租房渠道与业主选择调研.md)没有拿到逐套委托和成交数据，无法估计贝壳独家掌握了多少优质房源。对个人找房更有用的记录是问了几次、几位业主确认可另签、哪些判断后来被推翻。

[业主自租与委托的空置成本试算](https://github.com/youyouzz/PersonalAgent/blob/be4c9b9406657c2bce24f5bf5148de63d6cda90c/docs/renting/rent-choice.html) · [完整历史调研](https://github.com/youyouzz/PersonalAgent/tree/39012fa171958a1ffda25f49bb5cbaddf2b24122/docs/renting)
