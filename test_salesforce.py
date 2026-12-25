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


class IdTests(unittest.TestCase):
    def test_short_ids_from_reports_become_full_ids(self):
        # The example Salesforce uses in its own docs for 15 and 18 character ids.
        self.assertEqual(sf.full_id("001A0000006Vm9r", "Account"), "001A0000006Vm9rIAC")
        self.assertEqual(sf.full_id(" 001A0000006Vm9rIAC ", "Account"), "001A0000006Vm9rIAC")

    def test_anything_else_is_refused(self):
        for bad in ("", None, "12345", "001A0000006Vm9rAAA", "006A0000006Vm9r", "001A0000006Vm9' OR", "001A0000006Vm9r/../x"):
            self.assertIsNone(sf.full_id(bad, "Account"), bad)

    def test_the_kind_of_record_can_be_read_off_an_id(self):
        self.assertEqual([sf.kind_of(i) for i in ("001A0000006Vm9rIAC", "006000001000001AAA", "005000001000001AAA", "", None)],
                         ["Account", "Opportunity", "User", None, None])


class QueryTests(CrmCase):
    def test_reads_every_page(self):
        self.fake.page_size = 2
        for i in range(5):
            self.org.add("Account", Name=f"N{i}")
        rows = sf.connect().query("SELECT Name FROM Account")
        self.assertEqual([r["Name"] for r in rows], ["N0", "N1", "N2", "N3", "N4"])

    def test_deleted_records_are_read_only_when_asked_for(self):
        self.org.delete("Account", self.org.add("Account", Name="Gone"))
        crm = sf.connect()
        self.assertEqual(crm.query("SELECT Id FROM Account"), [])
        self.assertEqual([r["Name"] for r in crm.query("SELECT Name FROM Account", deleted=True)], ["Gone"])

    NASTY = ["O'Brien", "a\\", "x' OR Name != '", 'say "hi"', "line\nbreak\ttab", "\\'"]

    def test_text_can_not_break_out_of_a_query(self):
        for n in self.NASTY:
            self.org.add("Account", Name=n)
        crm = sf.connect()
        for n in self.NASTY:
            self.assertEqual([r["Name"] for r in crm.query(f"SELECT Name FROM Account WHERE Name = {sf.quote(n)}")], [n])

    def test_long_lists_are_split_into_several_queries(self):
        for i in range(250):
            self.org.add("Account", Name=f"N{i}")
        rows = sf.connect().find("Account", ["Name"], "Name", [f"N{i}" for i in range(250)] + ["N1"])
        self.assertEqual((len(rows), self.fake.hits), (250, 3))
        self.assertEqual(sf.connect().find("Account", ["Name"], "Name", []), [])

    def test_more_conditions_can_be_added_to_a_lookup(self):
        for closed in (True, False):
            self.org.add("Task", Subject=str(closed), IsClosed=closed)
        rows = sf.connect().find("Task", ["Subject"], "OwnerId", [self.org.user_id], also="IsClosed = false")
        self.assertEqual([r["Subject"] for r in rows], ["False"])


class IncompleteReadTests(CrmCase):
    """A short list shown as the whole list would call problems fixed, so it has to stop the run."""

    def refused(self, *pages):
        for body in pages:
            self.fake.answer_next("GET", 200, body)
        with self.assertRaises(sf.Problem) as c:
            sf.connect().query("SELECT Id FROM Account")
        return str(c.exception)

    def test_fewer_rows_than_salesforce_counted(self):
        self.assertIn("1 of 2", self.refused({"totalSize": 2, "done": True, "records": [{"Id": "a"}]}))

    def test_a_page_that_is_not_the_last_but_has_no_next_one(self):
        self.refused({"totalSize": 1, "done": False, "records": [{"Id": "a"}]})
        self.refused({"totalSize": 1, "records": [{"Id": "a"}]})

    def test_an_answer_without_a_count(self):
        self.refused({"done": True, "records": []})

    def test_a_record_without_a_field_that_was_asked_for(self):
        self.account("Harbor", self.gone("Ana"))
        real = self.fake.rest
        for field in ("Id", "OwnerId", "Name"):
            def rest(*args, field=field):
                status, page = real(*args)
                for r in page["records"] if isinstance(page, dict) else ():
                    r.pop(field, None)
                return status, page
            with self.subTest(field=field):
                self.fake.rest = rest
                self.list()
                self.assertEqual(self.code, 1)
                self.assertIn("Salesforce sent something that isn't an answer.", self.out)

    def test_a_second_page_that_fails(self):
        self.fake.answer_next("GET", 200, {"totalSize": 2, "done": False, "records": [{"Id": "a"}],
                                           "nextRecordsUrl": "/services/data/v68.0/query/01g000000000000009-1"})
        with self.assertRaises(sf.Problem):
            sf.connect().query("SELECT Id FROM Account")

    def test_an_answer_that_is_something_else(self):
        for body in ([], {}, "null", {"records": None}, {"records": [1]}, '"text"', "<html>Log in</html>"):
            with self.subTest(body=body):
                self.assertIn("isn't an answer", self.refused(body))
        self.fake.answer_next("GET", 200, {"totalSize": 1, "done": True, "records": [{"Name": "no id"}]})
        with self.assertRaises(sf.Problem):
            sf.connect().find("Account", ["Name"], "Name", ["x"])

    def test_the_next_page_is_only_ever_asked_of_the_same_address(self):
        for path in ("@evil.example/x", ".evil.example/x", "https://evil.example/x", "/other"):
            with self.subTest(path=path):
                self.refused({"totalSize": 2, "done": False, "records": [{"Id": "a"}], "nextRecordsUrl": path})


