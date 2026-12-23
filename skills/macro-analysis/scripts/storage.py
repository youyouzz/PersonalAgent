"""One row per distinct release version. Check dates never replace publication dates."""
from calendar import monthrange
from datetime import date, datetime, timedelta
import json
import math
from http.client import HTTPException
import sqlite3

from sources.macro.web import official

SCHEMA = """
CREATE TABLE IF NOT EXISTS releases (
 id INTEGER PRIMARY KEY, feed TEXT, period TEXT, published TEXT, seen TEXT,
 url TEXT, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS releases_by_period ON releases(feed, period, id);
CREATE TABLE IF NOT EXISTS checks (
 feed TEXT, period TEXT, checked TEXT, found INTEGER,
 PRIMARY KEY(feed, period)
);
CREATE TABLE IF NOT EXISTS failures (feed TEXT PRIMARY KEY, checked TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS cache (name TEXT PRIMARY KEY, signature TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS forecasts (
 metric TEXT, target TEXT, made TEXT, basis TEXT, estimate REAL, method TEXT,
 PRIMARY KEY(metric, target, made, method)
);
"""


def connect(folder, *, readonly=False):
    path = folder / "macro.sqlite3"
    if readonly and path.is_file():
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    else:
        if not readonly:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        conn = sqlite3.connect(":memory:" if readonly else path)
        conn.executescript(SCHEMA)
    conn.row_factory = sqlite3.Row
    return conn


def snapshot(db, cutoff=None):
    """A past run may only see versions actually captured by that day."""
    out = {}
    until = (cutoff or date.max).isoformat()
    sql = """SELECT * FROM releases WHERE id IN (
               SELECT max(id) FROM releases WHERE published<=? AND substr(seen,1,10)<=?
               GROUP BY feed,period) ORDER BY period"""
    for row in db.execute(sql, (until, until)):
        entry = dict(row)
        entry["values"] = json.loads(entry.pop("payload"))
        out.setdefault(row["feed"], {})[row["period"]] = entry
    return out


def month_end(year, month):
    return date(year, month, monthrange(year, month)[1])


def periods(spec, now):
    """Calendar of candidate observation periods, excluding not-yet-completed periods."""
    freq = spec["freq"]
    today = now.date()
    if freq == "D":
        end = today if (now.hour, now.minute) >= (9, 30) else today - timedelta(days=1)
        start = today.replace(year=today.year - 10, day=min(today.day, 28)) - timedelta(days=8)
        for i in range((end - start).days + 1):
            d = start + timedelta(days=i)
            if d.weekday() < 5:
                yield d.isoformat(), d
        return
    months = {"Y": 12, "Q": 3, "M": 1}[freq]
    count = spec.get("history", {"Y": 6, "Q": 9, "M": 15}[freq])
    if freq == "Y" and "retain_from" in spec:
        count = max(count, today.year - spec["retain_from"])
    idx = ((today.year * 12 + today.month - 1) // months) * months
    for i in range(count - 1, -1, -1):
        y, mo = divmod(idx - months * i - 1, 12)
        m = mo + 1
        if m in spec.get("skip_months", ()):
            continue
        d = month_end(y, m)
        label = {"Y": str(y), "Q": f"{y}-Q{m // 3}", "M": f"{y}-{m:02}"}[freq]
        yield label, d


def missing_fields(spec, label, values):
    expected = set(spec["fields"])
    if label:
        expected.difference_update(spec.get("optional", {}).get(label[-2:], ()))
    return sorted(expected - values.keys())


def due_ranges(db, feed, spec, known, now, force=False):
    """Group adjacent holes. A market holiday is not proof of a missing quotation."""
    checks = {r["period"]: r for r in db.execute("SELECT * FROM checks WHERE feed=?", (feed,))}
    freq = spec["freq"]
    candidates = list(periods(spec, now))
    groups = []
    group = {}
    # Revisit a small correction window, plus at most one unconfirmed old quote
    # gap per day. A second run on the same day must not work down the queue.
    prior_checks = [r["checked"] for r in checks.values()]
    audit_day = not prior_checks or max(prior_checks)[:10] < now.date().isoformat()
    recent_known = set(sorted(known)[-({"D": 5, "M": 3, "Q": 2, "Y": 2}[freq]):])
    retry_day = None
    if freq == "D" and audit_day and not force:
        gaps = [(checks[p]["checked"], p) for p, _ in candidates if p in checks and not checks[p]["found"]
                and (now.date() - date.fromisoformat(checks[p]["checked"][:10])).days >= 14]
        if gaps:
            oldest = min(gaps)[0]
            retry_day = max(p for stamp, p in gaps if stamp == oldest)
    for label, day in candidates:
        rec = checks.get(label)
        age = (now.date() - day).days
        due = force or rec is None
        if not force and not rec and age < spec.get("lag", 0):
            due = False
        if rec and not force:
            last = datetime.fromisoformat(rec["checked"])
            elapsed = (now.date() - last.date()).days
            if rec["found"]:
                # Recheck a recent release occasionally, never re-download the whole series.
                due = (label not in known or (label in recent_known and elapsed >= 30)
                       or (elapsed >= 7 and label in recent_known
                           and bool(missing_fields(spec, label, known[label]["values"]))))
            elif freq == "D":
                due = label == retry_day or (age <= 3 and now - last >= timedelta(hours=4))
            else:
                recent = age < {"Y": 130, "Q": 60, "M": 45}[freq]
                due = elapsed >= (1 if recent else 30)
        if due:
            group[label] = day
        elif group:
            groups.append(group)
            group = {}
    if group:
        groups.append(group)
    return groups[::-1]


def apply(db, feed, spec, group, records, known, now):
    """Validate the whole range before marking any part checked. Never erase an older field."""
    entries = {}
    for rec in records:
        period = rec["period"]
        if period not in group:
            raise ValueError(f"{feed} 期别超出查询范围 {period}")
        pub = date.fromisoformat(rec["published"])
        if not group[period] <= pub <= now.date():
            raise ValueError(f"{feed} 发布日期与期别不符 {period}")
        official(rec["url"])
        values = rec["values"]
        if not values or values.keys() - spec["fields"].keys():
            raise ValueError(f"{feed} 指标定义不匹配")
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in values.values()):
            raise ValueError(f"{feed} 指标非有限数值")
        if period in entries and entries[period] != rec:
            raise ValueError(f"{feed} {period} 同期来源冲突")
        entries[period] = rec
    stamp = now.isoformat(timespec="seconds")
    new = revised = 0
    changes = []
    with db:
        for label in group:
            rec, old = entries.get(label), known.get(label)
            if rec:
                if old and (old["values"].keys() - rec["values"].keys() or rec["published"] < old["published"]):
                    raise ValueError(f"{feed} {label} 返回旧稿或字段缺失，保留原版本")
                if not old or old["values"] != rec["values"]:
                    changed = [key for key, v in rec["values"].items() if not old or v != old["values"].get(key)]
                    db.execute("INSERT INTO releases(feed,period,published,seen,url,payload) VALUES(?,?,?,?,?,?)",
                               (feed, label, rec["published"], stamp, rec["url"],
                                json.dumps(rec["values"], sort_keys=True, allow_nan=False)))
                    if old:
                        revised += len(changed)
                        changes.extend(f"{label} {key} {old['values'].get(key, '缺')} → {rec['values'][key]}"
                                       for key in changed)
                    else:
                        new += len(changed)
            db.execute("INSERT OR REPLACE INTO checks VALUES(?,?,?,?)", (feed, label, stamp, int(bool(old or rec))))
    return new, revised, changes


