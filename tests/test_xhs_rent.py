"""Offline scenarios with fabricated note IDs. No live account or browser required."""

import itertools
import sys
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


scripts = Path(__file__).resolve().parents[1] / "skills/xhs-rent/scripts"
sys.path[:0] = [str(scripts), str(scripts.parents[2])]
from search import DEFAULT, execute, parser, plan, rank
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

    def test_default_plan_has_no_sublet_terms(self):
        default = [item["query"] for item in plan(DEFAULT)]
        self.assertFalse([q for q in default if "转租" in q])
        accepted = [item["query"] for item in plan(DEFAULT, referrals=True)]
        self.assertEqual(accepted[:len(default)], default)
        self.assertEqual([q for q in accepted if q not in default], [DEFAULT + " 转租 房东重新签"])

    def test_alias_is_for_discovery_only_and_shares_the_read_budget(self):
        alias = "示例旧名花园"
        args = parser().parse_args(["plan", "--brief", "--community", DEFAULT, "--limit", "3",
                                    "--alias", alias, "--alias", DEFAULT, "--alias", " " + alias])
        out = execute(args)
        self.assertEqual(out["queries"], plan(DEFAULT) + plan(alias))
        self.assertEqual(out["max_details"], 3)
        self.assertFalse(out["referrals"])
        self.assertTrue(self.groups({**BASE, "community": alias})["排除"])
        with self.assertRaises(ValueError):
            plan(DEFAULT, aliases=[" "])
        with self.assertRaises(ValueError):
            plan(DEFAULT, aliases=["请联系13800000000"])

    def test_owner_only_by_default_without_claiming_verified_ownership(self):
        result = rank([BASE], today=TODAY, community=DEFAULT)
        self.assertNotIn("租客引荐", result["分组"])
        self.assertIn("未核实", result["范围"])
        lead = result["分组"]["优先询问"][0]
        self.assertTrue(any("尚未核实产权" in reason for reason in lead["reasons"]))
        tenant = {**BASE, "role": "tenant", "contract": "owner", "evidence": "退租人称业主同意直接新签"}
        for item in (tenant, {**tenant, "contract": "unknown"}, {**tenant, "contract": "takeover"}):
            with self.subTest(contract=item["contract"]):
                excluded = self.groups(item)["排除"]
                self.assertEqual(len(excluded), 1)
                self.assertIn("租客转租或引荐，默认只看业主本人", excluded[0]["reasons"])
        # Relayed or unlabelled claims stay unverified leads, never owner leads or referrals.
        for item in ({**tenant, "role": "unknown"}, {**BASE, "role": "relative"}):
            with self.subTest(role=item["role"]):
                self.assertTrue(self.groups(item)["待核"])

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
        accepted = dict(referrals=True)
        self.assertTrue(self.groups({**tenant, "contract": "owner"}, **accepted)["租客引荐"])
        self.assertTrue(self.groups({**tenant, "contract": "takeover"}, **accepted)["排除"])
        self.assertIn("未说明可与业主重签", self.groups(tenant, **accepted)["排除"][0]["reasons"])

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

    def test_fee_reply_cannot_resolve_a_newer_withdrawal_card(self):
        body = dict(BASE, scope="body")
        card = dict(url=BASE["url"], scope="card", status="gone", date="2026-12-17", evidence="已租")
        fees = dict(url=BASE["url"], scope="author_reply", fees=180, date="2026-12-18", evidence="管理费")
        for rows in itertools.permutations((body, card, fees)):
            result = rank(list(rows), today=TODAY, community=DEFAULT)
            row, = result["分组"]["待核"]
            self.assertIn("卡片显示已租，需复查详情", row["reasons"])
            self.assertEqual(row["fees"], 180)
            refs = row["conflict_sources"]["status"]
            self.assertEqual({result["观察"][ref]["status"] for ref in refs}, {"offer", "gone"})
        self.assertTrue(self.groups(body, card, fees, legacy=True)["优先询问"])
        renewed = dict(fees, status="offer", evidence="仍在出租")
        self.assertTrue(self.groups(body, card, renewed)["优先询问"])
        # An unrelated reply must not weaken a same-day explicit withdrawal, either.
        gone = dict(body, status="gone", evidence="已经租出")
        self.assertTrue(self.groups(gone, body, fees)["排除"])

    def test_undated_warnings_block_recommendation_without_establishing_terms(self):
        risks = (("contract", "takeover"), ("contract", "operator"),
                 ("payee", "broker"), ("payee", "operator"), ("caution", True))
        for scope, (field, value) in itertools.product(("author_reply", "card"), risks):
            with self.subTest(scope=scope, field=field, value=value):
                warning = {"url": BASE["url"], "scope": scope, "evidence": "签约有风险", field: value}
                result = rank([BASE, warning], today=TODAY, community=DEFAULT)
                row, = result["分组"]["待核"]
                refs = row["conflict_sources"][field]
                self.assertEqual([result["观察"][ref][field] for ref in refs], [value])
                if field != "caution":
                    self.assertEqual(row[field], "unknown")
                self.assertTrue(self.groups(BASE, warning, legacy=True)["优先询问"])
        # A date-free positive reply cannot fill in a missing contract or prove a referral.
        tenant = dict(BASE, role="tenant")
        reply = dict(url=BASE["url"], scope="author_reply", evidence="作者补充签约条件")
        self.assertTrue(self.groups(tenant, dict(reply, contract="owner"), referrals=True)["排除"])

    def test_card_warning_expires_only_when_its_field_is_clarified(self):
        body = dict(BASE, contract="owner")
        card = dict(url=BASE["url"], scope="card", contract="takeover", date="2026-12-17")
        fees = dict(url=BASE["url"], scope="author_reply", fees=180, date="2026-12-18")
        result = rank([body, card, fees], today=TODAY, community=DEFAULT)
        row, = result["分组"]["待核"]
        refs = row["conflict_sources"]["contract"]
        self.assertEqual({result["观察"][ref]["contract"] for ref in refs}, {"owner", "takeover"})
        clarified = dict(fees, contract="owner", evidence="业主另签")
        self.assertTrue(self.groups(body, card, clarified)["优先询问"])
        self.assertTrue(self.groups(body, dict(card, date="2026-12-15", caution=True))["优先询问"])

    def test_card_role_can_challenge_an_owner_claim_after_a_fee_reply(self):
        body = dict(BASE, scope="body")
        fees = dict(url=BASE["url"], scope="author_reply", fees=180, date="2026-12-18")
        for role, day in itertools.product(("tenant", "relative"), (None, "2026-12-17")):
            with self.subTest(role=role, day=day):
                card = dict(url=BASE["url"], scope="card", role=role, date=day)
                result = rank([body, card, fees], today=TODAY, community=DEFAULT)
                row, = result["分组"]["待核"]
                refs = row["conflict_sources"]["role"]
                self.assertEqual({result["观察"][ref]["role"] for ref in refs}, {"owner", role})
                self.assertTrue(self.groups(body, card, fees, legacy=True)["优先询问"])
                if day:
                    clarified = dict(fees, role="owner", evidence="作者再次自称是业主")
                    self.assertTrue(self.groups(body, card, clarified)["优先询问"])

    def test_undated_conflicting_claims_cite_both_sides(self):
        for field, positive, negative in (("status", "offer", "gone"), ("contract", "owner", "takeover")):
            body = dict(BASE, scope="body", date=None, **{field: positive})
            reply = {"url": BASE["url"], "scope": "author_reply", field: negative}
            for rows in ([body, reply], [reply, body], [dict(body, scope="card", detail=False), reply]):
                with self.subTest(field=field, scopes=[r["scope"] for r in rows]):
                    result = rank(rows, today=TODAY, community=DEFAULT)
                    row, = result["分组"]["待核"]
                    refs = row["conflict_sources"][field]
                    self.assertEqual({result["观察"][ref][field] for ref in refs}, {positive, negative})

    def test_dated_body_missing_a_field_keeps_both_undated_conflict_sources(self):
        fees = dict(url=BASE["url"], scope="author_reply", fees=180, date="2026-12-18")
        for field, positive, negative in (("status", "offer", "gone"), ("contract", "owner", "takeover")):
            body = dict(BASE, scope="body", **{field: "unknown"})
            reply = {"url": BASE["url"], "scope": "author_reply", field: positive}
            card = {"url": BASE["url"], "scope": "card", field: negative}
            for rows in ([body, reply, card], [body, reply, card, fees]):
                with self.subTest(field=field, fees=fees in rows):
                    result = rank(rows, today=TODAY, community=DEFAULT)
                    row, = result["分组"]["待核"]
                    self.assertEqual(row[field], "unknown")
                    refs = row["conflict_sources"][field]
                    self.assertEqual({result["观察"][ref][field] for ref in refs}, {positive, negative})

    def test_undated_withdrawal_survives_a_fee_reply_even_without_body_status(self):
        body = dict(BASE, scope="body", status="unknown")
        gone = dict(url=BASE["url"], scope="author_reply", status="gone", evidence="已租")
        fees = dict(url=BASE["url"], scope="author_reply", fees=180, date="2026-12-18")
        for rows in itertools.permutations((body, gone, fees)):
            result = rank(list(rows), today=TODAY, community=DEFAULT)
            row, = result["分组"]["待核"]
            self.assertEqual(row["status"], "unknown")
            self.assertIn("已租", "".join(row["reasons"]))
            ref, = row["conflict_sources"]["status"]
            self.assertEqual(result["观察"][ref]["status"], "gone")
        disputed, = self.groups(BASE, gone, fees)["待核"]
        self.assertIn("已租", "".join(disputed["reasons"]))
        self.assertEqual(len(disputed["conflict_sources"]["status"]), 2)

    def test_undated_takeover_is_uncertain_with_or_without_a_dated_fee_reply(self):
        body = dict(BASE, scope="body", date=None)
        terms = dict(url=BASE["url"], scope="author_reply", contract="takeover", evidence="承接旧约")
        fees = dict(url=BASE["url"], scope="author_reply", fees=180, date="2026-12-18")
        for rows in ([body, terms], [body, terms, fees]):
            result = rank(rows, today=TODAY, community=DEFAULT)
            row, = result["分组"]["待核"]
            self.assertEqual(row["contract"], "unknown")
            for key in ("status", "role", "community"):
                self.assertEqual(row[key], body[key])
                self.assertEqual(result["观察"][row["sources"][key]]["scope"], "body")
            self.assertIn("承接旧约", "".join(row["reasons"]))
            ref, = row["conflict_sources"]["contract"]
            self.assertEqual(result["观察"][ref]["contract"], "takeover")
        self.assertTrue(self.groups(body, dict(fees, status="offer"))["待核"])
        self.assertTrue(self.groups(body, terms, legacy=True)["排除"])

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
