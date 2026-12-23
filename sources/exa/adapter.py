"""One anonymous Exa web search, preserving links and short highlights only."""

import re

from core import web_search as web
from core.mcp import Reader, failure
from core.web_search import MAX_LIMIT, parse, search_input as canonical_input, validate as validate_receipt

ACTIONS = ("search",)
PARAMS = {"search": ("query", "limit")}
VIA, TOOL = "exa-mcp", "web_search_exa"
OPTIONAL_READERS = {VIA: Reader("https://mcp.exa.ai/mcp", {TOOL})}
EMPTY_PATHS = {("search", VIA)}
DESCRIBE = {
    "parts": {"search": ("results",)},
    "example": {"search": {"query": "direct air capture field studies"}},
    "paths": {VIA: {"login": "none", "account": "none", "note": "匿名搜索有每日免费限额"}},
    "about": {"search": "语义检索公开研究、报告和原始资料。搜索摘要只作线索。"},
}
_params = canonical_input
_OBJECTIVE = ("Prioritize original studies, reports and primary sources relevant to the query. "
              "Highlight direct evidence, limitations and contrary findings. Avoid duplicate coverage.")


def routes(action, params):
    p = canonical_input(action, params)
    return [{"via": VIA, "tool": TOOL, "arguments": {"query": p["query"], "numResults": p["limit"],
                                                    "objective": _OBJECTIVE}}]


def _decode(blocks):
    text = "\n".join(blocks).strip()
    if re.fullmatch(r"No (?:search )?results(?: found)?[.!]?", text, re.I):
        return [], set()
    rows = []
    for block in re.split(r"(?m)^Title:[ \t]*", text)[1:]:
        title, _, rest = block.partition("\n")
        sections = re.split(r"(?m)^(?:Highlights|Text|Contents):[ \t]*", rest, maxsplit=1)
        header, excerpt = sections[0], sections[1] if len(sections) > 1 else ""
        fields = dict(re.findall(r"(?m)^(URL|Published(?: Date)?):[ \t]*(.*)$", header))
        rows.append({"url": fields.get("URL", "").strip(), "title": title, "excerpt": excerpt,
                     "date": fields.get("Published") or fields.get("Published Date")})
    return rows, set() if rows else {"format"}


def prepare_read(action, params, data, via):
    return web.prepare(canonical_input(action, params), data, via, _decode)
