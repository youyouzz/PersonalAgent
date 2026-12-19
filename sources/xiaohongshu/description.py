"""Static description of Xiaohongshu actions for core.describe. No routing, IO or tool calls.

Parameters and path order are read from xhs_source and xhs_tools, so `route` stays the only rule.
"""

from sources.xiaohongshu.xhs_source import (ACTIONS, DEFAULT_LIMIT, MAX_COMMENT_LIMIT, MAX_ITEMS,
                                            MAX_QUERY, PARTS, SCOPES, SORTS)
from sources.xiaohongshu.xhs_tools import PREFERENCE, STRUCTURED

SCOPE = {action: list(SCOPES[action]) for action in ACTIONS}
_UNSIGNED = "读帖要用搜索结果给出的带 xsec_token 的完整链接。只有站内路径或缺签名时，只能走浏览器或视觉"

DESCRIBE = {
    "example": {"search": {"query": "大冲 房东直租"},
                "read": {"url": "https://www.xiaohongshu.com/explore/000000000000000000000001"}},
    "paths": {"mcp": {"login": "required", "account": "credential"},
              "opencli": {"login": "unknown", "account": "browser"},
              "agent-reach": {"login": "unknown", "account": "browser", "note": "底层仍走 OpenCLI，与它算同一路径"}},
    "about": {"search": "工具返回无结果记为 NO_CONTENT，只有页面明确无匹配才算 empty",
              "read": _UNSIGNED},
    "notes": {"read": {**{via: "缺 xsec_token 签名时不可用" for via in STRUCTURED},
                       "host.browser": "分享链接只能靠浏览器取得", "host.vision": "图片中的文字只能靠视觉读取"}},
}


def describe_params(action):
    if action == "search":
        return {
            "query": {"required": True, "type": "string", "min_length": 1, "max_length": MAX_QUERY,
                      "means": "单行关键词，不含链接、联系方式或账号提及"},
            "sort": {"required": False, "type": "string", "default": SORTS[0], "choices": list(SORTS)},
            "limit": {"required": False, "type": "integer", "default": DEFAULT_LIMIT, "min": 1,
                      "max": MAX_ITEMS["search"],
                      "means": "OpenCLI 和 Agent Reach 读取的笔记卡片数。MCP 搜索不接受数量"}}
    return {
        "url": {"required": True, "type": "string", "means": _UNSIGNED},
        "need": {"required": False, "type": "array", "choices": list(PARTS["read"]),
                 "default": list(PARTS["read"]), "means": "只补缺失的部分"},
        "comment_limit": {"required": False, "type": "integer", "default": DEFAULT_LIMIT,
                          "min": 1, "max": MAX_COMMENT_LIMIT, "means": "读取作者回复时加载的评论条数上限"}}


def path_parts(action):
    """Paths in priority order with the parts each may read. User material may cover every part."""
    order = dict.fromkeys(via for part in PARTS[action] for via in PREFERENCE[part])
    out = {via: [part for part in PARTS[action] if via in PREFERENCE[part]] for via in order}
    out["manual"] = list(PARTS[action])
    return out
