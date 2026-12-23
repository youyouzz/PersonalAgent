"""Common input, public link and summary rules for web search providers."""

import re
from datetime import date
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from core import content, mcp
from core.coverage import DEFAULT_LIMIT

MAX_LIMIT = 10
_SECRET = re.compile(r"(?i)(?:api[ _-]?key|token|password|secret|authorization|密钥|密码|令牌)"
                     r"""['"]?\s*[:：=＝]|bearer\s+\S+|(?<![a-z0-9])(?:sk-|ghp_|github_pat_)[A-Za-z0-9_-]{12,}""")
# Keep article identifiers only. Opaque redirect targets, signatures and arbitrary query
# values should never travel back into the assistant's context as if they were sources.
_IDS = {"id", "v", "p", "page", "article", "articleid", "aid", "doc", "docid", "item", "issue",
        "pmid", "doi", "title", "curid", "lang", "mid", "idx", "sn", "__biz"}
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}")


def contains_secret(value):
    return isinstance(value, str) and bool(_SECRET.search(value))


def canonical_url(url):
    """Normalize an observed public HTTP(S) citation. This never opens a URL."""
    if (not isinstance(url, str) or not 1 <= len(url) <= 2048 or not url.isprintable()
            or re.search(r'[\s\\<>"`]', url)):
        raise ValueError("无效的搜索结果链接")
    parts = urlsplit(url)
    host = parts.netloc.lower()
    path = parts.path or "/"
    decoded = unquote(path)
    if (parts.scheme not in ("http", "https") or not _HOST.fullmatch(host)
            or host.endswith((".localhost", ".local", ".internal"))
            or not decoded.isprintable() or "@" in decoded or "\\" in decoded or contains_secret(decoded)
            or (host in {"google.com", "www.google.com"} and path in {"/url", "/goto"})):
        raise ValueError("需要公开原文链接，不能带账号、凭据或跳转地址")
    ids = [(k, v) for k, v in parse_qsl(parts.query, max_num_fields=80)
           if k.lower() in _IDS and re.fullmatch(r"[\w./~+=:-]{1,180}", v) and not contains_secret(v)]
    return urlunsplit((parts.scheme, host, path, urlencode(sorted(ids)), ""))


def search_input(action, params, *, domains=()):
    allowed = {"query", "limit"} | ({"domain"} if domains else set())
    if action != "search" or not isinstance(params, dict) or set(params) - allowed:
        raise ValueError("不支持的搜索动作或参数")
    q = content.query(params.get("query"))
    limit = params.get("limit", DEFAULT_LIMIT)
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit 须为 1 至 {MAX_LIMIT} 的整数")
    if contains_secret(q):
        raise ValueError("搜索词不能包含凭据")
    result = {"query": q, "limit": limit}
    if domains:
        domain = params.get("domain", "general")
        if domain not in domains:
            raise ValueError("不支持该搜索领域")
        result["domain"] = domain
    return result


def _summary(row):
    url = canonical_url(row.get("url"))
    item = {"url": url, "key": url, "scope": "summary"}
    for k, limit in (("title", content.MAX_TITLE), ("excerpt", content.MAX_SUMMARY)):
        value = row.get(k)
        if isinstance(value, str) and not contains_secret(value):
            text = content.clean(value, limit)
            if text:
                item[k] = text
    value = row.get("date")
    if isinstance(value, str) and re.match(r"^\d{4}-\d\d-\d\d(?:[T ]|$)", value):
        try:
            item["date"] = date.fromisoformat(value[:10]).isoformat()
        except ValueError:
            pass
    return item


def prepare(p, data, via, decode, matches=None):
    """Parse exactly one reply. Only explicit zero counts become empty results."""
    error = mcp.failure(data)
    if error:
        return {"error": error}
    if via == "manual" and not (isinstance(data, dict) and ("content" in data or "result" in data)):
        if data == {"empty": True}:
            return data
        rows, truncated = content.material(data, "search")
        missing = {"results"} if truncated else set()
    else:
        rows, missing = decode(mcp.text_blocks(data))
        if not rows and not missing:
            return {"empty": True}
        truncated = False
    seen, items = set(), []
    for row in rows:
        if len(items) == p["limit"]:
            break
        try:
            item = _summary(row)
        except ValueError:
            missing.add("original_url")
            continue
        if matches and not matches(p["domain"], item["url"]):
            missing.add("off_domain")
            continue
        if item["url"] not in seen:
            if "title" not in item and "excerpt" not in item:
                missing.add("summary")
            seen.add(item["url"])
            items.append(item)
    return {"items": items, "missing": sorted(missing), "truncated": truncated}


def parse(action, params, data, via):
    return data["items"], data["missing"]


def validate(raw, matches=None):
    p = raw["input"]
    if not isinstance(raw.get("coverage"), dict) or raw["coverage"].get("limit") != p["limit"]:
        raise ValueError("搜索回执须保留范围和上限")
    if set(raw["missing"]) - {"search", "off_domain", "original_url", "results", "format", "summary"}:
        raise ValueError("搜索回执含未知缺项")
    seen = set()
    for row in raw["items"]:
        if (row != _summary(row) or row["url"] in seen
                or not ({"title", "excerpt"} & row.keys()) and "summary" not in raw["missing"]
                or (matches and not matches(p["domain"], row["url"]))):
            raise ValueError("搜索回执含重复、非目标来源或未规范化条目")
        seen.add(row["url"])
