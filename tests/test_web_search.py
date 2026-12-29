"""Offline checks for public search inputs and citation URLs."""

import unittest

from core import platforms
from core.web_search import canonical_url, search_input


class WebSearchTest(unittest.TestCase):
    def test_known_sources_keep_only_validated_identifiers(self):
        ident, sku = "940000000001", "910000000001"
        product = platforms.adapter("pinduoduo").canonical(ident)
        video = platforms.adapter("bilibili").resolve("BV1Te5tVide0")["url"]
        for url, expected in (
                (product + "&utm_source=示例&token=private", product),
                (f"https://detail.m.1688.com/page/index.html?offerId={ident}&spm=abc",
                 platforms.adapter("1688").canonical(ident)),
                (f"https://goofish.com/item?id={ident}&session=private",
                 platforms.adapter("xianyu").canonical(ident)),
                (f"https://detail.m.tmall.com/item.htm?skuId={sku}&id={ident}&spm=示例",
                 platforms.adapter("taobao").canonical(ident, True) + f"&skuId={sku}"),
                ("https://m.bilibili.com/video/BV1Te5tVide0?p=1&vd_source=private", video),
                (video + "?p=2&share_source=private", video + "?p=2"),
                ("https://youtu.be/TestVideo01?si=private", platforms.adapter("youtube").resolve("TestVideo01")["url"]),
                ("https://t.me/s/example_ch/42?single", "https://t.me/example_ch/42")):
            with self.subTest(url=url):
                self.assertEqual(canonical_url(url, require_identity=True), expected)
                self.assertEqual(canonical_url(url), expected)
                self.assertEqual(canonical_url(expected), expected)

    def test_ambiguous_or_malformed_resources_never_become_bare_pages(self):
        product = "https://mobile.yangkeduo.com/goods.html"
        item = "https://item.taobao.com/item.htm?id=940000000001"
        for url in (product, product + "?goods_id=private", product + "?goods_id=12345&goods_id=67890",
                    item + "&skuId=", item + "&skuId=12345&skuId=67890",
                    "https://www.bilibili.com/video/BV1Te5tVide0/?p=2&p=3",
                    "https://www.youtube.com/watch?v=TestVideo01&v=TestVideo02"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                canonical_url(url)
        for url in ("https://mobile.yangkeduo.com.example.org/goods.html?goods_id=12345",
                    product + "?goods_id=12345&id=other", item + "#/variant/1",
                    "https://goofish.com/item?id=12345&variant=private",
                    "https://www.bilibili.com/video/BV1Te5tVide0/?part=2",
                    "https://youtu.be/TestVideo01?v=TestVideo02",
                    "https://example.org/item.htm?skuId=private", "https://example.org/article?id=1&id=2",
                    "https://example.org/path#/article/1", "https://example.org/path#%2Farticle%2F1",
                    "https://example.org/page?unknown=private", "https://example.org/page?id=https://elsewhere.org"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                canonical_url(url, require_identity=True)
        self.assertEqual(canonical_url("https://example.org/goods.html?goods_id=12345&skuId=private"),
                         "https://example.org/goods.html")

    def test_generic_unicode_paths_on_marketplace_sites_stay_public_links(self):
        for host in ("www.taobao.com", "item.taobao.com", "detail.tmall.com", "mobile.yangkeduo.com",
                     "detail.1688.com", "detail.m.1688.com", "www.goofish.com"):
            url = f"https://{host}/示例/文档"
            with self.subTest(host=host):
                self.assertEqual(canonical_url(url, require_identity=True), url)
                self.assertEqual(canonical_url(url), url)

    def test_telegram_keeps_product_and_document_urls_with_unicode_text(self):
        item = "https://item.taobao.com/item.htm?id=940000000001"
        document = "https://www.taobao.com/示例/文档"
        target = "https://t.me/example_ch/42"
        body = {"text": "示例", "links": [item + "&utm_source=示例&session=private", document]}
        receipt = platforms.normalize("telegram", "read", {"target": target}, "telegram-web", body)
        self.assertEqual(platforms.validate_result(receipt)["items"][0]["links"], [item, document])

    def test_reject_private_inputs_invalid_limits_and_extra_parameters(self):
        for extra in ({"query": "a@b.test"}, {"query": "api_key=fake"}, {"query": "Bearer REDACT"},
                      {"query": "https://secret.test"}, {"limit": False}, {"limit": 11}, {"limit": 0},
                      {"domain": "business"}, {"target": "https://elsewhere.example"}, {"tool": "score"}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                search_input("search", {"query": "city parks", **extra})

    def test_urls_retain_public_identity_only(self):
        self.assertEqual(canonical_url("https://example.org/page?utm_campaign=x&v=video&token=secret&session=foo"),
                         "https://example.org/page?v=video")
        for url, expected in (
                ("https://t.me/s/example_ch/42?single=1", "https://t.me/example_ch/42"),
                ("https://t.me/example_ch/42?before=9", "https://t.me/example_ch/42"),
                ("https://t.me/s/example_ch?q=x&before=85885", "https://t.me/s/example_ch?before=85885"),
                ("https://t.me/s/example_ch?after=7&token=secret", "https://t.me/s/example_ch?after=7"),
                ("https://example.org/s/example_ch/42?before=9", "https://example.org/s/example_ch/42")):
            with self.subTest(url=url):
                self.assertEqual(canonical_url(url), expected)
        for url in ("file:///tmp/x", "http://localhost/", "http://127.0.0.1/", "https://a@host.org/",
                    "https://example.org/%0d", "https://example.org/\\path", "https://www.google.com/goto?url=opaque"):
            with self.assertRaises(ValueError):
                canonical_url(url)
