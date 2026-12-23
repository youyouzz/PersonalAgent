"""One search decision at a time. Intent and authorization come from the host, never from a page."""

import argparse
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from core import platforms, web_search
from core.catalog import load
from core.receipts import checked_results
from sources.anysearch.adapter import DOMAINS

WEB = "host.websearch"
READERS = ("anysearch", "exa", "wikidata")
SITES = {"wechat": "mp.weixin.qq.com", "weibo": "weibo.com"}
# An ordered preference is not a queue. Never send several providers the same question at once.
PREFERENCES = {
    "web": (WEB, "exa", "anysearch"),
    "research": ("exa", WEB, "anysearch"),
    "entity": ("wikidata", WEB),
    "domestic": ("xiaohongshu", "zhihu"),
    "overseas": ("reddit", "x"),
    **{d: ("anysearch", WEB) for d in DOMAINS if d != "general"},
    "personal": (), "offline": (),
}
GAPS = ("empty", "missing", "failed", "blocked")


def _first(source, intent, params, have, local):
    if source == WEB:
        if WEB not in have:
            return None
        query = params["query"]
        if intent in SITES:
            query = f"site:{SITES[intent]} {query}"
        elif intent == "academic":
            query += " paper DOI"
        elif intent == "film":
            query += " 电影 电视剧"
        return {"via": WEB, "query": query, "limit": params["limit"]}
    if source == "xiaohongshu":
        from sources.xiaohongshu import xhs_tools
        plan = xhs_tools.route("search", [v for v in have if v in xhs_tools.VIAS],
                               sort="comprehensive", local=local, **params)
    else:
        plan = platforms.plan(source, "search", params, have, local=local)
    return next(iter(plan["steps"]), None)


def plan(query=None, *, intent="web", have=(), only=None, limit=5, tried=(), gap=None, local=False):
    """Select one eligible provider and path. A second decision needs a specific unresolved gap."""
    policy = PREFERENCES[intent]
    out = {"schema": "search-plan/1", "intent": intent, "executed": False, "steps": [],
           "source": None, "access_checked": False}
    if not policy:
        return dict(out, stop=intent, handoff="recall" if intent == "personal" else "manual")
    if only is not None:
        if only != WEB and only not in load()["skills"]["search"]["sources"]:
            raise ValueError("未登记的搜索来源")
        if intent in SITES and only not in policy:
            raise ValueError("指定来源无法限定该站点")
        policy = (only,)
    tried = set(tried)
    if gap and (not tried or gap not in GAPS):
        raise ValueError("补搜须指明已经查过的来源和实际缺口")
    if tried:
        if not tried <= set(policy):
            raise ValueError("已查来源不属于本次检索范围")
        if not gap:
            return dict(out, stop="no_gap")
        if only or len(tried) > 1:
            return dict(out, stop="source_fixed" if only else "budget_exhausted")
    public = web_search.search_input("search", {"query": query, "limit": limit})
    paths = [v for v in platforms.capabilities(have) if v != "manual"]
    for source in policy:
        if source in tried:
            continue
        params = dict(public)
        if source == "anysearch" and intent in DOMAINS:
            params["domain"] = intent
        step = _first(source, intent, params, paths, local)
        if step:
            return dict(out, source=source, params=params, steps=[step], gap=gap,
                        reason="explicit" if only else "gap" if gap else
                        "primary" if source == policy[0] else "unavailable")
    return dict(out, stop="NO_ROUTE")


def run(**options):
    """Execute only our anonymous MCP reads. All other work stays with the selected host or skill."""
    decision = plan(**options)
    source = decision["source"]
    if source not in READERS:
        return decision
    via = decision["steps"][0]["via"]
    receipt = platforms.execute(source, "search", decision["params"], via)
    platforms.validate_result(receipt)
    return dict(decision, executed=True, result=receipt)


def merge(results):
    """Group observed URLs, preserving observation references, not synthesizing evidence."""
    if not isinstance(results, list):
        raise ValueError("请提供搜索回执数组")
    links = {}
    attempts = []
    adapters = {s: (platforms.validate_result, platforms.BLOCK) for s in READERS}
    for raw in results:
        if not isinstance(raw, dict) or raw.get("source") not in (*READERS, WEB):
            raise ValueError("仅合并新搜索来源和宿主网页的搜索结果")
        if raw["source"] == WEB:
            if (raw.keys() != {"source", "urls"} or not isinstance(raw["urls"], list)
                    or not raw["urls"]):
                raise ValueError("宿主网页仅交回非空 urls 数组")
        elif raw.get("action") != "search":
            raise ValueError("仅合并搜索线索，属性声明须逐条核实")
    verified = checked_results((r for r in results if r["source"] != WEB), adapters)
    for index, raw in enumerate(results):
        if raw["source"] == WEB:
            urls = raw["urls"]
            attempts.append({"source": WEB, "coverage": {"returned": len(urls), "stop_reason": "unknown"}})
        else:
            receipt = next(verified)
            urls = [row["url"] for row in receipt["items"]]
            attempts.append({k: receipt[k] for k in ("source", "status", "coverage", "missing", "error")})
        for url in urls:
            observed = links.setdefault(web_search.canonical_url(url), [])
            if index not in observed:
                observed.append(index)
    return {"schema": "search-links/1", "observations": attempts,
            "links": [{"url": url, "observations": ids} for url, ids in links.items()]}


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if hasattr(namespace, self.dest):
            parser.error(f"{option_string} 每次只能指定一次")
        setattr(namespace, self.dest, values)


def main():
    cli = argparse.ArgumentParser(description="选择一条搜索路径，有明确缺口时再补搜", allow_abbrev=False)
    commands = cli.add_subparsers(dest="command", required=True)
    for cmd in ("plan", "run"):
        sub = commands.add_parser(cmd, allow_abbrev=False, help="只选路径" if cmd == "plan" else "仅直连选中的匿名 MCP")
        sub.add_argument("--intent", choices=tuple(PREFERENCES), action=_Once, default=argparse.SUPPRESS)
        sub.add_argument("--only", action=_Once, default=argparse.SUPPRESS,
                         help="用户限定的单一来源，填平台名或 host.websearch")
        sub.add_argument("--query", help="脱敏后的公开检索词")
        sub.add_argument("--limit", type=int, default=5)
        sub.add_argument("--have", action="append", default=[], help="获准路径，可重复或逗号分隔")
        sub.add_argument("--local", action="store_true", help="检查本机依赖，不探测网络")
        sub.add_argument("--tried", action="append", default=[], help="已查询的来源名，可重复")
        sub.add_argument("--gap", choices=GAPS, help="已有查询仍不能回答的原因")
    commands.add_parser("merge", help="从标准输入的搜索回执数组按原文链接去重")
    args = vars(cli.parse_args())
    command = args.pop("command")
    try:
        if command == "merge":
            out = merge(platforms.read_json(sys.stdin))
        else:
            out = (run if command == "run" else plan)(**args)
        print(json.dumps(out, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError, KeyError, AttributeError, IndexError, OverflowError) as exc:
        cli.error("搜索回执无效" if command == "merge" else str(exc))


if __name__ == "__main__":
    main()
