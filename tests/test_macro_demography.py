"""Offline cohort projections from published totals and synthetic revisions."""
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/macro-analysis/scripts"))
import macro
import storage
from cohort_factors import VINTAGE
from demography import project
sys.path.pop(0)


def annual(**changes):
    values = dict(population=140489, population_16_59=85136, population_60_plus=32338,
                  population_65_plus=22365, births=792, birth_rate=5.63)
    return {"values": {**values, **changes}}


class Cohorts(unittest.TestCase):
    def test_age_totals_and_dependency_denominator(self):
        pop, (_, middle, _) = project({"2025": annual()})
        both = [m + f for m, f in zip(*pop)]
        self.assertAlmostEqual(sum(both), 140489)
        self.assertAlmostEqual(sum(both[12:]), 32338)
        self.assertAlmostEqual(sum(both[13:]), 22365)
        self.assertAlmostEqual(sum(both[3:13]), 96848)
        self.assertAlmostEqual(middle[0]["dependency"], 100 * 22365 / 96848)
        self.assertAlmostEqual(middle[0]["support"], 96848 / 22365)
        self.assertAlmostEqual(middle[0]["women"], sum(pop[1][5:7]))

    def test_reference_path_and_fertility_sensitivity(self):
        _, (low, middle, high) = project({"2025": annual()})
        self.assertEqual([p["year"] for p in middle], list(range(2025, 2051, 5)))
        self.assertEqual([round(p["births"]) for p in middle], [792, 706, 718, 745, 692, 539])
        self.assertAlmostEqual(middle[1]["rate"], 5.12, places=2)
        self.assertAlmostEqual(middle[-1]["share"], 32.3, places=1)
        self.assertEqual(round(middle[-1]["age80"]), 13538)
        for path, factor in ((low, .8), (high, 1.2)):
            self.assertEqual(path[0], middle[0])
            self.assertAlmostEqual(path[1]["births"], middle[1]["births"] * factor)
            self.assertAlmostEqual(path[-1]["age65"], middle[-1]["age65"])
        self.assertLess(low[-1]["total"], high[-1]["total"])
        self.assertGreater(low[-1]["share"], high[-1]["share"])

    def test_new_release_and_revision_reanchor_the_same_grid(self):
        rows = {"2025": annual(), "2026": annual(population=140000, population_16_59=84500,
                population_60_plus=33300, population_65_plus=22900, births=750, birth_rate=5.35)}
        pop, (_, path, _) = project(rows)
        self.assertEqual([p["year"] for p in path], [2026, 2030, 2035, 2040, 2045, 2050])
        self.assertAlmostEqual(sum(sum(r[3:12]) - r[3] / 5 for r in pop), 84500)
        self.assertAlmostEqual(path[0]["total"], 140000)
        self.assertEqual((path[0]["births"], path[0]["rate"]), (750, 5.35))
        rows["2026"]["values"]["births"] = 735
        _, (_, revised, _) = project(rows)
        self.assertLess(revised[1]["births"], path[1]["births"])

    def test_first_interval_includes_only_new_births_after_latest_release(self):
        rows = {str(y): annual() for y in range(2025, 2030)}
        _, (low, _, high) = project(rows)
        # 2029 到 2030 只剩一届新生儿。已知四届不得随情景变化或再次计入。
        self.assertAlmostEqual(high[1]["total"] - low[1]["total"],
                               (high[1]["births"] - low[1]["births"]) * .995)
        self.assertAlmostEqual(high[1]["women"], low[1]["women"])

    def test_no_backfilling_incomplete_or_out_of_range_inputs(self):
        incomplete = annual()
        del incomplete["values"]["population_65_plus"]
        for rows in ({"2024": annual()}, {"2026": annual()}, {"2025": annual(), "2027": annual()},
                     {"2025": incomplete}, {"2025": annual(population_65_plus=34000)}, {"2050": annual()}):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                project(rows)


class PopulationReport(unittest.TestCase):
    def test_keep_survey_year_for_fresh_store(self):
        periods = dict(storage.periods(macro.FEEDS["nbs_year"], datetime(2033, 12, 1)))
        self.assertEqual(list(periods), [str(year) for year in range(2025, 2033)])

    def test_offline_cache_historical_cutoff_and_revision(self):
        day = datetime.fromisoformat(VINTAGE).replace(tzinfo=macro.ZONE)
        before = day - timedelta(days=1)
        spec = macro.FEEDS["nbs_year"]
        group = {"2025": date(2025, 12, 31)}
        rec = dict(annual(), period="2025", published="2026-01-19", url="https://www.stats.gov.cn/")
        with TemporaryDirectory() as tmp, closing(storage.connect(Path(tmp))) as db, \
                patch("macro.web.Client", side_effect=AssertionError("offline access")):
            storage.apply(db, "nbs_year", spec, group, [rec], {}, before)
            args = macro.parse(["analysis", "--module", "population", "--data-dir", tmp])
            def run():
                result = macro.execute(args, day)["report"]
                return result, Path(result["path"]).read_text()

            fresh, text = run()
            self.assertEqual(fresh["recalculated"], ["nbs_year"])
            self.assertIn("5.12", text)
            self.assertTrue(run()[0]["reused"])
            args.as_of = before.date()
            self.assertNotIn("5.12", run()[1])
            args.as_of = None
            self.assertEqual(run()[1], text)
            rec["values"]["births"] = 720
            storage.apply(db, "nbs_year", spec, group, [rec], storage.snapshot(db)["nbs_year"], day)
            revised, text = run()
            self.assertFalse(revised["reused"])
            self.assertIn("**642**", text)
            self.assertEqual(db.execute("SELECT count(*) FROM forecasts").fetchone()[0], 0)