class PlainErrorTests(CrmCase):
    """Each failure a person can act on is one plain line."""

    def said(self, status, body):
        self.fake.answer_next("GET", status, body)
        with self.assertRaises(sf.Problem) as c:
            sf.connect().query("SELECT Id FROM Account")
        text = str(c.exception)
        self.assertNotIn("\n", text)
        return text, c.exception

    def error(self, code, message="", fields=()):
        return [{"errorCode": code, "message": message, "fields": list(fields)}]

    def test_expired_token_stops_the_run(self):
        text, e = self.said(401, self.error("INVALID_SESSION_ID", "Session expired or invalid"))
        self.assertIn("SF_ACCESS_TOKEN", text)
        self.assertTrue(e.stop)

    def test_rate_limit_stops_the_run(self):
        text, e = self.said(403, self.error("REQUEST_LIMIT_EXCEEDED", "TotalRequests Limit exceeded."))
        self.assertIn("request limit", text)
        self.assertTrue(e.stop)

    def test_missing_permission(self):
        text, e = self.said(403, self.error("INSUFFICIENT_ACCESS_OR_READONLY", "insufficient access rights"))
        self.assertIn("permission", text)
        self.assertFalse(e.stop)

    def test_hidden_field_is_a_permission_problem(self):
        text, _ = self.said(400, self.error("INVALID_FIELD", "\nSELECT Amount\n  ^\nNo such column 'Amount' on entity 'Opportunity'."))
        self.assertIn("permission", text)
        self.assertIn("'Amount'", text)

    def test_validation_rule_keeps_the_orgs_own_words(self):
        text, _ = self.said(400, self.error("FIELD_CUSTOM_VALIDATION_EXCEPTION", "Pick a region first"))
        self.assertIn("validation rule", text)
        self.assertIn("Pick a region first", text)

    def test_a_login_that_is_off(self):
        # Salesforce's own message holds the user's id. Ours doesn't.
        text, e = self.said(400, self.error("INACTIVE_OWNER_OR_USER",
                                            "operation performed with inactive user [005000001000002AAA] as owner of account"))
        self.assertIn("login is off", text)
        self.assertIn("Update Records with Inactive Owners", text)
        self.assertNotIn("005", text)
        self.assertFalse(e.stop or e.unsure)

    def test_a_user_id_in_salesforces_own_words_is_left_out(self):
        for uid in ("005000001000002AAA", "005000001000002"):
            text, _ = self.said(400, self.error("SOMETHING_ELSE", f"not allowed for user [{uid}] here"))
            self.assertIn("not allowed for user [a user] here", text)

    def test_other_errors_show_the_code(self):
        self.assertIn("UNABLE_TO_LOCK_ROW", self.said(400, self.error("UNABLE_TO_LOCK_ROW", "unable to obtain lock"))[0])

    def test_a_web_page_instead_of_an_answer(self):
        self.assertIn("503", self.said(503, "<html>Down for maintenance</html>")[0])

    def test_control_characters_never_reach_the_terminal(self):
        text, _ = self.said(400, self.error("FIELD_CUSTOM_VALIDATION_EXCEPTION", "bad\x1b[2J\u202egnp"))
        self.assertNotRegex(text, "[\x00-\x1f\u202e]")


