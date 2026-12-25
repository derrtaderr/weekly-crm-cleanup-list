"""The stand-in has to behave like Salesforce, or the tests that lean on it prove nothing.

Started as a copy of test_fake_salesforce.py in github.com/derrtaderr/funnel-leak-report.
"""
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


if __name__ == "__main__":
    unittest.main()
