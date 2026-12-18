"""Deterministic rental decisions. No network, workspace or model access."""

from collections import defaultdict
from datetime import date
import re
import unicodedata

from core.receipts import fingerprint
from sources.xiaohongshu.xhs_source import note_id, parse_time, sensitive_reason


DEFAULT = "大冲新城花园"
GROUPS = ("优先询问", "待核", "租客引荐", "排除")
REFERRAL = "租客引荐"
SCOPE = {False: "只看业主本人自述可直签的线索，产权与签约方均未核实",
         True: "业主本人自述及用户明确接受的租客引荐，产权与签约方均未核实"}
ENUMS = {"status": ("offer", "gone", "wanted", "other"),
         "role": ("owner", "tenant", "relative", "broker", "operator"),
         "contract": ("owner", "operator", "takeover"),
         "payee": ("owner", "operator", "broker", "tenant", "other")}
FACTS = (*ENUMS, "rent", "fees", "available", "layout", "community")
SCOPES = ("card", "detail", "body", "author_reply", "image")


def short_text(value, label):
    """Persist short paraphrases only. The caller still has to remove personal details."""
    if value is None:
        return ""
    limit = 140 if label == "evidence" else 100
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{label} 只接受 {limit} 字以内的脱敏事实")
    s = unicodedata.normalize("NFKC", value)
    if (sensitive_reason(s) or any(unicodedata.category(c).startswith("C") for c in s)
            or re.search(r"(?i)@|微信|加微|微[信号]|vx[:号 ]|weixin|wechat|authorization|"
                         r"手机号|联系方式|门牌|身份证|\d+(栋|幢|座|单元)\s*\d+|\d{3,}[室房号]", s)):
        raise ValueError(label + " 包含敏感信息，请先脱敏")
    return value.strip()


