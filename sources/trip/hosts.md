# Trip.com 旅行查询

按 [Trip.com 官方仓库](https://github.com/Trip-com-Group/trip-deals-plugin) 的只读协议，连接 `https://ext-agent-api.trip.com/mcp`。不需要用户账号、密钥或本地服务。只发送本次查询必需的地点、时间、人数、市场和币种等条件。不得提交个人身份、订单、凭据或联系方式。结果链接可能带渠道追踪参数。

先运行 `python3 -B agent.py source trip describe --action <动作>`。仅在获准查询时，用 `route --local --have trip-mcp` 加动作参数生成调用，核对工具和参数。用 `run --via trip-mcp` 或由宿主调用同名工具，二选一。不要重复查价。遇限流、登录、验证或权限限制就停止。串行查询，不批量轮询。

| 动作 | 只读工具 | 范围 |
|---|---|---|
| `hotels` | `search_hotels` | 一间房，第一页酒店和参考价格 |
| `flights` | `search_flights` | 单程或往返的缓存报价 |
| `trains` | `search_trains` | 单程班次和最低票价，直达时可附成人席别报价，余票待核 |
| `cars` | `search_car_rentals` | 少量推荐车型，不支持中国大陆取车 |

仅供查价和选项核对。预订、付款均由用户在平台完成。不得将结果当作携程国内站会员价、最终成交价或可订承诺。

## 使用方法

在仓库根目录运行。示例日期需换成实际出行日期。默认中文（`zh-HK`）、人民币、1 位成人，仅支持成人查询。酒店、机票和火车票默认取 10 条，最多 20 条。

```sh
python3 -B agent.py source trip describe --action trains
python3 -B agent.py source trip route --local --have trip-mcp --action trains --origin 北京南 --destination 上海虹桥 --date 2027-01-10 --direct only --sort FASTEST
python3 -B agent.py source trip run --via trip-mcp --action trains --origin 北京南 --destination 上海虹桥 --date 2027-01-10 --direct only --sort FASTEST
```

其他动作同样先看 `describe`，按需将下列条件用于 `route` 和 `run`。

- 酒店用 `--action hotels --city 上海 --latitude 31.2304 --longitude 121.4737 --checkin 2027-01-10 --checkout 2027-01-11`。坐标用已核实的市中心或指定地标，避免提交住址。销售市场 `--market` 默认 `CN`。
- 机票用 `--action flights --origin BJS --destination SHA --date 2027-01-10`。填 IATA 城市代码。加 `--return_date 2027-01-12` 查往返，`--direct only` 限直飞。舱位 `--cabin` 默认经济舱 `Y`。
- 租车用 `--action cars --country US --pickup 'Los Angeles International Airport' --pickup_time '2027-01-10 10:00' --dropoff_time '2027-01-12 10:00'`。按当地时间，同地取还。`--country` 仅用于本地检查是否支持取车，需核对返回的取还车地点。

宿主已配置同一 MCP 时，可将 `route` 的单个步骤交给相同查询条件的 `check-call` 从标准输入核对。只调用步骤指定的工具，原样发送 `arguments`。将 JSON-RPC 响应、MCP 工具结果或其中的 `structuredContent` 从标准输入交给 `normalize --via trip-mcp`，带上原查询条件。用户提供同格式的离线材料时用 `--via manual`。只有展示文本时不能自动还原价格口径，说明缺口，勿当作无匹配。

## 解读回执

- 酒店的 `nightly_before_tax` 是税前每晚价，`stay_total_with_tax` 是整个入住期含税总价。仅官方星级写入 `stars`，评分同时看 `score` 和 `score_scale`。酒店链接只保留酒店和入住条件。
- 机票的 `cached_per_adult` 是缓存成人单价。按每个方向核对 `journeys` 的当地时间、机场代码与城市名。`city_codes` 缺项表示服务未回传足以自动核验城市的代码，需对照实际机场。`cabin`、`connections`、`stops` 分别提示舱位、换乘或经停待核。
- 火车按 `origin`、`destination` 看每条的实际站名。`resolved_origin`、`resolved_destination` 是平台识别的查询范围，可能扩大到全市。`station_match` 为 false 时与平台识别的站点不符，null 时无法自动核对。指定车站时继续核对原始要求，分开列出其他站点。中转方案不把单段的席别价当作全程价。
- `coverage` 记录本次读到的范围。酒店只查第一页，租车只查推荐车型。达到上限或少于上限都不能证明已读完。`missing` 中的 `invalid_items` 表示有条目未通过核验，`upstream_warning` 表示服务另有未解析的提示。`empty` 只表示本次查询明确返回空列表。超时、受阻或无法解析均不能据此判断无票或无房。
