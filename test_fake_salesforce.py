"""The stand-in has to behave like Salesforce, or the tests that lean on it prove nothing.

Started as a copy of test_fake_salesforce.py in github.com/derrtaderr/funnel-leak-report.
"""
import http.client
import json
import unittest
import urllib.error
import urllib.parse
import urllib.request

import fake_salesforce as fs


class FakeCase(unittest.TestCase):
    def setUp(self):
        self.org = fs.Org()
        self.sf = fs.FakeSalesforce(self.org)
        self.addCleanup(self.sf.close)

    def call(self, method, path, body=None, token=None, headers=None):
        """Return (status, body text) from a raw HTTP call, with none of our own client code."""
        h = {"Authorization": f"Bearer {token or self.org.token}", "Content-Type": "application/json"}
        h.update(headers or {})
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.sf.url + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def soql(self, q, resource="query"):
        status, body = self.call("GET", f"/services/data/v68.0/{resource}?q=" + urllib.parse.quote(q))
        return status, json.loads(body)

    def names(self, q, resource="query"):
        status, body = self.soql(q, resource)
        self.assertEqual(status, 200, body)
        return [r["Name"] for r in body["records"]]


class QueryTests(FakeCase):
    def setUp(self):
        super().setUp()
        self.acme = self.org.add("Account", Name="Acme", Website="https://www.acme.com")
        self.obrien = self.org.add("Account", Name="O'Brien 100% \\ Co", Website=None)
        self.deal = self.org.add("Opportunity", Name="Acme deal", AccountId=self.acme, StageName="Proposal", Amount=100.0)

    def test_ids_are_real_salesforce_shape(self):
        self.assertRegex(self.acme, r"^001[A-Za-z0-9]{15}$")
        self.assertEqual(len(self.deal), 18)

    def test_bad_token_is_refused(self):
        status, body = self.call("GET", "/services/data/v68.0/query?q=SELECT+Id+FROM+Account", token="nope")
        self.assertEqual((status, json.loads(body)[0]["errorCode"]), (401, "INVALID_SESSION_ID"))

    def test_where_equals_in_null_and_and(self):
        self.assertEqual(self.names("SELECT Name FROM Account WHERE Name = 'acme'"), ["Acme"])
        self.assertEqual(self.names(f"SELECT Name FROM Account WHERE Id IN ('{self.acme}', 'x')"), ["Acme"])
        self.assertEqual(self.names("SELECT Name FROM Account WHERE Website = null"), ["O'Brien 100% \\ Co"])
        self.assertEqual(self.names("SELECT Name FROM Account WHERE Name = 'Acme' AND Website = null"), [])

    def test_escapes_are_read_the_way_salesforce_reads_them(self):
        self.assertEqual(self.names(r"SELECT Name FROM Account WHERE Name = 'O\'Brien 100% \\ Co'"), ["O'Brien 100% \\ Co"])

    def test_unescaped_quote_is_a_malformed_query(self):
        status, body = self.soql("SELECT Name FROM Account WHERE Name = 'O'Brien'")
        self.assertEqual((status, body[0]["errorCode"]), (400, "MALFORMED_QUERY"))

    def test_unknown_field_or_object_is_refused(self):
        status, body = self.soql("SELECT Nope FROM Account")
        self.assertEqual((status, body[0]["errorCode"]), (400, "INVALID_FIELD"))
        status, body = self.soql("SELECT Id FROM Nope")
        self.assertEqual((status, body[0]["errorCode"]), (400, "INVALID_TYPE"))

    def test_long_results_come_in_pages(self):
        self.sf.page_size = 2
        for i in range(3):
            self.org.add("Account", Name=f"N{i}")
        _, first = self.soql("SELECT Name FROM Account")
        self.assertEqual((len(first["records"]), first["done"], first["totalSize"]), (2, False, 5))
        second = json.loads(self.call("GET", first["nextRecordsUrl"])[1])
        self.assertEqual((len(second["records"]), second["done"]), (2, False))
        third = json.loads(self.call("GET", second["nextRecordsUrl"])[1])
        self.assertEqual((third["done"], third["totalSize"], "nextRecordsUrl" in third), (True, 5, False))