def iso_day(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("日期格式应为 YYYY-MM-DD")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError("日期不存在") from None


def normalize(item):
    if not isinstance(item, dict) or not isinstance(item.get("url"), str):
        raise ValueError("缺少笔记 URL")
    if set(item) - set(FACTS) - {"url", "scope", "date", "detail", "evidence", "observed_at",
                                "related", "episode", "caution", "currency", "period", "correction"}:
        raise ValueError("包含不支持的事实字段")
    if item.get("currency", "CNY") != "CNY" or item.get("period", "month") != "month":
        raise ValueError("请仅填写已核对的人民币月租与每月固定费")
    row = {"id": note_id(item["url"])}
    # The legacy flag proves the page was opened, not which part made the claim.
    scope = item.get("scope", "detail" if item.get("detail") else "card")
    if scope not in SCOPES:
        raise ValueError("无法识别证据位置")
    row["scope"] = scope
    row["detail"] = scope != "card"
    if item.get("detail", row["detail"]) is not row["detail"]:
        raise ValueError("detail 必须为布尔值且与 scope 一致")
    for field in ("caution", "correction"):
        row[field] = item.get(field, False)
        if not isinstance(row[field], bool):
            raise ValueError(field + " 必须为布尔值")
    row["related"] = item.get("related", "")
    if not isinstance(row["related"], str) or not re.fullmatch(r"(?:[A-Z][0-9]{0,3})?", row["related"]):
        raise ValueError("用 A1、B2 等临时编号表示疑似重复")
    for key, options in ENUMS.items():
        value = item.get(key)
        if value is None or value == "":
            value = "unknown"
        if value not in options + ("unknown",):
            raise ValueError("无法识别字段 " + key)
        row[key] = value
    for key in ("evidence", "community", "layout"):
        row[key] = short_text(item.get(key), key)
    if row["correction"] and (not row["detail"] or not item.get("date") or not row["evidence"]):
        raise ValueError("明确更正需要带日期的详情证据")
    for key in ("rent", "fees"):
        value = item.get(key)
        if value is not None and (type(value) is not int or value < (1 if key == "rent" else 0)):
            raise ValueError(key + " 应为人民币整数或 null")
        row[key] = value
    for field in ("date", "available", "episode"):
        row[field] = iso_day(item.get(field))
    row["observed_at"] = item.get("observed_at")
    if row["observed_at"] is not None:
        row["observed_at"] = parse_time(row["observed_at"]).isoformat()
    return row


def classify(row, *, community, today, budget=None, layout=None, move_in=None, days=30,
             referrals=False):
    """Owner-only by default. Tenant referrals are an explicit opt-in, never a fallback."""
    reasons, unknowns = [], []
    if row["community"] and row["community"] != community:
        reasons.append("其他小区")
    if row["status"] in ("gone", "wanted", "other"):
        reasons.append({"gone": "已租出", "wanted": "求租", "other": "非放租"}[row["status"]])
    if row["role"] in ("operator", "broker") or row["contract"] == "operator":
        reasons.append("经纪或运营方参与")
    if row["contract"] == "takeover":
        reasons.append("需承接旧约")
    if row["role"] == "tenant" and not referrals:
        reasons.append("租客转租或引荐，默认只看业主本人")
    elif row["role"] == "tenant" and row["contract"] != "owner":
        reasons.append("未说明可与业主重签")
    if row["payee"] in ("broker", "operator"):
        reasons.append("经纪或运营方收款")
    if budget is not None:
        if row["rent"] is not None and row["rent"] + (row["fees"] or 0) > budget:
            reasons.append("已知费用超预算")
        elif row["rent"] is None or row["fees"] is None:
            unknowns.append("月总费用待核")
    if layout:
        if not row["layout"]:
            unknowns.append("户型待核")
        elif row["layout"] != layout:
            reasons.append("户型不符")
    if move_in:
        if not row["available"]:
            unknowns.append("入住日待核")
        elif date.fromisoformat(row["available"]) > move_in:
            reasons.append("入住太晚")
    if reasons:
        return "排除", reasons
    if row.get("conflicts"):
        return "待核", row["conflicts"]
    if not row["detail"]:
        unknowns.append("只读到卡片")
    if not row["community"]:
        unknowns.append("具体小区待核")
    if row["status"] != "offer":
        unknowns.append("出租意向不明")
    if not row.get("role_evidence", row["evidence"]) or row["role"] in ("unknown", "relative"):
        unknowns.append("需确认发帖人与产权人的关系")
    if row["role"] == "owner" and re.fullmatch(r"(?:业主直租|房东直租|跟原房东签|免佣|中介勿扰|直租|[，、 。])+",
                                                row.get("role_evidence", row["evidence"])):
        unknowns.append("直租标签不等于业主本人自述")
    if row["caution"]:
        unknowns.append("存在相反信号，需额外核对")
    as_of = row.get("status_date", row["date"])
    if not as_of or not 0 <= (today - date.fromisoformat(as_of)).days <= days:
        unknowns.append("日期不明或不在近期范围内")
    if unknowns:
        return "待核", unknowns
    if row["role"] == "tenant":
        return REFERRAL, ["租客称可与业主另签，需业主确认"]
    return "优先询问", ["本人自述，尚未核实产权、是否仍在租及实际签约方"]


def _resolve(rows, today):
    """A body is a snapshot. Dated author replies/corrections amend only fields they state."""
    details = [r for r in rows if r["detail"]]
    pool = details or rows
    dated = [r for r in pool if r["date"] and r["date"] <= today.isoformat()]
    # An undated or future claim cannot establish a newer version.
    latest = max((r["date"] for r in dated), default=None)
    candidates = [r for r in dated if r["date"] == latest] if dated else pool
    corrections = [r for r in candidates if r["correction"]]
    gone = [r for r in candidates if r["status"] == "gone"]
    chosen = ([r for r in corrections if r["status"] in ("offer", "gone")]
              or gone or corrections or candidates)
    chosen = [r for r in chosen if r["status"] == "gone"] or chosen
    row = max(chosen, key=lambda r: (bool(r["evidence"]), fingerprint(r))).copy()
    row["conflicts"] = []
    row["sources"] = {}
    cutoff = max((r["date"] for r in dated if r["scope"] in ("body", "detail") and not r["correction"]),
                 default="")
    active = [r for r in dated if r["date"] >= cutoff] if dated else pool
    undated = [r for r in pool if not r["date"] or r["date"] > today.isoformat()] if dated else []
    for key in FACTS:
        # An author reply may update price alone. A new complete body replaces the old one.
        relevant = [r for r in active if r[key] not in (None, "", "unknown")]
        if not relevant:
            continue
        recent = max(r["date"] or "" for r in relevant) if dated else ""
        same = [r for r in relevant if not dated or r["date"] == recent]
        same = [r for r in same if r["correction"]] or same
        if key == "status" and row["status"] == "gone":
            same = [r for r in chosen if r["status"] == "gone"]
        competing = [r for r in undated if r[key] not in (None, "", "unknown")]
        if len({r[key] for r in same + competing}) > 1:
            row["conflicts"].append(key + " 有冲突，需核对原帖更正")
            row[key] = "unknown" if key in ENUMS else None
            continue
        source = max(same, key=fingerprint)
        row[key] = source[key]
        row["sources"][key] = fingerprint(source)
        if key == "status":
            row["status_date"] = source["date"]
        if key == "role":
            row["role_evidence"] = source["evidence"]
    if row["status"] == "offer" and any(r["status"] == "gone" and r["date"] < latest for r in dated):
        row["conflicts"].append("撤回后再次放租，需确认新招租期")
    if details and any(not r["detail"] and r["status"] == "gone" and
                       (not r["date"] or not latest or r["date"] >= latest) for r in rows):
        row["conflicts"].append("卡片显示已租，需复查详情")
    row["caution"] = any(r["caution"] for r in active)
    return row


def summarize(rows, *, today, **criteria):
    """Return one decision per note for its latest confirmed letting period."""
    notes = defaultdict(list)
    for row in rows:
        notes[row["id"]].append(row)
    out = {}
    for ident, all_rows in sorted(notes.items()):
        episode = max((r["episode"] or "" for r in all_rows)) or None
        current = [r for r in all_rows if r["episode"] == episode]
        row = _resolve(current, today)
        group, reasons = classify(row, today=today, **criteria)
        total = row["rent"] + row["fees"] if row["rent"] is not None and row["fees"] is not None else None
        out[ident] = {**{k: row[k] for k in (*FACTS, "date", "episode", "scope", "evidence", "sources")},
                      "path": "/explore/" + ident, "group": group, "reasons": reasons, "monthly_total": total}
    return out


def report(rows, **criteria):
    decisions = summarize(rows, **criteria)
    referrals = criteria.get("referrals", False)
    groups = {name: [] for name in GROUPS if referrals or name != REFERRAL}
    for row in sorted(decisions.values(), key=lambda r: r["date"] or "", reverse=True):
        groups[row["group"]].append(row)
    related = defaultdict(set)
    for r in rows:
        if r["related"]:
            related[r["related"]].add("/explore/" + r["id"])
    return {"schema": "rent-rank/1", "范围": SCOPE[referrals], "输入数": len(rows),
            "去重笔记数": len(decisions),
            "已读详情数": len({r["id"] for r in rows if r["detail"]}), "分组": groups,
            "疑似重复，分帖核对": [sorted(paths) for _, paths in sorted(related.items()) if len(paths) > 1],
            "观察": {fingerprint(r): r for r in sorted(rows, key=fingerprint)}}
