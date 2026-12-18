# 闲鱼来源

实搜或读闲鱼商品前读本页。`adapter.py` 只生成只读调用、整理读到的内容，不联网，也不启动任何工具。宿主按用户授权执行调用，再把成功输出或浏览器材料交回。错误码、受阻、观察时间和回执由统一入口处理。

## 1. 动作与路径

| 动作 | 参数 | OpenCLI（优先） | 浏览器 | 条目 `scope` |
|---|---|---|---|---|
| `search` | `query`，可选 `city`，`limit` 1–60，默认 10 | `xianyu search` | 搜索页 | `card` |
| `detail` | `target` | `xianyu item` | 商品页 | `detail` |

- `city` 只用于搜索，填 2 到 12 个汉字的城市名，例如 `深圳`。OpenCLI 交给服务端按地区筛选，浏览器须在页面筛选中手动选定。
- `target` 填商品 ID 或 `www.goofish.com/item?id=…` 链接，其余参数会被丢弃。m.tb.cn 分享短链须先在浏览器打开，再用跳转后的商品链接。个人主页、搜索页、淘宝链接和其他域名直接报错。
- 每件挂牌就是一个商品，不给 `sku_id`。`detail` 不用 `limit`，传了也不起作用。

```bash
python3 -B agent.py source xianyu route --action search --query 'iPad Air 5' --city 深圳 --have opencli --have host.browser
python3 -B agent.py source xianyu normalize --action detail --target 800000000001 --via opencli < payload.json
```

## 2. 读到什么，缺什么

条目都有 `item_id`、规范 `url`（`https://www.goofish.com/item?id=…`）和 `scope`。

| 动作 | 字段 | 缺项名 |
|---|---|---|
| `search` | `title` `price` `condition` `location` `specs`（品牌） | `results` |
| `detail` | `title` `price` `condition` `location` `status` `excerpt`（描述摘录） `specs`（品牌、分类），浏览器材料还可有 `shipping` | `title` `price` `condition` `location` `description` `shipping` |

- **`price` 是卖家挂牌价，不是成交价，也不含运费。** 原价、“想要”人数、浏览和收藏数不返回，它们不能当作评价或行情。
- **`condition` 保留页面原文**，例如“几乎全新”“轻微使用痕迹”。全新与二手要分开比较。
- **OpenCLI 的详情没有运费和自提信息**，所以 `shipping` 总是缺项。需要时在浏览器读商品页，写成“包邮”“运费 12 元”“仅自提”等短句。
- **描述只留 140 字以内的摘录**，联系方式、链接、长串号码会被遮盖。缺件、保修、发票等说法以描述原文为准，未提及不等于没有。
- 空数组只表示没读到，缺项列全部部分，绝不当作零结果。

## 3. 上游行为提示

以下对照 OpenCLI `f0a9f7d`，供统一入口归类错误：

- 需要登录或会话过期时报 `AUTH_REQUIRED`。
- **`xianyu item` 遇到验证码或风控时报 `EMPTY_RESULT`**，提示含 “blocked by verification or risk control”。这是受阻，不是商品不存在。`xianyu search` 遇到验证页报 `COMMAND_EXEC`。两者都停止闲鱼本轮自动操作，由用户本人处理。
- 搜索明确无匹配时报 `EMPTY_RESULT`；页面脚本未就绪报选择器错误。
- **原始输出含卖家昵称、卖家 ID、个人主页链接、回复率和图片地址。** 它们只在本轮使用，不写入文件、记忆或回复，`parse` 已丢弃。

## 4. 浏览器材料

宿主读完页面后交一个对象：

```json
{
  "read": ["title", "price", "condition", "location", "description", "shipping"],
  "items": [{
    "item_id": "800000000001",
    "title": "iPad Air 5 64G",
    "price": "2300",
    "condition": "几乎全新",
    "location": "深圳",
    "status": "在售",
    "shipping": "包邮，可同城自提",
    "excerpt": "自用一年，无磕碰，配件齐全，保修到明年三月",
    "specs": {"品牌": "Apple/苹果"}
  }]
}
```

- `read` 只写确实读完的部分。未列出的部分和字段为 `null` 的部分都会进缺项。
- 搜索卡片逐条写进 `items`。页面明确显示无匹配时只交 `{"empty": true}`。不要用空的 `items` 表示零结果。
- 字段名只能用上表中的名称，不能有卖家名、头像、图片、聊天内容或“想要”人数。摘录要短，不含链接、联系方式、@ 提及、长串号码。材料不合规会直接报错，不会被自动改写。

## 5. 不做的事

只开放搜索和详情。不点“我想要”、聊一聊、购买、收藏或关注，不看私信、会话、个人主页，不发布或回复，不代为登录，不下载图片。OpenCLI 的 `xianyu chat`、`inbox`、`messages`、`reply`、`publish`、`login`、`whoami` 不在路径里。