class OutOfSightTests(FakeCase):
    """A record can be missing from an answer because it is deleted, or because this user may not see it."""

    def setUp(self):
        super().setUp()
        self.a, self.b = (self.org.add("Account", Name=n) for n in ("A", "B"))

    def test_a_deleted_record_shows_only_when_asked_for(self):
        # Assumed from Salesforce's docs, not measured.
        self.org.delete("Account", self.b)
        self.assertEqual(self.names("SELECT Name FROM Account"), ["A"])
        self.assertEqual(self.names("SELECT Name FROM Account", "queryAll"), ["A", "B"])
        self.assertEqual(self.names("SELECT Name FROM Account WHERE IsDeleted = true", "queryAll"), ["B"])

    def test_a_deleted_record_is_gone_for_good_after_a_while(self):
        self.org.delete("Account", self.b, purge=True)
        self.assertEqual(self.names("SELECT Name FROM Account", "queryAll"), ["A"])

    def test_one_user_can_be_kept_from_seeing_one_record(self):
        self.org.hide(self.b)
        self.assertEqual(self.names("SELECT Name FROM Account"), ["A"])
        self.assertEqual(self.names("SELECT Name FROM Account", "queryAll"), ["A"])
        self.org.user_id = self.org.add("User", Name="Someone else")
        self.assertEqual(self.names("SELECT Name FROM Account"), ["A", "B"])


class OwnerChangeTests(FakeCase):
    """What a developer org did on API 68.0 on 2026-12-24."""

    def setUp(self):
        super().setUp()
        self.old, self.new = (self.org.add("User", Name=n) for n in ("Old", "New"))
        own = {"OwnerId": self.old}
        self.acct = self.org.add("Account", Name="Acme", **own)
        self.open = self.org.add("Opportunity", Name="Open", AccountId=self.acct, **own)
        self.won = self.org.add("Opportunity", Name="Won", AccountId=self.acct, IsClosed=True, IsWon=True, **own)
        self.person = self.org.add("Contact", Name="Ann", AccountId=self.acct, **own)
        self.tasks = [self.org.add("Task", Subject="Call", WhatId=w, **own) for w in (self.acct, self.open)]

    def patch(self, kind, rid, body):
        status, text = self.call("PATCH", f"/services/data/v68.0/sobjects/{kind}/{rid}", body)
        return status, json.loads(text)[0]["errorCode"] if text else ""

    def moved(self):
        return {r["Id"] for kind in ("Account", "Opportunity", "Contact", "Task") for r in self.org.all(kind) if r["OwnerId"] == self.new}

    def test_an_accounts_owner_moves_only_the_account(self):
        self.assertEqual(self.patch("Account", self.acct, {"OwnerId": self.new}), (204, ""))
        self.assertEqual(self.moved(), {self.acct})

    def test_a_deals_owner_moves_only_the_deal(self):
        self.assertEqual(self.patch("Opportunity", self.open, {"OwnerId": self.new}), (204, ""))
        self.assertEqual(self.moved(), {self.open})

    def test_a_system_user_is_accepted_as_an_owner(self):
        robot = self.org.add("User", Name="Automated Process", UserType="AutomatedProcess")
        self.assertEqual(self.patch("Account", self.acct, {"OwnerId": robot}), (204, ""))
        self.assertEqual(self.org.get("Account", self.acct)["OwnerId"], robot)

    def test_what_is_refused(self):
        for kind, rid, body, want in (("Account", self.acct, {"OwnerId": self.org.new_id("User")}, (400, "INVALID_CROSS_REFERENCE_KEY")),
                                      ("Account", self.acct, {"Nope": 1}, (400, "INVALID_FIELD")),
                                      ("Account", self.org.new_id("Account"), {"OwnerId": self.new}, (404, "NOT_FOUND")),
                                      ("Contact", self.person, {"OwnerId": self.new}, (404, "NOT_FOUND"))):
            with self.subTest(kind=kind, body=body):
                self.assertEqual(self.patch(kind, rid, body), want)
        self.org.delete("Account", self.acct)
        self.assertEqual(self.patch("Account", self.acct, {"OwnerId": self.new}), (404, "ENTITY_IS_DELETED"))
        self.assertEqual(self.moved(), set())

    def test_every_write_is_counted(self):
        self.patch("Account", self.acct, {"OwnerId": self.new})
        self.soql("SELECT Id FROM Contact")
        self.assertEqual(self.sf.writes, [("Account", self.acct, {"OwnerId": self.new})])

    def test_an_inactive_user_is_refused_as_an_owner(self):
        self.org.get("User", self.new)["IsActive"] = False
        for kind, rid in (("Account", self.acct), ("Opportunity", self.open)):
            status, text = self.call("PATCH", f"/services/data/v68.0/sobjects/{kind}/{rid}", {"OwnerId": self.new})
            self.assertEqual((status, json.loads(text)[0]["errorCode"], json.loads(text)[0]["message"]), (
                400, "INACTIVE_OWNER_OR_USER", f"operation performed with inactive user [{self.new}] as owner of {kind.lower()}"))
        self.assertEqual(self.moved(), set())

    def test_an_org_can_allow_inactive_owners(self):
        # Assumed from admin guides, not measured on a live org yet.
        self.org.get("User", self.new)["IsActive"] = False
        self.org.allow_inactive_owners = True
        self.assertEqual(self.patch("Account", self.acct, {"OwnerId": self.new}), (204, ""))

    def test_a_record_of_an_inactive_owner_can_be_changed_and_taken_away(self):
        self.org.get("User", self.old)["IsActive"] = False
        self.assertEqual(self.patch("Account", self.acct, {"Website": "acme.example"}), (204, ""))
        self.assertEqual(self.patch("Account", self.acct, {"OwnerId": self.new}), (204, ""))


