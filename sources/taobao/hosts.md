# 淘宝／天猫来源

实搜或读淘宝、天猫商品前读本页。两者共用这个来源和同一套商品 ID。`adapter.py` 只生成只读调用、整理读到的内容，不联网，也不启动任何工具。宿主按用户授权执行调用，再把成功输出或浏览器材料交回。错误码、受阻、观察时间和回执由统一入口处理。

## 1. 动作与路径

先在仓库根目录运行 `python3 -B agent.py source taobao describe --action sku`。其中 `paths.opencli.local` 为 `false` 表示本机缺少命令，`null` 表示无法确认。用 `doctor` 也能查看 `opencli_sku`。下表对应源码快照 `f0a9f7d`，已核对的 2.1.0 发布包没有 `taobao sku`。缺少该命令时，规格只用已获准的浏览器或用户材料核实。

| 动作 | 参数 | OpenCLI | 浏览器 | 条目 `scope` |
|---|---|---|---|---|
| `search` | `query`，`limit` 1–40，默认 10 | `taobao search` | 搜索页 | `card` |
| `detail` | `target` | `taobao detail` | 商品页 | `detail` |
| `sku` | `target` | `taobao sku` | 商品页逐个点选规格 | `sku` |
| `reviews` | `target`，`limit` 1–20，默认 10 | `taobao reviews` | 商品页“宝贝评价” | `review` |
| `cart` | 仅 `limit` 1–50，默认 10 | `taobao cart` | 不自动切换 | `cart` |

- `target` 填商品 ID，或 `item.taobao.com/item.htm?id=…`、`detail.tmall.com/item.htm?id=…`、`detail.m.tmall.com/item.htm?id=…`、`h5.m.taobao.com/awp/core/detail.htm?id=…` 链接。链接须恰好带一个数字 `id`，`spm`、`skuId` 等参数会被丢弃。
- **天猫识别**：天猫链接或详情页最终落在 detail.tmall.com 时，条目 `url` 为 `https://detail.tmall.com/item.htm?id=…`，浏览器也打开这个地址。其余为 `https://item.taobao.com/item.htm?id=…`。搜索卡片的链接不能区分天猫。
- m.tb.cn 短链、s.click 推广链接须先在浏览器打开，再用跳转后的商品页链接。天猫国际、闲鱼、其他域名、带账号或端口的链接直接报错。
- `detail`、`sku` 不用 `limit`，传了也不起作用。`city` 不适用。

```bash
python3 -B agent.py source taobao route --action sku --target 'https://detail.tmall.com/item.htm?id=600000000001' --have opencli --have host.browser --local
python3 -B agent.py source taobao normalize --action sku --target 600000000001 --via opencli < payload.json
```

## 2. 读到什么，缺什么

购物车以外的条目都有 `item_id`、规范 `url` 和 `scope`。价格为以元计的十进制字符串，未读到为 `null`，不会填 0。

| 动作 | 字段 | 缺项名 |
|---|---|---|
| `search` | `title` `price` `sales` `shop` `location` | `results` |
| `detail` | `title` `price` `price_note` `estimate` `estimate_note` `sales` `shop` `location` `options`，浏览器材料还可有 `specs` | `title` `price` `shop` `spec_table` |
| `sku` | `sku_id` `variant` `price` `estimate` `stock` `saleable` | `variants` `price` `stock` |
| `reviews` | `excerpt` `date` `variant`（买家购买的规格） | `reviews` `review_dates` `negative_reviews` `followups` |
| `cart` | `title` `price` `variant` `shop` | `cart` `price` `variant` `shop` `item_id` `sku_id` `quantity` |