def update(db, feeds, now, get, force=False, retry=False):
    known = snapshot(db)
    result = {"new": 0, "revised": 0, "revisions": [], "checked": [], "skipped": [], "errors": {}}
    for feed, spec in feeds.items():
        failure = db.execute("SELECT * FROM failures WHERE feed=?", (feed,)).fetchone()
        if failure and not (force or retry) and now - datetime.fromisoformat(failure["checked"]) < timedelta(hours=1):
            result["errors"][feed] = failure["detail"]
            result["skipped"].append(feed)
            continue
        existing = known.get(feed, {})
        groups = due_ranges(db, feed, spec, existing, now, force)
        if not groups:
            if failure:
                result["errors"][feed] = failure["detail"]
            result["skipped"].append(feed)
            continue
        result["checked"].append(feed)
        def save(group, rows):
            n, r, changes = apply(db, feed, spec, group, rows, existing, now)
            result["new"] += n
            result["revised"] += r
            result["revisions"].extend(changes)

        problems = (OSError, ValueError, KeyError, IndexError, TypeError, ArithmeticError, RuntimeError, HTTPException)
        for group in groups:
            start, end = min(group.values()), max(group.values())
            rows = []
            try:
                try:
                    rows.extend(spec["fetch"](feed, start, end, get))
                except problems:
                    # A generator may have yielded recent releases before an older page
                    # failed. Only mark successfully parsed periods as checked.
                    if rows:
                        save({r["period"]: group[r["period"]] for r in rows}, rows)
                    raise
                save(group, rows)
            except problems as exc:
                detail = f"{type(exc).__name__} {str(exc)[:180]}"
                result["errors"][feed] = detail
                with db:
                    db.execute("INSERT OR REPLACE INTO failures VALUES(?,?,?)",
                               (feed, now.isoformat(timespec="seconds"), detail))
                break
        else:
            with db:
                db.execute("DELETE FROM failures WHERE feed=?", (feed,))
    result["requests"] = get.requests
    return result


def coverage(feeds, data, now, errors):
    report = {}
    for name, spec in feeds.items():
        rows = data.get(name, {})
        expected = dict(periods(spec, now))
        latest = max(rows, default=None)
        missing = sorted(expected.keys() - rows.keys())
        absent = missing_fields(spec, latest, rows[latest]["values"] if latest else {})
        item = dict(first=min(rows, default=None), latest=latest, periods=len(rows),
                    observations=sum(len(r["values"]) for r in rows.values()),
                    missing_fields=absent, error=errors.get(name))
        if spec["freq"] == "D":
            item["unquoted_weekdays"] = len(missing)
            item["unconfirmed_dates"] = missing
            item["missing"] = [p for p in missing if not latest or p > latest][-8:]
        else:
            item["missing"] = missing
        report[name] = item
    return report