class ConnectionTests(CrmCase):
    def query(self):
        with self.assertRaises(sf.Problem) as c:
            sf.connect().query("SELECT Id FROM Account")
        self.error = c.exception
        return str(c.exception)

    def test_nothing_listening(self):
        self.fake.close()
        said = self.query()
        self.assertIn("reach", said)
        self.assertNotIn(self.fake.url.split("/")[-1], said)

    def test_a_slow_answer_is_given_up_on(self):
        self.fake.delay = 0.3
        with mock.patch.object(sf, "TIMEOUT", 0.05):
            self.assertIn("in time", self.query())
        self.assertTrue(self.error.unsure)

    def test_a_line_that_goes_dead_or_an_answer_cut_off(self):
        self.fake.drop_next("GET")
        self.query()
        self.assertTrue(self.error.unsure)
        for status in (200, 400, 500):
            self.fake.break_after("GET", status, "[{", cut=True)
            self.query()
            self.assertTrue(self.error.unsure, status)

    def test_a_redirect_is_not_followed_so_the_token_stays_put(self):
        self.fake.answer_next("GET", 302, "", {"Location": self.fake.url + "/elsewhere"})
        self.assertIn("SF_INSTANCE_URL", self.query())
        self.assertEqual((self.fake.hits, self.error.stop), (1, True))

    def test_an_error_never_shows_the_address_of_your_org(self):
        reason = OSError("certificate is not valid for 'acme-secret.my.salesforce.com'")
        with mock.patch.dict(os.environ, {"SF_INSTANCE_URL": "https://Acme-secret.my.salesforce.com"}):
            with mock.patch("http.client.HTTPSConnection.connect", side_effect=reason):
                said = self.query()
        self.assertIn("certificate is not valid", said)
        self.assertNotIn("secret", said)


class ProxyTests(CrmCase):
    PROXY = {"http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9", "all_proxy": "http://127.0.0.1:9", "no_proxy": ""}

    def test_this_machine_is_never_reached_through_a_proxy(self):
        self.org.add("Account", Name="A")
        for url in (self.fake.url, self.fake.url.replace("127.0.0.1", "localhost")):
            with self.subTest(url=url), mock.patch.dict(os.environ, {**self.PROXY, "SF_INSTANCE_URL": url}):
                self.assertEqual(len(sf.connect().query("SELECT Id FROM Account")), 1)

    def test_your_real_salesforce_still_uses_it(self):
        with mock.patch.dict(os.environ, {**self.PROXY, "SF_INSTANCE_URL": "https://x.my.salesforce.com"}):
            with self.assertRaises(sf.Problem) as c:
                sf.connect().query("SELECT Id FROM Account")
        self.assertIn("refused", str(c.exception))  # by the proxy on port 9, so nothing left this machine


class WhoTests(CrmCase):
    def problem(self):
        with self.assertRaises(sf.Problem) as c:
            sf.connect().whoami()
        return c.exception

    def test_says_which_org_and_user_the_token_belongs_to(self):
        self.org.name = "R&D <won>"
        self.assertEqual(sf.connect().whoami(), {"org": self.org.id, "org_name": "R&D <won>", "user": self.org.user_id})

    def test_the_token_is_sent_once_in_the_place_that_was_tested(self):
        sf.connect().whoami()
        self.assertIsNone(self.fake.last_headers["Authorization"])

    def test_a_fault_is_the_same_plain_line(self):
        with mock.patch.dict(os.environ, {"SF_ACCESS_TOKEN": "old"}):
            e = self.problem()
        self.assertIn("SF_ACCESS_TOKEN", str(e))
        self.assertTrue(e.stop)

    def test_an_answer_that_is_not_one(self):
        half = "<e><getUserInfoResponse><result><userId>x</userId></result></getUserInfoResponse></e>"
        for body in ("<html>Log in", "", "<a/>", half):
            with self.subTest(body=body):
                self.fake.answer_next("SOAP", 200, body)
                self.assertIn("isn't an answer", str(self.problem()))


class SetOwnerTests(CrmCase):
    def setUp(self):
        super().setUp()
        self.acct = self.org.add("Account", Name="Acme")
        self.new = self.org.add("User", Name="New")

    def problem(self):
        with self.assertRaises(sf.Problem) as c:
            sf.connect().set_owner("Account", self.acct, self.new)
        return c.exception

    def test_only_the_owner_is_sent(self):
        sf.connect().set_owner("Account", self.acct, self.new)
        self.assertEqual(self.fake.writes, [("Account", self.acct, {"OwnerId": self.new})])
        self.assertEqual(self.org.get("Account", self.acct)["OwnerId"], self.new)

    def test_a_clear_refusal_proves_nothing_was_written(self):
        self.org.get("User", self.new)["IsActive"] = False
        self.assertFalse(self.problem().unsure)

    def test_an_answer_that_proves_nothing(self):
        # A server error can come after the write was made, and so can an answer we can't read.
        oops = [{"errorCode": "UNKNOWN_EXCEPTION", "message": "oops"}]
        for status, body in ((500, oops), (503, "<html>busy</html>"), (408, oops), (502, "<html>"), (404, "<html>"), (200, "<html>Log in</html>")):
            with self.subTest(status=status):
                self.fake.break_after("PATCH", status, body)
                self.assertTrue(self.problem().unsure)


if __name__ == "__main__":
    unittest.main()
