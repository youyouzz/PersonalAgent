"""Transparent baselines. Rates in input/output are percentages, levels use source units."""
from datetime import date, timedelta
from statistics import median
import math
import json


def fx_return(entries, exit_rate, foreign, domestic, cost, capital):
    """Equal RMB tranches. Returns are for the holding period, cost charged once."""
    if not entries or not all(math.isfinite(x) for x in [*entries, exit_rate, foreign, domestic, cost, capital]):
        raise ValueError("汇率和金额须为有限数字")
    if min(entries) <= 0 or exit_rate <= 0 or min(foreign, domestic) <= -100 or not 0 <= cost < 100 or capital <= 0:
        raise ValueError("价格和本金须为正，收益率须大于 -100%，成本在 [0,100) 内")
    entry = len(entries) / sum(1 / x for x in entries)
    multiplier = (1 + foreign / 100) * (1 - cost / 100)
    r = multiplier * exit_rate / entry - 1
    return dict(entry=entry, exit=exit_rate, cny_return=100 * r, pnl_cny=r * capital,
                vs_domestic_cny=(r - domestic / 100) * capital,
                break_even=entry * (1 + domestic / 100) / multiplier,
                required_foreign=100 * ((1 + domestic / 100) * entry / (exit_rate * (1 - cost / 100)) - 1))


def year_ago(d, years=1):
    try:
        return d.replace(year=d.year - years)
    except ValueError:  # leap day
        return d.replace(year=d.year - years, day=28)


def fx_stats(series):
    """Use the last quote on or before the anniversary. Skip stale reference points."""
    end = date.fromisoformat(max(series))
    current = series[end.isoformat()]
    out = {"period": end.isoformat(), "rate": current, "changes": {}, "ranks": {}}
    for label, ref in (("7日", end - timedelta(days=7)), ("30日", end - timedelta(days=30)),
                       ("90日", end - timedelta(days=90)), ("1年", year_ago(end))):
        base = max((p for p in series if p <= ref.isoformat()), default=None)
        if base and (ref - date.fromisoformat(base)).days <= 10:
            out["changes"][label] = 100 * (current / series[base] - 1)
    for n in (3, 5, 10):
        left = year_ago(end, n)
        sample = [v for p, v in series.items() if p >= left.isoformat()]
        if min(series) <= (left + timedelta(days=7)).isoformat() and len(sample) >= 200 * n:
            out["ranks"][n] = 100 * sum(v <= current for v in sample) / len(sample)
    return out


def growth(y, x):
    return 100 * (y / x - 1) if x > 0 else None


def forward(period, years=1):
    return str(int(period[:4]) + years) + period[4:]


def baselines(series):
    """Predict matching periods only. No mixing December totals with partial years."""
    for key in ("births", "income", "local_debt", "fiscal_revenue", "cpi_yoy", "gdp_yoy"):
        history = series.get(key)
        if not history:
            continue
        p = max(history)
        v = history[p]
        target = forward(p)
        if key in ("cpi_yoy", "gdp_yoy"):
            yield key, p, target, v, "同比增速不变"
            continue
        changes = []
        for i in range(3):
            x, y = forward(p, -i-1), forward(p, -i)
            if x not in history or y not in history or history[x] <= 0:
                break
            changes.append(history[y] / history[x])
        if changes:
            yield key, p, target, v * median(changes), f"近{len(changes)}次同期间增幅中位数"


def store_baselines(db, series, day):
    for key, p, target, estimate, method in baselines(series):
        if target[:4] < day[:4]:
            continue
        previous = db.execute("SELECT estimate,method FROM forecasts WHERE metric=? AND target=? "
                              "ORDER BY made DESC LIMIT 1", (key, target)).fetchone()
        if not previous or tuple(previous) != (estimate, method):
            db.execute("INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?,?,?)",
                       (key, target, day, p, estimate, method))


def backtest(db, until):
    """Compare against first releases, not subsequent revisions."""
    first = {}
    for r in db.execute("SELECT * FROM releases WHERE published<=? AND substr(seen,1,10)<=? ORDER BY id",
                        (until, until)):
        for k, v in json.loads(r["payload"]).items():
            first.setdefault((k, r["period"]), (r["published"], v))
    results = []
    for row in db.execute("SELECT * FROM forecasts WHERE substr(made,1,10)<=? ORDER BY made DESC,metric", (until,)):
        item = dict(row)
        outcome = first.get((row["metric"], row["target"]))
        if outcome and row["made"][:10] < outcome[0]:
            item.update(actual=outcome[1], error=row["estimate"] - outcome[1], published=outcome[0])
        results.append(item)
    return results
