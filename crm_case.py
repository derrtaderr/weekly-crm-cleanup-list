"""Shared setup for the tests: a stand-in Salesforce, its settings and a temp folder."""
import contextlib
import csv
import datetime as dt
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import cleanup
import fake_salesforce as fs
import jobs
import salesforce

TODAY = dt.date(2026, 12, 21)


class CrmCase(unittest.TestCase):
    def setUp(self):
        self.org = fs.Org()
        self.fake = fs.FakeSalesforce(self.org)
        self.addCleanup(self.fake.close)
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        env = mock.patch.dict(os.environ, {"SF_INSTANCE_URL": self.fake.url, "SF_ACCESS_TOKEN": self.org.token})
        env.start()
        self.addCleanup(env.stop)

    def path(self, name):
        return os.path.join(self.dir, name)

    def user(self, name, **kw):
        return self.org.add("User", Name=name, **kw)

    def gone(self, name, **kw):
        """Someone whose login is off."""
        return self.user(name, IsActive=False, **kw)

    def account(self, name, owner=None, **kw):
        return self.org.add("Account", Name=name, OwnerId=owner, **kw)

    def deal(self, name, account=None, owner=None, **kw):
        return self.org.add("Opportunity", **{"Name": name, "AccountId": account, "OwnerId": owner, "CloseDate": "2027-02-01", **kw})

    def read(self):
        return jobs.Crm(salesforce.connect(), TODAY)

    def run_cmd(self, *argv):
        """Run a command. Returns (exit code, everything it printed)."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cleanup.main([str(a) for a in argv])
        self.assertNotIn(self.org.token, out.getvalue(), "the token was printed")
        return code, out.getvalue()

    def list(self, today=TODAY):
        self.code, self.out = self.run_cmd("list", "--out", self.path("c"), "--today", today)
        return self.out

    def text(self, name):
        with open(self.path(f"c/{name}"), encoding="utf-8-sig") as f:
            return f.read()

    def rows(self, name="owner_plan.csv"):
        with open(self.path(f"c/{name}"), newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))

    def approve(self, *names, word="yes", new_owner=None):
        """Make a plan and type a word next to these records, or next to all of them."""
        self.list()
        self.assertEqual(self.code, 0, self.out)
        rows = self.rows()
        for r in rows:
            if not names or r["name"] in names:
                r["approve"] = word
                r["new_owner"] = r["new_owner"] if new_owner is None else new_owner
        self.write_plan(rows)
        return rows

    def write_plan(self, rows):
        with open(self.path("c/owner_plan.csv"), "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, list(rows[0]))
            w.writeheader()
            w.writerows(rows)

    def apply(self, *flags):
        self.fake.writes.clear()
        self.code, self.out = self.run_cmd("apply", self.path("c/owner_plan.csv"), *flags)
        return self.out

    def owner(self, rid):
        return self.org.get(salesforce.kind_of(rid), rid)["OwnerId"]

    def write(self):
        """Look at the dry run, then write."""
        self.apply()
        return self.apply("--write")

    def log(self):
        with open(self.path("c/undo.jsonl"), encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def undo(self, *flags):
        self.fake.writes.clear()
        self.code, self.out = self.run_cmd("undo", self.path("c/undo.jsonl"), *flags)
        return self.out
