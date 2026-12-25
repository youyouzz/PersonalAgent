"""Offline checks for public search inputs and citation URLs."""

import unittest

from core.web_search import canonical_url, search_input


class WebSearchTest(unittest.TestCase):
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
