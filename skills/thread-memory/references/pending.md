# T3 宿主候选筛选

在支持 `functions.exec` 的 T3 中直接用下面的代码块。只向模型返回待核对的 ID、时间和位置，不输出所有历史标题。先在项目根目录执行。脚本不读对话正文、不写文件；工具缺失时按技能正文手动分页。返回后仍须按正文排除自动化和不完整的对话。

```js
async function pending(status, list) {
  if (!status.initialized || !status.projectId || !Number.isFinite(Date.parse(status.since))) {
    throw Error("记忆未初始化或起始时间无效")
  }
  const projectId = status.projectId
  const selected = new Map()
  const finished = new Set(["completed", "idle", "interrupted", "failed", "cancelled"])
  for (const archived of [false, true]) {
    let cursor = 0
    do {
      const page = (await list({ projectId, archived, includeSubagents: false, limit: 100, cursor })).structuredContent
      if (!page?.currentThreadId || page.projectId !== projectId || !Array.isArray(page.threads)) {
        throw Error("无法确认当前项目或分页结果")
      }
      for (const t of page.threads) {
        if (t.threadId === page.currentThreadId || t.parentThreadId || t.movedTo ||
            t.createdBy !== "user" || !finished.has(t.status) || t.waitingForInput ||
            (t.projectId && t.projectId !== projectId)) continue
        const last = status.cursors[t.threadId]
        const time = Date.parse(t.updatedAt)
        if (!t.threadId || !Number.isFinite(time)) throw Error("线程缺少标识或时间")
        if (time < Date.parse(status.since) || (last && time <= Date.parse(last.updatedAt))) continue
        selected.set(t.threadId, {threadId: t.threadId, updatedAt: t.updatedAt, afterPosition: last?.position ?? -1})
      }
      if (page.nextCursor !== null && (!Number.isInteger(page.nextCursor) || page.nextCursor <= cursor)) {
        throw Error("分页不完整")
      }
      cursor = page.nextCursor
    } while (cursor !== null)
  }
  return [...selected.values()].sort((a, b) => Date.parse(a.updatedAt) - Date.parse(b.updatedAt))
}

const result = await tools.exec_command({cmd: "python3 -B agent.py skill thread-memory status", max_output_tokens: 100000})
if (result.exit_code !== 0) throw Error("无法读取记忆进度")
const status = JSON.parse(result.output)
const threads = await pending(status, tools.mcp__t3_code__t3_thread_list)
text({projectId: status.projectId, since: status.since, threads})
```
