# 偏好分析与推荐工作流

## 一次只读查询

先给需要的动作运行 `source qqmusic describe --action ...`。仅在 QQ 音乐账号已授权且需求包含相应数据时用以下命令。所有命令从项目根目录运行。

```sh
python3 -B agent.py skill music-recommend plan --local --have qqmusic-api --period month --daily --radio
python3 -B agent.py skill music-recommend recommend --via qqmusic-api --period month --daily --radio --count 30
```

`--playlist` 指定作为收藏依据的歌单，可重复。`--candidate-playlist` 只提供候选。`--period` 可分别取 day、week、month。`--query` 只发送明确指定的搜索词，注意不包含个人笔记。不要擅自扩大读取范围。自动命令在请求前验证全部输入，每轮最多 12 个读取动作。

## 需要场景判断或补充候选时

先用 `collect` 替换 `recommend`，只获取一次有序回执。在当前会话中处理，避免为反复排名重新联网。把回执交给 `profile` 分析或 `rank` 排序。离线输入可用 collect 的 `observations`，也可按执行顺序分组为 `library`、`reports`、`candidates` 三个回执数组，后者只用于实际按该顺序取得的材料。

- 只要报告时，可将 `source qqmusic run --action report --period month --via qqmusic-api` 的输出直接交给 `profile`。报告中的次数与时长分开，重叠周期不累加。对照不同周期的高频歌手和代表作描述稳定偏好与变化。月报流派分布覆盖近六个月，不给每首歌强贴标签。
- 需要场景时，先根据用户指定的歌单或核实的曲目资料给候选加注释。在输入顶层增加 `"notes":{"S02":{"scenes":["深夜"],"genres":["爵士"],"similar_to":["S01"],"basis":"用户描述两曲都有相近的钢琴伴奏"}}`。这些字段仅是判断依据，不会提交给平台。相似曲必须能追溯到输入中的收藏或报告。若使用一张已明确符合场景的歌单，可直接指定 `--scene 深夜 --scene-playlist 100000001`。缺依据时标注并放在后面，`--strict-scene` 则只保留有依据的曲目。
- 主动排除的歌曲放入顶层 `blocked_mids` 数组。可用 `--exclude-artist`、`--exclude-version live/remix/cover/instrumental`、`--new-artists`、`--max-per-artist`，只对已知的歌手或版本生效。
- 候选来自官方搜索、推荐、电台或已核实歌单。核对歌名、歌手和版本。仅有文本、截图或无 mid 的候选放在 pending 中。明确要求离线时不补搜。推荐现成歌单时用歌单搜索或 ai-playlists 找线索，再用 playlist 验证。比较同一批可识别曲目的重合数与分母，列出代表作并链接到歌单。
- 同一 mid 合并来源，按规范化歌名和歌手再次排重。先按场景匹配，再参考收藏歌手频次、榜单偏好、注释和探索性。对应权重为 20、25、25、15、10，未取得的维度不参与。本轮没有持续记忆的权重。每位歌手默认最多两首。30 首时目标为熟悉歌手 15、相近候选 10、探索 5，按可用证据调整，不保证命中率或小众程度。
- 遇到 `blocked` 或 `page_info.interruption` 中的阻断码就停止该来源。只读了一部分歌单、缺少「我喜欢」或报告缺榜单时，按实际覆盖范围报告。

## 离线示例

```sh
python3 -B agent.py skill music-recommend profile < tests/fixtures/qqmusic/demo.json
python3 -B agent.py skill music-recommend rank --scene 深夜 --count 3 < tests/fixtures/qqmusic/demo.json
```

严格要求深夜场景时，在第二条命令加 `--strict-scene`，样例中只有两首有依据。`--scene-playlist` 用于 plan、collect、recommend，离线 rank 直接使用输入中的 notes。`filtered.saved` 数的是被排除的候选记录数，包含同曲的不同版本。推荐分组不证明曲风相似。

示例由虚构回执组成，链接只用于验证格式。