class WhoTests(FakeCase):
    def ask(self, token):
        body = ('<?xml version="1.0"?><e:Envelope xmlns:e="http://schemas.xmlsoap.org/soap/envelope/" '
                'xmlns="urn:partner.soap.sforce.com"><e:Header><SessionHeader><sessionId>'
                f'{token}</sessionId></SessionHeader></e:Header><e:Body><getUserInfo/></e:Body></e:Envelope>')
        return self.call("POST", "/services/Soap/u/68.0", body, headers={"Content-Type": "text/xml", "SOAPAction": "getUserInfo"})

    def test_user_info_names_the_org(self):
        status, body = self.ask(self.org.token)
        self.assertEqual(status, 200)
        self.assertIn(f"<organizationId>{self.org.id}</organizationId>", body)
        self.assertIn(f"<userId>{self.org.user_id}</userId>", body)

    def test_a_bad_session_is_a_fault(self):
        status, body = self.ask("nope")
        self.assertEqual(status, 500)
        self.assertIn("<faultcode>sf:INVALID_SESSION_ID</faultcode>", body)


class AwkwardMomentTests(FakeCase):
    """The ways a real org can leave a caller not knowing what happened."""

    def setUp(self):
        super().setUp()
        self.acct = self.org.add("Account", Name="Acme")
        self.new = self.org.add("User", Name="New")

    def write(self):
        return self.call("PATCH", f"/services/data/v68.0/sobjects/Account/{self.acct}", {"OwnerId": self.new})

    def moved(self):
        return self.org.get("Account", self.acct)["OwnerId"] == self.new

    def test_an_answer_can_be_given_without_doing_the_work(self):
        self.sf.answer_next("PATCH", 503, "busy")
        self.assertEqual((self.write(), self.moved()), ((503, "busy"), False))

    def test_a_write_can_land_and_the_line_go_dead(self):
        self.sf.drop_next("PATCH")
        with self.assertRaises(OSError):
            self.write()
        self.assertTrue(self.moved())

    def test_a_write_can_land_after_the_caller_gave_up(self):
        self.sf.hold_next("PATCH")
        with self.assertRaises(OSError):
            self.write()
        self.assertFalse(self.moved())
        self.sf.land()
        self.assertTrue(self.moved())

    def test_a_write_can_land_and_still_answer_with_a_readable_error(self):
        self.sf.break_after("PATCH", 500, [{"errorCode": "UNKNOWN_EXCEPTION", "message": "oops", "fields": []}])
        status, body = self.write()
        self.assertEqual((status, json.loads(body)[0]["errorCode"], self.moved()), (500, "UNKNOWN_EXCEPTION", True))

    def test_an_answer_can_be_cut_off(self):
        self.sf.break_after("PATCH", 200, "{", cut=True)
        with self.assertRaises(http.client.IncompleteRead):
            self.write()
        self.assertTrue(self.moved())

    def test_something_can_happen_just_before_a_write(self):
        self.sf.on_write = lambda: self.org.delete("Account", self.acct)
        self.assertEqual(self.write()[0], 404)


class FrozenLoginTests(FakeCase):
    """Measured on a developer org on 2026-12-24: UserLogin.IsFrozen can be read by an admin, and some users have no row."""

    def frozen(self):
        code, page = self.soql("SELECT UserId, IsFrozen FROM UserLogin")
        return code, page

    def test_a_frozen_user_is_still_active(self):
        ana = self.org.add("User", Name="Ana")
        self.org.freeze(ana)
        code, page = self.frozen()
        self.assertEqual((code, {r["UserId"]: r["IsFrozen"] for r in page["records"]}[ana], self.org.get("User", ana)["IsActive"]), (200, True, True))

    def test_logins_can_be_kept_from_a_user(self):  # assumed: a developer org was only read as an admin
        self.org.no_access.add("UserLogin")
        code, page = self.frozen()
        self.assertEqual((code, page[0]["errorCode"]), (400, "INVALID_TYPE"))


if __name__ == "__main__":
    unittest.main()
