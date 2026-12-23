"""Resolve public Wikidata entities and inspect one entity's statements."""

import re

from core import content
from core.coverage import DEFAULT_LIMIT
from core.mcp import Reader, failure, text_blocks
from core.web_search import contains_secret

ACTIONS = ("search", "statements")
VIA = "wikidata-mcp"
MAX_LIMIT = 25
SCOPE = {"search": "summary", "statements": "statement"}
EXTRA_PARAMS = {"lang": None, "property": None}
OPTIONAL_READERS = {VIA: Reader("https://wd-mcp.wmcloud.org/mcp/",
                                {"search_items", "get_statements", "get_statement_values"})}
EMPTY_PATHS = {(action, via) for action in ACTIONS for via in (VIA, "manual")}
DESCRIBE = {
    "example": {"search": {"query": "上海"}, "statements": {"target": "Q8686", "property": "P17"}},
    "paths": {VIA: {"login": "none", "account": "none", "note": "匿名只读，标签可能回退到其他语言"}},
    "about": {"search": "按名称或概念找实体候选。首条未必是目标实体。",
              "statements": "指定属性时返回各等级声明和部分限定、来源线索。概览省略外部标识、弃用声明、限定和出处。"},
}
_QID = r"Q[1-9][0-9]{0,9}"
_PID = r"P[1-9][0-9]{0,9}"
_WIKI = "https://www.wikidata.org/wiki/"
_RANKS = ("normal", "preferred", "deprecated")


def describe_params(action):
    out = {"lang": {"type": "string", "required": False, "default": "zh", "means": "标签语言，如 zh、en、ja"},
           "limit": {"type": "integer", "required": False, "default": DEFAULT_LIMIT, "min": 1,
                     "max": MAX_LIMIT, "means": "本地最多保留的候选或声明条数"}}
    if action == "search":
        out["query"] = {"type": "string", "required": True, "min_length": content.QUERY_LENGTH[0],
                        "max_length": content.QUERY_LENGTH[1], "means": "实体名称或概念，不含私人信息"}
    elif action == "statements":
        out["target"] = {"type": "string", "required": True, "means": "已核对的实体编号，如 Q8686"}
        out["property"] = {"type": "string", "required": False, "means": "属性编号，如 P17，省略查概览"}
    else:
        raise ValueError("未知的 Wikidata 动作")
    return out


def canonical_input(action, params):
    if not isinstance(params, dict) or params.keys() - describe_params(action).keys():
        raise ValueError("Wikidata 查询含不支持的参数")
    p = {"lang": "zh", "limit": DEFAULT_LIMIT, **params}
    if type(p["limit"]) is not int or not 1 <= p["limit"] <= MAX_LIMIT:
        raise ValueError(f"limit 须为 1 到 {MAX_LIMIT} 的整数")
    if not isinstance(p["lang"], str) or not re.fullmatch(r"[a-z]{2,3}(?:-[a-z]{2,4})?", p["lang"]):
        raise ValueError("lang 须为小写语言代码")
    if action == "search":
        if contains_secret(content.query(p.get("query"))):
            raise ValueError("搜索词不能包含凭据")
    else:
        for key, rule in (("target", _QID), ("property", _PID)):
            if key == "property" and key not in p:
                continue
            if not isinstance(p.get(key), str) or not re.fullmatch(rule, p[key]):
                raise ValueError(f"{key} 须为有效的 Wikidata 编号")
    return p


_params = canonical_input


def routes(action, params):
    p = canonical_input(action, params)
    if action == "search":
        tool, args = "search_items", {"query": p["query"]}
    elif "property" in p:
        tool, args = "get_statement_values", {"entity_id": p["target"], "property_id": p["property"]}
    else:
        tool, args = "get_statements", {"entity_id": p["target"], "include_external_ids": False}
    return [{"via": VIA, "tool": tool, "arguments": dict(args, lang=p["lang"])}]


def _clean(value, limit):
    text = content.clean(value, limit)
    return None if contains_secret(text) else text


def _item(qid, label, pid=None):
    key = qid + ("#" + pid if pid else "")
    return {"key": "wikidata:" + key, "url": _WIKI + key, "qid": qid,
            "title": _clean(label, content.MAX_TITLE), "scope": "statement" if pid else "summary"}


def _candidate(line):
    m = re.fullmatch(rf"({_QID}): (.+?) —(?: (.*))?", line)
    if m:
        qid, label, desc = m.groups()
        return dict(_item(qid, label), excerpt=_clean(desc, content.MAX_SUMMARY))


def _statement(block, p, missing):
    head, *lines = block.splitlines()
    m = re.fullmatch(rf"(.{{1,512}}?) \(({_QID})\): (.{{1,512}}?) \(({_PID})\): (.+)", head)
    if not m:
        return None
    label, qid, prop, pid, value = m.groups()
    if qid != p["target"] or pid != p.get("property", pid):
        return None
    # Keep a related item's identifier separately so long QIDs aren't masked as phone numbers.
    related = re.fullmatch(rf"(.+) \(({_QID})\)", value)
    row = dict(_item(qid, label, pid), property=pid, property_label=_clean(prop, content.MAX_TITLE),
               value=_clean(related[1] if related else value, content.MAX_EXCERPT))
    if not row["value"] or not row["property_label"]:
        return None
    if related:
        row["value_id"] = related[2]
    if "property" in p:
        row.update(rank=None, qualifiers=[], references=[])
        group = None
        for line in lines:
            line = line.strip()
            if not line:
                continue
            if line.startswith("Rank: ") and line[6:] in _RANKS:
                row["rank"] = line[6:]
            elif line == "Qualifier:":
                group = row["qualifiers"]
            elif re.fullmatch(r"Reference [0-9]+:", line):
                group = row["references"]
            elif group is not None and line.startswith("- ") and len(group) < 5:
                detail = _clean(line[2:], content.MAX_EXCERPT)
                if detail:
                    group.append(detail)
                else:
                    missing.add("details")
            else:
                missing.add("details")
    return row


