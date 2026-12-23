"""Offline, synthetic tests for the macro skill. No real data or user folder required."""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/macro-analysis/scripts"))
import macro
import models
import report
import storage
from sources.macro import safe, web
del sys.path[0]

NOW = datetime(2026, 12, 23, 12, tzinfo=macro.ZONE)
URL = "https://www.mof.gov.cn/data/"
FEED = "mof_fiscal"
SPEC = {"freq": "M", "history": 2, "fields": {"fiscal_revenue": ("收入", "亿元", "fiscal")}}


def release(p, value):
    return {"period": p, "published": {"2026-10": "2026-11-12", "2026-11": "2026-12-14",
                                      "2027-11": "2027-12-14"}[p],
            "url": URL, "values": {"fiscal_revenue": value}}


class Local(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.db = storage.connect(self.folder)
        self.addCleanup(self.db.close)

    def update(self, reader, now=NOW, force=False):
        return storage.update(self.db, {FEED: dict(SPEC, fetch=reader)}, now, web.Client(), force)

    def test_gap_repair_repeat_and_revision(self):
        get = Mock(return_value=[release("2026-11", 6), release("2026-10", 1)])
        self.assertEqual(self.update(get)["new"], 2)
        self.assertEqual(self.update(get)["checked"], [])
        get.assert_called_once()
        self.db.execute("DELETE FROM releases WHERE period='2026-10'")
        get.return_value = [release("2026-10", 3)]
        self.assertEqual(self.update(get)["new"], 1)
        self.assertEqual(get.call_args.args[1:3], (date(2026, 10, 31),) * 2)
        get.return_value = [release("2026-11", 7), release("2026-10", 3)]
        self.assertEqual(self.update(get, NOW + timedelta(days=1), True)["revised"], 1)
        old = storage.snapshot(self.db, NOW.date())
        self.assertEqual(old[FEED]["2026-11"]["values"]["fiscal_revenue"], 6)
        self.assertEqual(storage.snapshot(self.db)[FEED]["2026-11"]["values"]["fiscal_revenue"], 7)
        self.assertFalse(storage.snapshot(self.db, date(2026, 12, 22)))
        self.assertEqual(self.update(get, NOW + timedelta(days=2), True)["revised"], 0)

    def test_partial_failure_keeps_new_and_retries_only_failed(self):
        def broken(*args):
            yield release("2026-11", 123)
            raise ValueError("older format")
        result = self.update(broken)
        self.assertEqual(result["new"], 1)
        self.assertIn(FEED, result["errors"])
        self.assertEqual(list(storage.snapshot(self.db)[FEED]), ["2026-11"])
        get = Mock(return_value=[release("2026-10", 114)])
        self.assertEqual(self.update(get)["checked"], [])
        self.assertEqual(self.update(get, NOW + timedelta(hours=2))["errors"], {})
        self.assertEqual(get.call_args.args[1:3], (date(2026, 10, 31),) * 2)

    def test_corrupt_release_does_not_replace_known(self):
        self.update(Mock(return_value=[release("2026-11", 11)]))
        for bad in (float("inf"), True, None, "133"):
            result = self.update(Mock(return_value=[release("2026-11", bad)]), force=True)
            self.assertIn(FEED, result["errors"])
        self.assertEqual(storage.snapshot(self.db)[FEED]["2026-11"]["values"]["fiscal_revenue"], 11)

    def test_missing_field_and_comparison(self):
        rows = {"2025-11": {"values": {"land_revenue": 120}}, "2026-11": {"values": {"tax_revenue": 100}}}
        self.assertEqual(list(report.synthesis({FEED: rows, "nbs_month": rows})), [])
        self.assertIsNone(report.change(rows, "tax_revenue", "2026-11"))

    def test_quote_gap_audit_and_no_weekend_request(self):
        spec = safe.FEEDS["safe_fx"]
        group = dict(storage.periods(spec, NOW))
        self.assertNotIn("2026-12-19", group)
        gap = "2026-12-16"
        known = {k: {"values": {"usd_cny": 7, "hkd_cny": .9}} for k in group if k != gap}
        self.db.executemany("INSERT INTO checks VALUES (?,?,?,?)",
                            (("safe_fx", k, NOW.isoformat(), k in known) for k in group))
        self.assertFalse(storage.due_ranges(self.db, "safe_fx", spec, known, NOW))
        later = NOW + timedelta(days=15)
        due = storage.due_ranges(self.db, "safe_fx", spec, known, later)
        self.assertIn(gap, {k for g in due for k in g})
        self.assertNotIn("2026-12-15", {k for g in due for k in g})
        self.assertNotIn("2026-12-23", dict(storage.periods(spec, NOW.replace(hour=8))))

    def test_recheck_recent_revisions_only(self):
        spec = dict(SPEC, history=12)
        known = {k: {"values": {"fiscal_revenue": 1}} for k, _ in storage.periods(spec, NOW)}
        self.db.executemany("INSERT INTO checks VALUES(?,?,?,1)",
                            ((FEED, k, (NOW - timedelta(days=45)).isoformat()) for k in known))
        due = storage.due_ranges(self.db, FEED, spec, known, NOW)
        self.assertEqual(list(due[0]), ["2026-09", "2026-10", "2026-11"])

    def test_forecast_version_and_known_outcomes(self):
        for hour, value in ((10, 100), (12, 103)):
            series = {"fiscal_revenue": {"2025-11":100, "2026-11":value}}
            models.store_baselines(self.db, series, NOW.replace(hour=hour).isoformat())
        self.assertEqual(len(models.backtest(self.db, "2026-12-23")), 2)
        self.assertFalse(models.backtest(self.db, "2026-12-22"))
        self.update(Mock(return_value=[release("2027-11", 105)]), NOW.replace(year=2027))
        score = models.backtest(self.db, "2027-12-23")[0]
        self.assertEqual(score["actual"], 105)
        self.assertAlmostEqual(score["estimate"], 106.09)
        self.assertAlmostEqual(score["error"], 1.09)

    def test_report_reuse_and_offline_no_network(self):
        get = Mock(return_value=[release("2026-10", 1), release("2026-11", 2)])
        args = macro.parse(["run", "--data-dir", str(self.folder)])
        with patch.object(macro, "FEEDS", {FEED: dict(SPEC, fetch=get)}):
            fresh = macro.execute(args, NOW)
            self.assertFalse(fresh["report"]["reused"])
            repeat = macro.execute(args, NOW)
            self.assertTrue(repeat["report"]["reused"])
            get.assert_called_once()
            self.assertEqual(len(list((self.folder / "reports").iterdir())), 1)
            get.side_effect = AssertionError("offline access")
            args.offline = True
            self.assertEqual(macro.execute(args, NOW + timedelta(days=90))["requests"], 0)
            before = (self.folder / "latest.md").read_bytes()
            args.as_of = date(2026, 12, 20)
            self.assertEqual(macro.execute(args, NOW)["observations"], 0)
            self.assertEqual((self.folder / "latest.md").read_bytes(), before)

    def test_catalog_cli_from_another_directory_is_read_only(self):
        target = self.folder / "missing"
        command = [sys.executable, "-B", str(ROOT / "agent.py"), "skill", "macro-analysis"]
        result = subprocess.run(command + ["status", "--data-dir", str(target)], cwd=self.folder, check=True,
                                capture_output=True, text=True)
        self.assertEqual(json.loads(result.stdout)["observations"], 0)
        self.assertFalse(target.exists())


class Fx(unittest.TestCase):
    def test_safe_column_order_and_scale(self):
        html = '''<table id="InfoTable"><tr><th>日期</th><th>港元</th><th>美元</th></tr>
        <tr><td>2026-11-09</td><td>90</td><td>702</td></tr></table>'''
        d = date(2026, 11, 9)
        get = Mock(return_value=html)
        self.assertEqual(safe.fetch("safe_fx", d, d, get)[0]["values"], {"usd_cny": 7.02, "hkd_cny": .9})
        self.assertEqual(get.call_args.kwargs["data"]["startDate"], d.isoformat())
        with self.assertRaises(ValueError):
            safe.fetch("safe_fx", d, d, Mock(return_value="captcha"))
        self.assertEqual(safe.fetch("safe_fx", d, d, Mock(return_value="没有查询到符合条件的数据")), [])

    def test_gains_and_breakeven(self):
        result = models.fx_return([7, 8], 7, 3, 1, .5, 10000)
        self.assertAlmostEqual(result["entry"], 2 / (1/7 + 1/8))
        self.assertAlmostEqual(result["pnl_cny"], (5000/7 + 5000/8)*7*1.03*.995 - 10000)
        zero = models.fx_return([7, 8], result["break_even"], 3, 1, .5, 10000)
        self.assertAlmostEqual(zero["vs_domestic_cny"], 0)
        self.assertAlmostEqual(zero["required_foreign"], 3)
        for entry in (0, -5, float("inf")):
            with self.assertRaises(ValueError):
                models.fx_return([entry], 7, 3, 1, .5, 10000)

    def test_quote_anniversary_never_uses_future_or_stale_base(self):
        result = models.fx_stats({"2025-01-01": 5, "2026-11-30": 7, "2026-12-02": 8, "2026-12-08": 7.7})
        self.assertAlmostEqual(result["changes"]["7日"], 10)
        self.assertNotIn("1年", result["changes"])
        self.assertFalse(result["ranks"])

    def test_public_source_boundary(self):
        for url in ("file:///tmp", "https://x.gov.cn.example.org/data", "https://example.org"):
            with self.assertRaises(ValueError):
                web.official(url)
