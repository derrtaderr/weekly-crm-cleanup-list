"""Shared setup for the tests: a stand-in Salesforce, its settings and a temp folder."""
import datetime as dt
import os
import shutil
import tempfile
import unittest
from unittest import mock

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
