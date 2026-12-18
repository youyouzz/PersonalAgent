"""Offline scenarios with fabricated note IDs. No live account or browser required."""

import sys
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


scripts = Path(__file__).resolve().parents[1] / "skills/xhs-rent/scripts"
sys.path[:0] = [str(scripts), str(scripts.parents[2])]
from search import DEFAULT, plan, rank
from sources.xiaohongshu.share import checked_link
del sys.path[:2]


TODAY = date(2026, 12, 18)
NOTE = "0" * 24
BASE = dict(url="/explore/" + NOTE, community=DEFAULT, detail=True, role="owner",
            status="offer", evidence="作者自称是业主", date="2026-12-16")


class SearchTest(unittest.TestCase):
    def groups(self, *items, **options):
        return rank(list(items), today=TODAY, community=DEFAULT, **options)["分组"]

    def test_keywords_can_include_special_characters(self):
        for item in plan("甲 & 乙"):
            url = urlsplit(item["url"])
            self.assertEqual(url.hostname, "www.xiaohongshu.com")
            self.assertEqual(parse_qs(url.query), {"keyword": [item["query"]]})

    def test_owner_needs_evidence_and_recent_detail(self):
        self.assertTrue(self.groups(BASE)["优先询问"])
        for changes in (dict(role="unknown", evidence="业主直租免佣"), dict(detail=False),
                        dict(date=None), dict(date="2026-11-10"), dict(date="2027-01-01"),
                        dict(evidence=""), dict(caution=True), dict(community=""),
                        dict(role="relative"), dict(status="unknown")):
            with self.subTest(changes=changes):
                self.assertTrue(self.groups({**BASE, **changes})["待核"])

    def test_rejects_nonmatching_contracts_and_places(self):
        for changes in (dict(community="大冲城市花园"), dict(role="broker"), dict(role="operator"),
                        dict(status="gone"), dict(status="wanted"), dict(status="other"),
                        dict(contract="operator"), dict(contract="takeover")):
            self.assertTrue(self.groups({**BASE, **changes})["排除"])

    def test_new_signature_is_different_from_taking_over_a_lease(self):
        tenant = {**BASE, "role": "tenant", "evidence": "转租，原房东直接重签"}
        self.assertTrue(self.groups({**tenant, "contract": "owner"})["租客引荐"])
        self.assertTrue(self.groups({**tenant, "contract": "takeover"})["排除"])
        self.assertTrue(self.groups(tenant)["排除"])

    def test_budget_uses_fixed_fees_and_does_not_impute_free_services(self):
        flat = {**BASE, "rent": 4900}
        self.assertTrue(self.groups(flat, budget=5000)["待核"])
        self.assertTrue(self.groups({**flat, "fees": 100}, budget=5000)["优先询问"])
        self.assertTrue(self.groups({**flat, "fees": 200}, budget=5000)["排除"])
        self.assertTrue(self.groups(flat, budget=4800)["排除"])

    def test_criteria_are_optional(self):
        flat = {**BASE, "available": "2027-01-01", "layout": "一房"}
        self.assertTrue(self.groups(flat, layout="两房")["排除"])
        self.assertTrue(self.groups(flat, move_in=TODAY)["排除"])
        self.assertTrue(self.groups(BASE, move_in=TODAY)["待核"])

    def test_repeated_search_cards_cannot_override_withdrawal_or_detail(self):
        card = {**BASE, "url": "/search_result/" + NOTE + "?source=search", "detail": False}
        gone = {**BASE, "status": "gone"}
        self.assertTrue(self.groups(BASE, card)["优先询问"])
        self.assertTrue(self.groups(gone, card, BASE)["排除"])
        self.assertTrue(self.groups(BASE, gone)["排除"])

    def test_related_posts_are_separate_until_confirmed(self):
        first = {**BASE, "related": "A1", "rent": 5000}
        second = {**BASE, "related": "A1", "url": "/explore/" + "1" * 24}
        result = rank([first, first, second], today=TODAY, community=DEFAULT, budget=4900)
        self.assertEqual(result["去重笔记数"], 2)
        self.assertEqual(len(result["疑似重复，分帖核对"]), 1)
        self.assertEqual(len(result["分组"]["排除"]), 1)
        self.assertEqual(len(result["分组"]["待核"]), 1)

    def test_rejects_offsite_links_and_contact_details(self):
        for changes in (dict(url="https://example.com/explore/" + NOTE),
                        dict(evidence="请联系13800000000"), dict(role="made_up"),
                        dict(rent=-1), dict(fees=False)):
            with self.assertRaises(ValueError):
                self.groups({**BASE, **changes})

    def test_share_link_must_match_the_note_and_platform(self):
        url = f"https://www.xiaohongshu.com/discovery/item/{NOTE}?type=normal&xsec_source=pc_share"
        self.assertEqual(checked_link(url, NOTE), url)
        for bad in (url.replace(NOTE, "1"*24), url.replace("com/", "com.example.com/"),
                    url.replace("pc_share", "other"), url + "&next=login"):
            with self.assertRaises(ValueError):
                checked_link(bad, NOTE)


if __name__ == "__main__":
    unittest.main()
