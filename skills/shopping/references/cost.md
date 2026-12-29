# 普通人生活成本研究所

“我准备买这个东西，帮我算算未来三年的总成本，有没有更便宜的方案？”把链接、截图、型号或两份报价给 PA 即可。也可以直接问“手里的牙刷还能用，要换新吗”“搬远两站只便宜 300 元，值不值”。

## 助手怎么接

1. 弄清“这个”指哪件、哪些要求不能牺牲、原本打算怎么做。没有目标物时先要型号或链接。默认 36 个月，明确的比较期优先。新机用五年和旧机用两年是换机周期，两边都算满同一段时间。已有可用物品时可把继续使用作为参照，只计未来支出。
2. 按 [shopping](../SKILL.md) 的范围读原笔记，指定材料就只用该材料。先用[同款和整单流程](savings.md)对齐货号、版本、套装、件数、交付、退换、凑单及会员资格。电话卡、租房、电价先定地区和实际用量。只有需要查新价且在授权范围内才按 [search](../../search/SKILL.md) 查原文。不要把私人笔记传到外站。
3. 用下方同类案例作计算模板。先替换假设，删掉不适用的候选和情景。无实价就填 `null`，别自动沿用演示值，尤其是零运费、零维修和零残值。只补问一两个最影响选择的条件。无完整报价也先给能算出的上限。
4. 先给能做的决定，再列“相对谁，整期实付多少，扣了多少回收，净省多少，每月或每次多少”。选一项最容易反转的输入重算。列原始链接、时间、区域、规格、限制和缺口。不把条件试算、厂商标价、商业报道或旧实测写成今天能买到或本人实测。读不到合格现价时不报实际已省。

## 本机直接算

下列命令从仓库根目录运行。只用 Python 标准库，默认中文输出，离线，不读账户和知识库，不写跟踪文件。宿主助手负责理解自由表达和整理参数。命令行只匹配品类、部分型号与单一期限，多个周期请指定 `--months`。问句里的金额和其他条件用 `--set` 传，避免自动猜单位。

```sh
python3 -B agent.py skill shopping cost
python3 -B agent.py skill shopping cost '电动牙刷未来三年要花多少' --set i2.price=349 --set kit.price=null
python3 -B agent.py skill shopping cost 宽带 --set split.mobile=39 --set split.install=100
python3 -B agent.py skill shopping cost 维修 --set repair.parts=null
python3 -B agent.py skill shopping cost 手机 --months 60 --set used.price=3000 --set used.repeat=3000 --set used.service=0
python3 -B agent.py skill shopping cost 租房 --months 12 --set common.days=16 --set common.hour_value=null
```

例如只知道两套房的通勤和搬家费时，连租金也可先留空。下面用管道演示改输入再跑，无须临时文件。

```sh
python3 -B agent.py skill shopping cost rent --show | python3 -B agent.py skill shopping cost - --set near.rent=null --set far.rent=null --json
```

