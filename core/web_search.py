"""Validate public search queries and normalize citation URLs."""

import re
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from core import content
from core.coverage import DEFAULT_LIMIT

MAX_LIMIT = 10
VIA = "host.websearch"
DOMAIN_RULE = ("把 domains 传给搜索工具的域名参数，不要写成检索词里的 site:，没有域名参数时才这样写。域外结果一律丢弃。"
               '工具拒绝搜索该域名时交 {"error": "TOOL_UNAVAILABLE"}，不去掉限制重搜。')
_SECRET = re.compile(r"(?i)(?:api[ _-]?key|token|password|secret|authorization|密钥|密码|令牌)"
                     r"""['"]?\s*[:：=＝]|bearer\s+\S+|(?<![a-z0-9])(?:sk-|ghp_|github_pat_)[A-Za-z0-9_-]{12,}""")
# Keep article identifiers only. Opaque redirect targets, signatures and arbitrary query
# values should never travel back into the assistant's context as if they were sources.
_IDS = {"id", "v", "p", "page", "article", "articleid", "aid", "doc", "docid", "item", "issue",
        "pmid", "doi", "title", "curid", "lang", "mid", "idx", "sn", "__biz"}
_IGNORED = {"fbclid", "gclid", "spm", "session", "sessionid", "token", "access_token", "password",
            "pwd", "api_key", "signature", "sig"}
# /s/ is the web preview of the same Telegram post. Channel pages differ only by their cursor.
_TELEGRAM_POST = re.compile(r"(?:/s)?(/[A-Za-z0-9_]{4,32}/[1-9][0-9]*)/?")
_TELEGRAM_CURSOR = {"before", "after"}
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]")


def public_host(host):
    return (isinstance(host, str) and bool(_HOST.fullmatch(host))
            and not host.endswith((".localhost", ".local", ".internal")))


def site_step(query, *domains, **extra):
    """A host web search limited to some sites. Hosts can silently ignore a site: operator
    written inside the query, so the limit travels as its own field."""
    return {"via": VIA, "query": query, "domains": list(domains), **extra}


def contains_secret(value):
    return isinstance(value, str) and bool(_SECRET.search(value))


def canonical_url(url, *, require_identity=False):
    """Normalize a public citation offline. For deduplication, refuse ambiguous reductions."""
    if (not isinstance(url, str) or not 1 <= len(url) <= 2048 or not url.isprintable()
            or re.search(r'[\s\\<>"`]', url)):
        raise ValueError("无效的搜索结果链接")
    parts = urlsplit(url)
    host = parts.netloc.lower()
    path = parts.path or "/"
    decoded = unquote(path)
    if (parts.scheme not in ("http", "https") or not public_host(host)
            or not decoded.isprintable() or "@" in decoded or "\\" in decoded or contains_secret(decoded)
            or (host in {"google.com", "www.google.com"} and path in {"/url", "/goto"})):
        raise ValueError("需要公开原文链接，不能带账号、凭据或跳转地址")
    keep, ignored = _IDS, _IGNORED
    if host == "t.me":
        post = _TELEGRAM_POST.fullmatch(path)
        if post:
            path = post[1]
            ignored = _IGNORED | _TELEGRAM_CURSOR | {"single"}
        elif path.startswith("/s/"):
            keep = _IDS | _TELEGRAM_CURSOR
    from core.adapters import citation_adapter
    platform = citation_adapter(host)
    if platform:
        ignored = ignored.union(getattr(platform, "CITATION_TRACKING", ()))
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True, max_num_fields=80)
             if k.lower() not in ignored and not k.lower().startswith("utm_")]
    if require_identity and (len({k.lower() for k, _ in query}) != len(query)
                             or re.search(r"^!|[/=?]", unquote(parts.fragment))):
        raise ValueError("无法确定原文链接的唯一标识")
    if platform:
        cleaned = urlunsplit((parts.scheme, host, path, urlencode(query), ""))
        citation = platform.citation_url(cleaned, require_identity=require_identity)
        if citation:
            return citation
    ids = []
    for k, v in query:
        if (k.lower() in keep and re.fullmatch(r"[\w./~+=:-]{1,180}", v)
                and "//" not in v and not contains_secret(v)):
            ids.append((k, v))
        elif require_identity:
            raise ValueError("链接含无法确认用途的参数，请提供公开原文链接")
    return urlunsplit((parts.scheme, host, path, urlencode(sorted(ids)), ""))


def search_input(action, params):
    if action != "search" or not isinstance(params, dict) or set(params) - {"query", "limit"}:
        raise ValueError("不支持的搜索动作或参数")
    q = content.query(params.get("query"))
    limit = params.get("limit", DEFAULT_LIMIT)
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit 须为 1 至 {MAX_LIMIT} 的整数")
    if contains_secret(q):
        raise ValueError("搜索词不能包含凭据")
    return {"query": q, "limit": limit}