def _gaps(item):
    if item["scope"] == "summary":
        return set() if item["excerpt"] else {"description"}
    return {name for name in ("rank", "references") if name in item and not item[name]}


def prepare_read(action, params, data, via):
    error = failure(data)
    if error:
        return {"error": error}
    p = canonical_input(action, params)
    text = "\n".join(text_blocks(data)).strip()
    if action == "search" and text == "No matching items found. Try another query.":
        return {"empty": True}
    if action == "statements":
        qid = p["target"]
        if text == f"Entity {qid} not found. Try finding correct IDs with search.":
            return {"error": "NOT_FOUND"}
        if ("property" in p and
                text == f"No statement found for {qid} with property {p['property']}. Check {qid}'s statements."):
            return {"empty": True}
    if text.startswith("Wikidata is currently unavailable."):
        return {"error": "TOOL_UNAVAILABLE"}
    if text.startswith("Unexpected server error"):
        return {"error": "TOOL_ERROR"}
    missing, items, seen, entity = set(), [], set(), {}
    for block in re.split(r"\n(?=\S)", text):
        if not block:
            continue
        # The overview begins with two entity annotations, not property statements.
        if action == "statements" and "property" not in p:
            meta = re.fullmatch(rf".+? \(({p['target']})\): (description|aliases): (.+)", block.rstrip())
            if meta:
                value = _clean(meta[3], content.MAX_SUMMARY)
                if value:
                    entity[meta[2]] = value
                continue
        item = _candidate(block.rstrip()) if action == "search" else _statement(block, p, missing)
        if not item or not item["title"]:
            missing.add("invalid_items")
            continue
        if action == "search" and item["qid"] in seen:
            continue
        if len(items) == p["limit"]:
            missing.add(action)
            break
        seen.add(item["qid"])
        missing.update(_gaps(item))
        items.append(item)
    return {"items": items, "missing": sorted(missing), "entity": entity}


def read_metadata(data):
    return {"entity": data["entity"]} if data.get("entity") else {}


def parse(action, params, data, via):
    return data["items"], data["missing"]


def validate_receipt(raw):
    p, action, missing = raw["input"], raw["action"], set(raw["missing"])
    coverage = raw.get("coverage")
    if not isinstance(coverage, dict) or coverage.get("limit") != p["limit"]:
        raise ValueError("Wikidata 回执缺少读取上限")
    if not missing <= {action, "description", "details", "invalid_items", "rank", "references"}:
        raise ValueError("未知的 Wikidata 缺项")
    if "entity" in raw:
        info = raw["entity"]
        if (action != "statements" or "property" in p or not raw["items"]
                or not isinstance(info, dict) or not info or info.keys() - {"description", "aliases"}
                or any(not x or _clean(x, content.MAX_SUMMARY) != x for x in info.values())):
            raise ValueError("无效的 Wikidata 实体说明")
    seen = set()
    for item in raw["items"]:
        qid, pid = item.get("qid"), item.get("property")
        if not isinstance(qid, str) or not re.fullmatch(_QID, qid) or not isinstance(item.get("title"), str):
            raise ValueError("Wikidata 回执缺少实体编号或名称")
        if action == "statements" and (qid != p["target"] or not isinstance(pid, str)
                                       or not re.fullmatch(_PID, pid) or pid != p.get("property", pid)):
            raise ValueError("Wikidata 声明的实体或属性与请求不符")
        expected = _item(qid, item["title"], pid if action == "statements" else None)
        if action == "search":
            if qid in seen:
                raise ValueError("重复的 Wikidata 候选")
            seen.add(qid)
            expected["excerpt"] = _clean(item.get("excerpt"), content.MAX_SUMMARY)
        else:
            expected.update(property=pid, property_label=_clean(item.get("property_label"), content.MAX_TITLE),
                            value=_clean(item.get("value"), content.MAX_EXCERPT))
            if not expected["value"] or not expected["property_label"]:
                raise ValueError("Wikidata 声明缺少属性名或值")
            if "value_id" in item and isinstance(item["value_id"], str) and re.fullmatch(_QID, item["value_id"]):
                expected["value_id"] = item["value_id"]
            if "property" in p:
                if item.get("rank") not in (*_RANKS, None):
                    raise ValueError("未知的 Wikidata 声明等级")
                expected["rank"] = item.get("rank")
                for field in ("qualifiers", "references"):
                    group = item.get(field)
                    if not isinstance(group, list) or len(group) > 5 or not all(group):
                        raise ValueError("Wikidata 声明详情不合法")
                    expected[field] = [_clean(x, content.MAX_EXCERPT) for x in group]
        if expected != item or not _gaps(expected) <= missing:
            raise ValueError("Wikidata 回执含未校验的内容或遗漏了缺项")