- `--show` 输出可编辑的完整输入。用 `cost -` 读标准输入。用 `--baseline 代号` 改参照。重复 `--set 代号.字段=值` 只改这次，`common` 为共同默认值，方案本身写了的同名字段优先。所有用量、金额及反转条件都可在 JSON 中核对。
- `--json` 返回 `input`（含证据）、`results` 和逐项重算的 `variants`。每行有 `items`、`outlay` 支出、`credit` 净回收、`total` 净支出、`monthly`、`detail` 和 `saved`。正数省、负数多花，比较用整期金额，月均只供阅读。回收绝不与以旧换新抵扣重复。自用不卖时明确用不变现口径，另做含残值情景。
- `eligible` 是该假设下能否满足用途，和现实可购性分开。须明确为 `true` 才进入情景比较，`false` 排除，`null` 只算数学成本。缺项看 `pending`。参照未核时不报净省；只有一笔必需开销未知且其余能算时，仍可用 `threshold.field` 找到该项，`max_to_save` 是严格少付的最高分位价，空值表示降到零也不够。租金用最低降幅。只有在实际用途、资格、价格和期限全部确认后，才可用 `cheaper_in_scenario` 建议换购。
- 有本次实付原始报价时，给 `cost clothes` 加 `--quote club=本轮报价名`，标准输入读带 `savings` 的 [shopping-batch/1](savings.md)。限单件衣服、单套主机或单台手机，沿用原校验，只接收 `same` 和 `alternatives` 的 `buy.id`。助手须先核实完整型号、尺寸、随附件及用途，脚本要求本单的 `match.model` 精确匹配该方案 `quote_models` 中的型号（忽略大小写），不能替代人工核对。若是主机加随附滤芯，需同步更新 `included`。用首单 `spend` 覆盖 `price`，`shipping` 置零，复购独立核。会员方案用[会员核算](savings.md#离线算会员)先核有效期和能用次数。首单已含新增会费时不要再加会费或再扣一遍会员净省。
- 需按不同商品自建比较时，使用同类 `--show` 的结构，重写标题、标签、条件、参数和证据再送到 `cost -`。明确只看指定材料时也这样做，别把样本当报价。CLI 只跑输入里的情景，每个 `variants` 都从主情景独立覆盖指定字段，不能把它们的节省相加。

## 八个可复核的例子

下面是 2026-12-29 核对的人民币条件算例，均非购买建议。链接进入对应记录，可查原始网页、规格、适用范围和报价可信度。未核订单库存、会员资格、实际运费或本人住址可办性。

| 案例 | 算法与选择 | 反转条件 |
|---|---|---|
| [电动牙刷](../costs/brush.json) | 徕芬一代和 i2 起价 299、429。三个月一换需 12 支，随附 3、2 支都要再买两包八支装，每包 79.90。基础扫振够用且都适配时预算差 130 | 同机四头比两头少买一包，加价低于 79.90 才省。两个月换一次就都需两包 |
| [净化器](../costs/air.json) | 已有小米 2 无库存，按历史样品原厂 149、兼容 89，半年一枚，若等效差 360。4.8 W 全天三年 126.144 度 | 兼容只用三个月反多 174，单价须低于 74.50。2019 年烟雾测试未证明现售寿命或除醛效果 |
| [衣服](../costs/clothes.json) | 每月穿 3 次。若接受非起绒毛圈且都穿满 108 次，Nike Club 499 比 Tech 779 少 280。H&M 329 仅旧索引 | Club 只穿 90 次需再买一件，反多 219。先对成分、手感、肩胸袖长、拉链和洗后状态 |
| [眼镜](../costs/glasses.json) | 同验配要求，JINS 1.60 整套 399 起。旧架若获准且换两片含加工 300，留给拆买新增成本的空间小于 99 | 若仅拆买多付 46 验光，镜架与其他费用最多 52.99。外架接单、损坏责任和返工要另核 |
| [手机](../costs/phone.json) | 新机五年对二手每两年换，统一看五年，要买 1 台对 3 台。按样本与假设净花 5,399 对 9,127 | 若每台二手含运 3,000 且已换合格电池，维持假设残值则净花 4,600。单台实物和保障要另核 |
| [宽带和电话卡](../costs/telecom.json) | 深圳天威 600M 每年 1,100 对千兆融合每月 139。三年各项附加费相同、600M 足够且月用量都覆盖，已有卡全包每月最多 47.33 才选单宽 | 旧卡 29 时分开省 660，59 时融合省 420。卡费为假设，核到期续价、楼栋、设备和违约 |
| [家电](../costs/appliance.json) | 海尔 180 L 新机参考 899，过保换压缩机检修 280 另加件费。若旧机日多用 0.2 度，电价 0.6628，能用满三年，维修全包最多 753.84 | 全包 680 只省 73.85，再花 100 即反转。先查主要件保修和上次同件维修 |
| [租房](../costs/rent.json) | 深圳多两站，假设单程多 1 元、8 分钟，每月 22 天，搬家 1,800。三年月租降 94 持平，按整元至少降 95 | 每小时若值 40 元，计时至少降 328.67。租金少 300 时现金省 7,416，时间多 211.2 小时 |

## 参数和维护

`skills/shopping/costs/` 里的每份 JSON 是一个独立记录，文件名为查询代号。新增同类商品可复用模型，在目录新增记录，改 `keywords`、`region`、`need`、`check`、`assumptions`、`observed` 和 `evidence`，按需给各来源标不同采集日。价格更新时重新确认规格、状态和适用条件，保留有影响的旧价冲突及日期，别只改数字。来源的 `published: null` 表示未见发布日期。只放公开或合成材料。用户专属报价不写进案例库。明确要求存个人结论才走 [collect](../../collect/SKILL.md)。

金额用非负整数元或最多两位小数字符串，度数、功率和电价可用最多八位小数字符串。期限 1–600 个整月。零表示明确无费用或明示的假设。下面列出容易算错的字段，其余看样本。

| 模型 | 关键输入与边界 |
|---|---|
| `supplies` | `included` 是随附或已有可用量，`initial_life`、`interval` 分别是每件初始耗材和后续每件的月数。仅补剩余月份，用量和整包两次向上取整，期末恰好用完不多买。按 `packs_per_order` 算补货运费 `postage`，不把多余耗材当现金。净化器用 `watts × hours × 365 × 月数 ÷ 12000` 度，乘本地边际 `tariff`。主机应能撑到期末 |
| `clothes` | `wears_month` 统一，按每件 `durability` 次整件复购。首单另加 `shipping`、一次 `exchange`，`repeat` 为后续每件含运价，`care` 为每穿一次新增洗护费用 |
| `glasses` | `life` 个月一副，每次分别填 `price` 套装、`frame`、`lenses` 两片、`exam`、`fitting`、`shipping`。已包含的单项填 0，`redo` 只计一次额外返工 |
| `phone` | 每台用 `life` 个月，第 `service_month` 月计一次 `service`。整周期回收 `resale`，末台只用 N 月就按 `resale_N`，缺失待核。首台价与后续 `repeat` 不联动。另给每台含运同价门槛 `max_each_delivered` |
| `telecom` | `mobile` 含融合或卡月费，`term` 个月后按 `renew`。单宽首期 `broadband`、续期 `broadband_renew`，每期 `period` 月，整期预付。原约损失 `switch` 与新约 `commitment` 内退出费 `exit` 分开。共同需求含上下行门槛与计费后的整数 GB、分钟。只支持固定月用量与线性超量价，复杂转结、限速、不同月权益需逐月核 |
| `appliance` | 首次 `price`、`parts`、`shipping`，另列 `extra` 和回收。按 `life` 分段算每日 `kwh_day`，撑不满则买一次含送装的 `replacement`，之后用 `replacement_kwh_day`。再次失效须另核。已拿到全包价就不重复计件费 |
| `rent` | 每月 `rent`、`fees`、`days × 2` 次单程 `fare`。一次性搬家 `move`、违约 `penalty`、双租等 `other`。单程 `minutes` 与每小时 `hour_value` 另列，不混入现金。两边房租都未知也能反推月租差 |

新增不同计费方式时，在 [lifecycle.py](../scripts/lifecycle.py) 补算法、参数和相同需求约束，在 [costs.py](../scripts/costs.py) 补展示，增加[离线边界测试](../../../tests/test_shopping_costs.py)。更新案例后重算对应表格与断言，根目录执行 `python3 -B -m unittest discover -s tests`。需要保留本轮结果时，`--json` 包含原始输入和全部变体，无需维护第二份计算表。
