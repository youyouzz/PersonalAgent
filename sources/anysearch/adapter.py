"""Single-query AnySearch adapter. Vertical parameters come from get_sub_domains."""

import re
from urllib.parse import parse_qs, urlsplit

from core import web_search as web
from core.mcp import Reader, failure
from core.web_search import MAX_LIMIT, parse

ACTIONS = ("search",)
PARAMS = {"search": ("query", "limit")}
VIA, TOOL = "anysearch-mcp", "search"
OPTIONAL_READERS = {VIA: Reader("https://api.anysearch.com/mcp", {TOOL},
                                headers={"X-Anysearch-Client": "mcp/1.0.0"})}
EMPTY_PATHS = {("search", VIA)}
DOMAINS = ("general", "academic", "film", "wechat", "weibo")
EXTRA_PARAMS = {"domain": DOMAINS}
DESCRIBE = {
    "parts": {"search": ("results",)},
    "example": {"search": {"query": "故宫博物院 展览"}},
    "params": {"search": {"domain": {"type": "string", "required": False, "default": "general",
                                     "choices": list(DOMAINS), "means": "单次查询的检索领域"}}},
    "paths": {VIA: {"login": "none", "account": "none", "note": "匿名查询按 IP 限流"}},
    "about": {"search": "公开网页或垂直索引线索。社媒查询仅保留目标站的文章、帖子链接。"},
}


def canonical_input(action, params):
    return web.search_input(action, params, domains=DOMAINS)


_params = canonical_input


def routes(action, params):
    p = canonical_input(action, params)
    args = {"query": p["query"], "max_results": p["limit"]}
    domain = p["domain"]
    if domain in ("wechat", "weibo"):
        kind = "wechatmp" if domain == "wechat" else "weibo"
        args.update(domain="social_media", sub_domain="social_media.social_media",
                    sub_domain_params={"type": kind, "keyword": p["query"]})
    elif domain in ("academic", "film"):
        args.update(domain=domain, sub_domain={"academic": "academic.paper", "film": "film.info"}[domain])
    return [{"via": VIA, "tool": TOOL, "arguments": args}]


def _matches(domain, url):
    parts = urlsplit(url)
    if domain == "wechat":
        return (parts.hostname == "mp.weixin.qq.com" and
                (bool(re.fullmatch(r"/s/[A-Za-z0-9_-]+/?", parts.path))
                 or parts.path == "/s" and {"__biz", "mid"} <= parse_qs(parts.query).keys()))
    if domain == "weibo":
        return (parts.hostname in {"weibo.com", "www.weibo.com", "m.weibo.cn", "weibo.cn"}
                and bool(re.fullmatch(r"/(?:\d+|detail|status|comment)/[A-Za-z0-9]+/?", parts.path)))
    return True


def _decode(blocks):
    text = "\n".join(blocks).strip()
    count = re.search(r"(?im)^## Search Results \((\d{1,4}) results?\b", text)
    rows = []
    for block in re.split(r"(?m)^### \d+\.\s+", text)[1:]:
        title, _, rest = block.partition("\n")
        fields, summary = {}, []
        for line in rest.splitlines():
            if line.strip() == "---":
                break
            field = re.match(r"^- \*\*([^*]+)\*\*:\s*(.*)$", line)
            if field:
                fields[field[1]] = field[2].strip()
            elif line.startswith("- "):
                summary.append(line[2:])
        rows.append({"url": fields.get("URL"), "title": title, "date": fields.get("Published"),
                     "excerpt": " ".join(summary)})
    complete = int(count[1]) == len(rows) if count else bool(rows)
    return rows, set() if complete else {"format"}


def prepare_read(action, params, data, via):
    return web.prepare(canonical_input(action, params), data, via, _decode, _matches)


def validate_receipt(raw):
    web.validate(raw, _matches)
