"""Shared setup for the tests: a stand-in Salesforce, its settings and a temp folder."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

import fake_salesforce as fs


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
