# 拼多多只读接入

[OpenCLI 的拼多多适配器](https://github.com/jackwener/OpenCLI/blob/f0a9f7d2a4d5f59d7b03d0571075e4d8eaf20fec/docs/adapters/browser/pinduoduo.md)只开放 `search`，需要已获准且已登录的浏览器。最多读 H5 首屏 20 项。不要为翻页重放内部请求。准入受阻时停止，不换入口。用户提供的页面材料可离线整理。

```sh
python3 -B agent.py source pinduoduo route --action search --query '示例四件套' --have opencli
python3 -B agent.py source pinduoduo route --action detail --target 940000000001 --have host.browser
python3 -B agent.py source pinduoduo normalize --action detail --target 940000000001 --via manual <<'JSON'
{"read":["title","price","variant","mode","shipping","spec_table"],"items":[{"title":"示例四件套","price":"257.90","price_note":"两人拼单，券后","mode":"group","shipping":"包邮","variant":"标准 200×230cm 四件套","specs":{"面料":"棉"}}]}
JSON
```

- `search` 的 `price` 是卡片展示价，`price_note` 来自 `price_label`，`group_price` 是券前拼单价。OpenCLI 的两个金额已经是元，不再除以 100。二者都不能直接算作所选规格到手价。浏览器材料使用 `read:["results"]`，每张卡片有 `item_id` 和 `title`。
- `detail` 和 `reviews` 只允许宿主操作可见页面或整理用户材料。链接只接受 `mobile.yangkeduo.com/goods.html?goods_id=…` 或数字编号。短链先由宿主确认落地页。跳转登录、验证、强制打开 App 就停。不参团、不发起拼单、不领券、不购买。
- 详情按上面示例逐个规格核实，未知字段省略。`mode` 用 `single` 单买或 `group` 拼单。若能看到 `sku_id` 就记录，否则保留完整选项 `variant`。先核实条件，再将运费转换为数字。券后价不重复扣券，拼单要求和优惠资格没有确认时不参与到手价排序。
- `reviews` 交回 `{"read":["reviews"],"items":[{"variant":"标准四件套","excerpt":"洗后一角缩水","date":"2025-01-01"}]}`。看过对应分区才在 `read` 追加 `negative_reviews` 或 `followups`，没看到购买规格时不能当作本款反馈。
