"""The made-up company has a known answer, the demo tells the truth, and the README's examples come from it."""
import datetime as dt
import os
import signal
import subprocess
import sys
import unittest
from unittest import mock

import fake_salesforce
import jobs
import salesforce

HERE = os.path.dirname(os.path.abspath(__file__))


class AnswerKeyTests(unittest.TestCase):
    """What the list has to find in the demo company, and what it has to leave out."""

    @classmethod
    def setUpClass(cls):
        cls.org = fake_salesforce.demo_org()
        fake = fake_salesforce.FakeSalesforce(cls.org)
        cls.addClassCleanup(fake.close)
        with mock.patch.dict(os.environ, {"SF_INSTANCE_URL": fake.url, "SF_ACCESS_TOKEN": cls.org.token}):
            cls.crm = jobs.Crm(salesforce.connect(), dt.date(2026, 12, 21))
        cls.accounts = [a["Name"] for a in cls.org.all("Account")]

    def test_people_who_left(self):
        self.assertEqual([(h.row["Name"], h.person["Name"], h.new and h.new["Name"], h.why) for h in self.crm.handovers()], [
            ("Harbor renewal", "Sam Reed", "Bo Diaz", "Owns the account."),
            ("Old Mill pilot", "Sam Reed", "Lena Fox", "Owns the account."),
            ("Copper Kettle Foods", "Sam Reed", "Lena Fox", "The only active person with open deals there."),
            # Two people have deals there and Sam's manager left too.
            ("Tidewater Labs", "Sam Reed", "Priya Nair",
             "Its open deals belong to 2 active people, so this is the nearest active manager above Sam Reed."),
        ])

    def test_what_is_not_about_someone_who_left(self):
        users = {u["Name"]: u for u in self.org.all("User")}
        owned = {r["Name"]: r["OwnerId"] for kind in ("Account", "Opportunity") for r in self.org.all(kind)}
        self.assertEqual((users["Import Bot"]["IsActive"], owned["Fern Florists"]), (False, users["Import Bot"]["Id"]), "a system user, not a person")
        self.assertEqual(owned["Harbor first year"], users["Sam Reed"]["Id"], "a closed deal stays as it is")
        listed = {h.row["Name"] for h in self.crm.handovers()}
        self.assertFalse(listed & {"Fern Florists", "Harbor first year"})

    def test_stale_deals(self):
        self.assertEqual([(s.row["Name"], s.rep["Name"], s.days, s.question, s.owner_left) for s in self.crm.stale()], [
            ("Ridgeway pilot", "Bo Diaz", 24, "What is the new close date?", False),
            ("Quarry seats", "Lena Fox", 52, "No activity in 30 days. Is this still alive?", False),
            ("Old Mill pilot", "Sam Reed", 21, "No activity was ever logged. Is this still alive?", True),
        ])
        self.assertEqual([d["CloseDate"] for d in self.org.all("Opportunity") if d["Name"] == "Harbor add-on"], ["2026-12-21"], "closes today, so not stale")

    def test_duplicates(self):
        self.assertEqual([(t.row["Name"], t.other["Name"], t.how) for t in self.crm.twins()],
                         [("Brightwater", "Brightwater Inc.", "likely"), ("Fern Florists LLC", "Fern Florists", "possible")])
        self.assertEqual(self.accounts.count("Lakeside Partners"), 2, "one name, two websites, so two companies")
        alder = {a["Name"]: a for a in self.org.all("Account") if a["Name"].startswith("Alder")}
        self.assertEqual(alder["Alder Group Canada"]["ParentId"], alder["Alder Group"]["Id"], "linked on purpose")
        self.assertEqual(jobs.site(alder["Alder Group Canada"]["Website"]), jobs.site(alder["Alder Group"]["Website"]))

    def test_what_stays_behind(self):
        (left,) = self.crm.left_behind(self.crm.handovers()).values()
        self.assertEqual([(what, r["Name"]) for what, r in left],
                         [("contact", "Dee Moss"), ("contact", "Raj Bell"), ("lead", "Ira Voss"), ("task", "Send the new price")])


class PracticeServerTests(unittest.TestCase):
    def test_it_prints_the_two_settings_and_answers(self):
        p = subprocess.Popen([sys.executable, "-u", os.path.join(HERE, "fake_salesforce.py"), "--port", "0"], stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.stdout.close)
        try:
            lines = [p.stdout.readline().strip() for _ in range(2)]
            env = dict(line.removeprefix("export ").split("=", 1) for line in lines)
            with mock.patch.dict(os.environ, env):
                self.assertEqual(salesforce.connect().whoami()["org_name"], "Demo Org")
        finally:
            p.send_signal(signal.SIGINT)
            self.assertEqual(p.wait(10), 0)


if __name__ == "__main__":
    unittest.main()
