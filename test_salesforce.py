"""The connection to Salesforce: settings, reads that are complete, plain errors, and writes that may be lost.

Started as a copy of test_fix_connect.py in github.com/derrtaderr/funnel-leak-report.
"""
import os
import unittest
from unittest import mock

import salesforce as sf
from crm_case import CrmCase


class SettingsTests(unittest.TestCase):
    def connect(self, url, token="t0ken"):
        with mock.patch.dict(os.environ, {"SF_INSTANCE_URL": url, "SF_ACCESS_TOKEN": token}):
            return sf.connect()

    def refused(self, *a):
        with self.assertRaises(sf.Problem) as c:
            self.connect(*a)
        return str(c.exception)

    def test_missing_settings_are_named(self):
        self.assertIn("SF_INSTANCE_URL", self.refused(""))
        self.assertIn("SF_ACCESS_TOKEN", self.refused("https://x.my.salesforce.com", " "))

    def test_trailing_slash_is_fine(self):
        self.assertEqual(self.connect("https://x.my.salesforce.com/").url, "https://x.my.salesforce.com")

    def test_the_token_is_never_sent_in_the_clear(self):
        self.assertIn("https", self.refused("http://x.my.salesforce.com"))
        self.assertIn("https", self.refused("http://localhost.evil.com"))

    def test_the_browser_address_is_not_the_api_address(self):
        self.assertIn("my.salesforce.com", self.refused("https://x.lightning.force.com"))

    def test_an_address_that_can_not_be_one_is_a_plain_line(self):
        for url in ("https://x.my.salesforce.com/home", "https://user:pw@x.my.salesforce.com", "https://", "x.my.salesforce.com",
                    "https://[foo", "https://\u0430cme.my.salesforce.com", "https://a..b.com", f"https://{'a' * 70}.com", "https://-a.com",
                    "https://a_b.com", "https://x.my.salesforce.com#", "https://x.my.salesforce.com?", "https://x.com:port",
                    "https://x.com:99999", "https://x.com:", "https://x y.com", "https://x.com\\@evil.com", "https://x.com\t.evil.com",
                    "https://[::1", "https://\u212aa.com", "https://x.com:\u0661"):
            with self.subTest(url=url):
                self.assertIn("SF_INSTANCE_URL", self.refused(url))

    def test_addresses_that_are_fine(self):
        for url in ("https://x--dev.sandbox.my.salesforce.com", "https://x.my.salesforce.com:443", "http://127.0.0.1:8765", "http://[::1]:80",
                    "HTTPS://X.my.salesforce.com"):
            with self.subTest(url=url):
                self.assertEqual(self.connect(url).url, url)

    def test_a_token_with_a_line_break_is_refused_without_showing_it(self):
        self.assertNotIn("abc", self.refused("https://x.my.salesforce.com", "abc\r\nX-Evil: 1"))


if __name__ == "__main__":
    unittest.main()
