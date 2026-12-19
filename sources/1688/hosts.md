# 1688 批发来源

实搜或读 1688 商品前读本页。`adapter.py` 只生成只读调用、整理读到的内容，不联网，也不启动任何工具。宿主按用户授权执行调用，再把成功输出或浏览器材料交回。错误码、受阻、观察时间和回执由统一入口处理。目录名不是 Python 标识符，代码里用 `importlib.import_module("sources.1688.adapter")` 加载。

**1688 的价格是每个计价单位的批发单价，随采购量分档。** 它不是一件的到手价，也不是整单价。整单金额、起批量是否满足、运费和税费由购物技能在核实采购量后计算。

## 1. 动作与路径

下表对照本机 OpenCLI 2.1.0 发布包的 `clis/1688/search.js`、`item.js`、`shared.js`。两个命令都要用已登录 1688 的浏览器。

| 动作 | 参数 | OpenCLI | 浏览器 | 条目 `scope` |
|---|---|---|---|---|
| `search` | `query`，`limit` 1–20，默认 10 | `1688 search` | 搜索页 | `card` |
| `detail` | `target` | `1688 item` | 商品页 | `detail` |

- `target` 填商品 ID，或 `detail.1688.com/offer/<ID>.html`、`detail.m.1688.com/page/index.html?offerId=<ID>` 链接，`spm`、`tracelog` 等参数会被丢弃。规范链接为 `https://detail.1688.com/offer/<ID>.html`。
- 短链、店铺首页（`*.1688.com`）、搜索页、阿里巴巴国际站、仿冒域名、带账号或端口的链接直接报错。短链先由宿主在浏览器打开，再用落地的商品页链接。
- `detail` 不用 `limit`，传了也不起作用。`city` 不适用。

```bash
python3 -B agent.py source 1688 route --action search --query '示例 收纳盒' --have opencli --have host.browser
python3 -B agent.py source 1688 normalize --action detail --target 900000000001 --via opencli < payload.json
```

## 2. 读到什么，缺什么

条目都有 `item_id`、规范 `url` 和 `scope`。金额为以元计的十进制字符串，未读到为 `null`，不会填 0。

| 动作 | 字段 | 缺项名 |
|---|---|---|
| `search` | `title` `price` `price_note` `moq` `unit` `shop` `location` `sales` | `results` |
| `detail` | `title` `price` `price_note` `moq` `unit` `tiers` `shop` `location`，浏览器材料还可有 `variant` `sku_id` `stock` `shipping` `specs` | `title` `price` `moq` `unit` `variant` `shipping` `spec_table` |

- **`price` 是计价单位的单价。** 页面给区间时取下限，原文放进 `price_note`，例如 `¥12.50-15.80`。下限通常要买到最高一档才有。不足 1 分的单价不换算，`price` 为 `null`，原文留在 `price_note`。
- **`tiers` 是价格阶梯**，写成 `{"起订量": "单价"}`，例如 `{"2": "15.80", "100": "13.50"}`，表示买到该数量起按该单价。任何一档读不清、重复或单价随数量上涨时整张表不返回。
- **`moq` 是起批量，`unit` 是计价单位**（件、套、箱等），二者同一口径。起批文字可能取自页面其他位置，与阶梯价首档不一致时 `moq` 为 `null`，阶梯和起批文字的单位不一致时 `unit` 为 `null`。一箱或一包含几件要在页面另核，写进规格或比价的 `match.units`。
- **OpenCLI 的详情只读商品级价格。** 不知道选中的规格、运费和“商品属性”表，所以 `variant`、`shipping`、`spec_table` 总是缺项。页面级的库存和销量数字对不上具体规格，`parse` 不返回。
- 搜索卡片的价格可能来自不同档位或促销，只用于发现候选。工厂、验厂、源头等标签和供应商名称都不能证明两个商品同厂同款。
- 空数组只表示没读到，缺项列全部部分，绝不当作零结果。

## 3. 上游行为提示

以下对照 OpenCLI 2.1.0，供统一入口归类错误：

- 未登录、登录页、滑块验证或“访问验证”页都报 `AUTH_REQUIRED`，归为 `NEED_LOGIN`。停止 1688 本轮自动操作，由用户本人在官方页面处理。
- 搜索没有提取到卡片时报 `EMPTY_RESULT`；详情页没有商品上下文时报 `COMMAND_EXEC`。都不是零结果。
- 上游找不到价格元素时会把整张卡片或整页文字当作价格文本。`parse` 只接受短价格文本，不从长文中抠数字。
- **原始输出含供应商会员 ID、店铺链接、图片地址、服务和工厂标签、定制说明。** 它们只在本轮使用，不写入文件、记忆或回复，`parse` 已丢弃。标题和店名中的电话、链接、旺旺号会被遮盖。

## 4. 浏览器材料

宿主选定一个规格并等价格刷新后交一个对象：

```json
{
  "read": ["title", "price", "moq", "unit", "variant", "shipping", "spec_table"],
  "items": [{
    "item_id": "900000000001",
    "title": "示例 收纳盒 加厚款",
    "variant": "白色 大号",
    "price": "13.50",
    "price_note": "含税，开票不加价",
    "moq": 2,
    "unit": "个",
    "tiers": {"2": "15.80", "100": "13.50", "1000": "12.50"},
    "stock": 5000,
    "shipping": "送至上海 100 个运费 20 元",
    "specs": {"材质": "PP", "每箱": "50 个"}
  }]
}
```

- `read` 只写确实读完的部分。未列出的部分和字段为 `null` 的部分都会进缺项。
- `moq` 为正整数，`unit` 只写单位词。`tiers` 的键为起订量，值为单价字符串，单价不能随数量上涨。
- 搜索卡片逐条写进 `items`，每条须有 `title`。页面明确显示无匹配时只交 `{"empty": true}`。不要用空的 `items` 表示零结果。
- 字段名只能用上表中的名称，不能有联系人、电话、旺旺或钉钉号、店铺链接和图片。材料不合规会直接报错，不会被自动改写。

## 5. 不做的事

只开放搜索和详情。不加进货单、不下单、不询价、不联系供应商、不领券、不收藏、不看账户和订单、不代为登录、不下载图片。OpenCLI 的 `1688 store`、`assets`、`download`、`login`、`whoami` 不在路径里。