- **`price` 是页面或规格的标价。** “起”等字样在 `price_note`，说明这是多个规格中的最低价。页面自带的预估到手价放在 `estimate` 和 `estimate_note`，条件未核实，不能当作到手价。
- **天猫页没有可核实的预估价时，上游不给价格。** 这时 `price` 为 `null`，`price_note` 为“天猫页面价格未核实”，`price` 列为缺项。`sku` 中对应规格的价格同样为 `null`。
- **详情里的 `options` 只是可选规格名单，不是参数表。** OpenCLI 读详情时 `spec_table` 总是缺项，需要材质等参数时在浏览器读“参数信息”。
- **同一链接的不同规格价格可能相差很大。** 比价以 `sku` 的 `sku_id` 和 `variant` 为准，不用详情的起价。
- **OpenCLI 评价只取第一页**，最多 20 条，每条最多 150 字，不能单独筛差评或追评，故两项都标为缺失。成功读到的样本会标记 `coverage.window=first_page`，报告时用 `returned` 标注实际条数。请求出错时上游也返回空数组。空数组只表示没读到，绝不当作“没有评价”或“没有差评”。

## 3. 上游行为提示

以下对照 OpenCLI `f0a9f7d`，供统一入口归类错误：

- 登录页报 `AUTH_REQUIRED`；滑块、验证、访问受限页报 `SECURITY_BLOCK`。均停止淘宝本轮自动操作，由用户本人在官方页面处理。
- 页面跳到别的商品或非商品页时 `detail`、`sku` 报 `COMMAND_EXEC`。若输出中的 `ID` 或 `链接` 指向别的商品、登录页或其他域名，`parse` 不返回条目。
- 商品没有独立规格时 `sku` 报 `EMPTY_RESULT`。这不是零结果。
- `reviews` 的原始输出含买家昵称，`parse` 已丢弃，不写入文件或回复。

## 4. 浏览器材料

宿主读完页面后交一个对象。下例为天猫页逐个点选规格后读到的结果：

```json
{
  "read": ["variants"],
  "items": [
    {"url": "https://detail.tmall.com/item.htm?id=600000000001", "sku_id": "700000000001",
     "variant": "套餐: 单枕套 / 尺寸: 48x74cm", "price": "39.00", "stock": 120},
    {"sku_id": "700000000002", "variant": "套餐: 四件套 / 尺寸: 1.8m", "price": "299.00", "estimate": "269.00",
     "stock": "有货", "saleable": true}
  ]
}
```

- `read` 只写确实读完的部分。未列出的部分和字段为 `null` 的部分都会进缺项。
- 每条规格须有 `sku_id`。读不到 `sku_id` 时不要编造，改交 `detail` 材料并在 `options` 中记规格名。
- 搜索页明确显示无匹配时只交 `{"empty": true}`。不要用空的 `items` 表示零结果。
- 分别核对差评筛选和追评入口，只有实际看过的项才在 `read` 中写 `negative_reviews` 或 `followups`。只有综合评价样本时两项都不写。追评要与原购买规格对应，不能按关键词猜测评价倾向。
- 字段名只能用上表中的名称。摘录要短，不含链接、联系方式、@ 提及、订单号等长串号码。材料不合规会直接报错，不会被自动改写。

## 5. 按需只读购物车

用户要求查看或分析购物车时，使用已登录淘宝的 OpenCLI 浏览器会话。普通搜索、比价和跟踪不顺带读取。以下命令在仓库根目录执行，只有最后一条访问购物车。

```sh
python3 -B agent.py source taobao describe --action cart
python3 -B agent.py source taobao route --action cart --limit 10 --have opencli --local
python3 -B agent.py source taobao run --action cart --limit 10 --via opencli
```

OpenCLI 2.1.0 滚动三次，从已加载的网页文字推断商品、展示价、店铺和一行规格。规格最多 40 字，可能截断或错配。`coverage.window=loaded_rows` 只说明读到部分页面，空数组也不能证明购物车为空。不要把序号当作商品编号，或按标题合并不同规格。没有商品链接、商品编号、SKU 编号和购买数量，先按候选核对，单独查证具体商品后再比价。用户给的材料可用 `manual` 离线整理，只填上表购物车字段。

## 6. 不做的事

只开放搜索、详情、规格、评价和只读购物车。不勾选、修改或删除购物车内容，不加购、不下单、不领券、不收藏、不联系客服、不查其他账户信息、不代为登录、不下载图片。点选商品详情页规格只为读价格和库存。OpenCLI 的 `taobao add-cart`、`login`、`whoami` 不在路径里。购物车内容只在本轮使用，不写入仓库或跟踪记录。
