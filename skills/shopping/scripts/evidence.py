"""Turn source receipts into editable drafts. Never infer a purchase decision from a card."""

from core.adapters import get_adapter
from core.catalog import read_catalog
from core.platforms import timestamp
from core.receipts import checked_results
from comparison import MARKETS, WHOLESALE, product_key, text


def prepare(results):
    allowed = read_catalog()["skills"]["shopping"]["sources"]
    validators = {}
    results = list(results)
    for raw in results:
        source = raw.get("source") if isinstance(raw, dict) else None
        if source in allowed and source not in validators:
            adapter = get_adapter(source)
            validators[source] = (adapter.validate_result, adapter.blocked)
    drafts, coverage, reading, samples = {}, [], [], []
    for r in checked_results(results, validators):
        src = r["source"]
        coverage.append({k: r[k] for k in ("source", "action", "status", "via", "missing", "error")})
        if src == "xiaohongshu":
            from sources.xiaohongshu import xhs_source
            # Keep the association even when several reads target the same note.
            coverage[-1].update({k: r[k] for k in (*xhs_source.PART_FIELDS, "attempts") if k in r})
            coverage[-1]["reading_refs"] = list(range(len(reading), len(reading) + len(r["items"])))
        coverage[-1].update(r.get("coverage", {}))
        if r["action"] not in ("search", "cart"):
            coverage[-1]["target"] = r["input"].get("target") or r["input"].get("key")
        for item in r["items"]:
            if r["action"] == "cart":
                # No stable product key. Keep these candidates out of offers and price history.
                reading.append(dict(item, source=src, observed_at=r["observed_at"]))
                continue
            if src not in MARKETS:
                # Summaries stay separate from originals. No automatic attribution to a SKU.
                entry = {k: item[k] for k in ("scope", "title", "excerpt", "key", "url", "date", "source_time",
                                              "part", "depth", "origin", "cites", "clipped", "quote_omitted")
                         if item.get(k) is not None}
                entry.update(source=src, observed_at=item.get("observed_at", r.get("observed_at")))
                reading.append(entry)
                continue
            row = dict(item, source=src, observed_at=timestamp(r["observed_at"]))
            key = product_key(row)
            if row["scope"] == "review":
                if row.get("excerpt"):
                    samples.append({"key": key, "variant": row.get("variant"), "date": row.get("date"),
                                    "excerpt": text(row["excerpt"], 180), "observed_at": row["observed_at"]})
                continue
            draft = {k: row[k] for k in ("source", "item_id", "sku_id", "scope", "title", "variant", "price",
                                        "specs", "observed_at", "stock", "excerpt", "shop", "location",
                                        "price_note", "estimate", "estimate_note", "saleable", "mode", "group_price",
                                        "unit", "moq", "tiers") if k in row}
            if (row.get("url") or "").startswith("https://detail.tmall.com/"):
                draft["site"] = "tmall"
            condition = row.get("condition")
            if condition not in ("new", "used", "refurbished", "unknown", None):
                draft["condition_note"] = condition
                condition = None
            draft.update(condition=condition or "unknown", price_verified=False, shipping=None,
                         match=None, material=None, reviews=[], conditions=[], available=None)
            if src == WHOLESALE:
                # A card or page price is per unit. The host fills the order size and other charges.
                draft.update(unit=draft.get("unit"), moq=draft.get("moq"), quantity=None, tax=None)
            if row.get("shipping"):
                draft["delivery"] = row["shipping"]
            if row.get("mode") == "group":
                draft["conditions"].append("group_buy")
            if "券" in (row.get("price_note") or ""):
                draft["conditions"].append("coupon")
            if row.get("status"):
                draft["status"] = row["status"]
            if (row.get("stock") in (0, "0", False) or row.get("saleable") is False
                    or row.get("status") in ("已售", "已售出", "已下架", "已卖出", "sold", "sold_out")):
                draft["available"] = False
            elif row.get("saleable") is True and row.get("stock"):
                draft["available"] = True
            old = drafts.get(key)
            if old:
                # A later search card never replaces a detail, or a selected SKU.
                order = lambda d: (("card", "detail", "sku").index(d["scope"]), d["observed_at"])
                if order(draft) == order(old) and draft.get("price") != old.get("price"):
                    raise ValueError("同一时刻价格有冲突，请核实后再比价")
                if order(old) >= order(draft):
                    continue
            drafts[key] = draft
    return {"schema": "shopping-batch/1", "offers": [drafts[k] for k in sorted(drafts)],
            "coverage": coverage, "samples": samples, "reading": reading}
