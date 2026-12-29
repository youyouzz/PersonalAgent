"""Store criteria, observations and projections independently in one atomic task log.

The CLI and portable rent-export/1 format use run snapshots. Old on-disk snapshots are read
in place. Only an explicit update writes the separate records, under the existing store lock.
"""

from core.receipts import fingerprint
from tracking import DEFAULTS, EVENT, stored
from transfer import restore


def records(events):
    saved = None
    for event in events:
        if event["type"] != "run":
            yield event
            continue
        ref = {"schema": EVENT, "day": event["day"], "run": event["run"]}
        settings = stored(event["criteria"])
        if saved != settings:
            saved = settings
            yield dict(ref, type="criteria", criteria=saved)
        yield dict(ref, type="observations", criteria_ref=fingerprint(saved),
                   rows=event["rows"], coverage=event["coverage"])
        yield dict(ref, type="projection", rules=event["rules"], decisions=event["decisions"])


def snapshots(log):
    """Join only consecutive records of the same run, then verify every historical judgment."""
    events, saved, pending = [], None, None
    for entry in log:
        kind = entry["type"]
        if kind in ("feedback", "link", "run") and pending is None:
            if kind == "run":  # Pre-split local format.
                saved = entry["criteria"]
            events.append(entry)
            continue
        ref = {"schema": EVENT, "day": entry["day"], "run": entry["run"]}
        if kind == "criteria" and pending is None:
            saved = entry["criteria"]
            if not isinstance(saved, dict) or saved.keys() != DEFAULTS.keys():
                raise ValueError("筛选条件记录缺失或包含未知字段")
            expected = dict(ref, type=kind, criteria=saved)
            pending = ref
        elif kind == "observations" and saved is not None and pending in (None, ref):
            if entry.get("criteria_ref") != fingerprint(saved):
                raise ValueError("本轮引用的筛选条件缺失或不一致")
            expected = dict(ref, type=kind, criteria_ref=entry["criteria_ref"],
                            rows=entry["rows"], coverage=entry["coverage"])
            pending = dict(ref, type="run", criteria=saved, rows=entry["rows"], coverage=entry["coverage"])
        elif (kind == "projection" and pending and pending.get("type") == "run"
              and all(pending[k] == v for k, v in ref.items())):
            expected = dict(ref, type=kind, rules=entry["rules"], decisions=entry["decisions"])
            events.append(dict(pending, rules=entry["rules"], decisions=entry["decisions"]))
            pending = None
        else:
            raise ValueError("任务中的条件、观察和判断记录顺序不一致")
        if entry.keys() != expected.keys():
            raise ValueError("任务记录含未知字段")
    if pending is not None:
        raise ValueError("任务的最后一轮不完整")
    if events:
        restore({"schema": "rent-export/1", "events": events})
    return events
