# 一轮比价与后续复查

下列命令从仓库的 `skills/shopping/` 目录执行。若在仓库根目录执行，将 `scripts/shop.py` 换成 `agent.py skill shopping`，将 `../../agent.py` 换成 `agent.py`。

## 1. 找候选和证据

只有任务涉及淘宝购物车时，单独按[购物车指南](../../../sources/taobao/hosts.md#5-按需只读购物车)读取。`prepare` 将这些条目放入 `reading`，保留 `scope=cart`。它们没有可靠的商品编号，不进入报价或价格跟踪。

```sh
python3 -B ../../agent.py source taobao doctor
python3 -B ../../agent.py source taobao describe --action sku
python3 -B ../../agent.py source pinduoduo describe --action detail
python3 -B scripts/shop.py plan --local --query '示例 A 四件套' --have opencli --have host.browser
python3 -B ../../agent.py source taobao route --local --action sku --target 900000000001 --have host.browser
```

`doctor` 只检查本地命令和配置。`plan` 默认只在淘宝／天猫和拼多多找商品，每源默认 5 项，最多 10 项。用户想看二手时加 `--include-xianyu`。也可以用 `--city 深圳` 加查同城闲鱼，城市只传给闲鱼。查货源或批量采购时加 `--include-1688`，它不会随闲鱼选项启用。海外使用反馈另加 `--overseas`。Reddit 和 X 的结果放入 `reading`，不加入平台商品和订单评价。`route` 仅列声明可用的路径，未声明时无可用路径。依次选一个取得所需材料，遇到限制停止。不要把工具自报的“已安装”当作能访问账号或获得调用许可。

- 已获准使用 CLI 并希望实查时，将 `route` 换成 `run`、`--have` 换成 `--via`。这会执行本地适配器生成的只读调用。知乎 CLI 会识别官方安装目录，必要时用 `PERSONAL_AGENT_ZHIHU_CLI` 指定绝对路径。没有额度授权就不调用，获准后加 `--allow-metered`。浏览器和 MCP 由宿主执行，可把候选步骤的 JSON 交给相同参数的 `check-call` 校验。
- 已有工具输出时改用 `normalize --action … --via …`，通过标准输入传入原始 JSON。需要时加 `--exit-code` 和原始 `--observed-at`，默认使用整理时间。浏览器或用户材料的字段见各平台指南。只有页面明确无匹配或明确无评价时可传 `{"empty":true}`。遇阻可传 `{"error":{"code":"NEED_LOGIN"}}`，未执行可传 `{"error":{"code":"SOURCE_STOPPED"}}`。检查回执的 `status`、`missing` 和 `error`，有 JSON 输出不代表查询成功。
- 小红书沿用[原有入口](../../../sources/xiaohongshu/hosts.md)。不同来源都生成 `source-result/1`。将回执组成数组传给 `prepare`。得到的 `coverage` 保留各动作的成功、缺项和受阻状态。`samples` 是商品评价样本，`reading` 是站外材料。后两者需人工核对出处和规格，不能按关键词直接归给某款产品。

## 2. 补齐事实并比较

下面是虚构的单报价回放。多个平台分别填入 `offers`。脚本以分计算，输出人民币元。

```sh
python3 -B scripts/shop.py compare <<'JSON'
{"schema":"shopping-batch/1","offers":[{
  "source":"taobao","site":"tmall","item_id":"900000000001","sku_id":"910000000002",
  "scope":"sku","title":"示例四件套","condition":"new","available":true,
  "observed_at":"2025-01-01T09:02:00+08:00",
  "match":{"model":"示例 A","size":"200×230cm","units":4,"version":"标准"},
  "price":"299.00","price_verified":true,"shipping":8,
  "discount":30,"conditions":["coupon"],"conditions_met":true,
  "specs":{"工艺":"平纹"},"material":{"via":"label","value":"面料标注棉 100%"},
  "reviews":[{"kind":"negative","matched":true,"excerpt":"首次水洗后一角缩水"}]
}]}
JSON
```

多平台的完整样例见 [shopping.json](../../../tests/fixtures/shopping.json)，在仓库根目录用 `python3 -B agent.py skill shopping compare < tests/fixtures/shopping.json` 回放。39 元的枕套单列，天猫四件套按 299 + 8 − 30 得到 277 元，与拼多多同款单买价 280.50 元同组。拼多多 257.90 元的券后拼单资格尚未确认，闲鱼缺交付成本，两条都留在待核区。

- `source` 取 `taobao`、`pinduoduo`、`xianyu`、`1688`。天猫额外填 `site: "tmall"`。拼多多核实 `variant` 或 `sku_id` 和 `mode`（`single` 单买、`group` 拼单）。卡片的 `group_price` 仅供参考，拼单条件未确认时不参与排名。数字 ID 用字符串。闲鱼按单件区分。`scope` 取 `card`、`detail` 或 `sku`。只读到卡片或缺淘宝 SKU 时留在 `pending`。`observed_at` 用带时区的观察时间，不能把过往材料当作刚刚查价。
- `match` 由宿主核实，未知时整项填 `null`。只有核实同一品牌型号、尺寸、套装数量、版本和重要配置后才统一写法。没有尺寸区别可明确写“不适用”。`condition` 取 `new`、`used`、`refurbished` 或 `unknown`。`available` 为布尔值或未知。已售罄不得参与比较。
- 商品价 `price` 和交付成本 `shipping` 不能猜。金额用非负整数元或两位以内小数字符串，未知填 `null`。已确认包邮才填 0。价格之外另付的税费或开票加价合计填 `tax`，零售报价省略该字段时视为含税，明确有额外税费但金额未知时填 `null`，留在待核区。`price_verified` 表示这一规格的价格和计价方式已核实。`discount` 只填尚未包含在价格中的可叠加优惠合计，缺省为 0。切勿从券后价再次扣券。
- 价格本身或额外优惠受限时，`conditions` 列出 `coupon`、`member`、`region`、`subsidy`、`trade_in`、`group_buy`、`new_user` 或 `other`。全部可用时才填 `conditions_met: true`。缺项会阻止计算。必要时把普通价和条件价分两次核算。置换旧物和开通会员的额外代价仍需讲清。
- `specs` 保留关键参数。`material.via` 为 `parameter`、`label` 或 `image`，商品标题不能充当成分证据。`reviews[]` 中 `kind` 为 `negative`、`followup` 或 `other`，`matched` 表示购买规格确实吻合。只保留简短脱敏事实。跨平台文章不计入买家评价样本。`gaps` 指出尚待补证的内容。
- 从 `samples` 摘评价时可保留它的 `key`。`matched: true` 的评价若 `key` 指向其他商品或同商品的其他 SKU，或报价本身还没核实具体规格（只有卡片，淘宝缺 `sku_id`，拼多多和 1688 缺 `variant` 或 `sku_id`），会带上 `conflict` 说明且不计入同规格样本。脚本只比对标识，不按措辞判断好坏，`kind` 仍由宿主读完整句后标注。标为有货但库存为 0、无货或不可售时列入待核并写明矛盾。
- **1688 批发**另填订单条件，例如 `"unit":"个","moq":2,"quantity":100,"tiers":{"2":"15.80","100":"13.50"},"price":"13.50","tax":0`。`price` 是所选规格在这个采购量下每个计价单位的单价，`quantity` 是按计价单位计的整数，`match.units` 写每个计价单位含几件。`tiers` 照抄页面阶梯，`tax` 确认无需另付才填 0。缺规格、单位、起批量、采购量或税费，采购量低于起批量，单价与所在阶梯不符，或起批量与阶梯首档不一致时都进 `pending`。需要的数量达不到起批量时，另起一行按起批量核算最低采购支出。
- 1688 的 `total` 为单价 × 采购量 + 运费 + 税费 − 优惠，`unit_total` 是均摊到每个计价单位并四舍五入的参考值。它只与同一 `match`、采购量和计价单位的 1688 报价同组排序，不与零售单件比较。混批时把同价规格合成一行并在 `variant` 写明组合，单价不同的规格分行核算，各自都要满足起批量。单价不足 1 分时无法换算，改用页面的整包计价单位或暂不比较。供应商名称、图片、贴牌和工厂标签都不能证明同厂同款。

## 3. 按需求核算实际支出

需要比较整单、凑单、开卡或换码成本时，继续走[省钱流程](savings.md)。在核实过的报价上补充本次需求，独立运行 `python3 -B scripts/savings.py`。它复用比价校验，支持同一 SKU 分开核算不同优惠条件。会员回本也从该脚本输入。这个脚本没有 `agent.py skill shopping` 子命令，不会写进跟价记录。

## 4. 仅在用户要求时保存

只传第 2 节按原计价单位核实过的报价，用标准输入交给 `python3 -B scripts/shop.py track --task bedding --run day1`。不要直接传省钱核算的输入或报告，跟价不含额外会费、凑单或换码支出，也不会按 `buy.packs` 换算数量。下次先用 `python3 -B scripts/shop.py view --task bedding`。在复查当天用新的轮次再传入已核实报价。允许用 `--profile` 区分本机个人空间。

任务默认放在 `~/.local/share/personal-agent/<profile>/shopping/`，可用 `PERSONAL_AGENT_HOME` 指向绝对路径。跟价只保存商品标识、规格摘要指纹、成色、优惠条件类别、观察时间、到手价和轮次代号。按商品、规格、成色和优惠条件分别比较历史，不混合会员价与普通价。1688 还按采购量和计价单位分开记，`key` 末尾的 `x100个` 表示按 100 个核算。没有可用报价时不写入。只在用户明确要求清除整项记录时执行 `python3 -B scripts/shop.py forget --task bedding --all`。

需要记录用户明确说出的取舍时，从 `view` 里找到该报价的 `prices[].series`。例如用户说接缝扎手，明确说把这款排除，执行以下命令。不要把脚本示例当成真实决定。

```sh
python3 -B scripts/shop.py feedback --task bedding --series "$series" --action reject --reason '接缝扎手'
```

`shortlist` 入围，`reject` 排除，`restore` 撤销当前决定。可省去理由，填写时用至多 40 字的单行中文，先去掉私人信息。决定只针对这个任务里的这条价格序列，后续价格变化不会撤销决定。每次复查先看最新决定。已排除的款可以单列价格变化，不重新推荐。旧记录仍可回顾，清除任务会一并删除相应决定。
