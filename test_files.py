"""The files the tool writes and reads back. Partly from test_fix_export.py in github.com/derrtaderr/funnel-leak-report."""
import errno
import os
import shutil
import tempfile
import unittest
from unittest import mock

import files
from salesforce import Problem


class FileCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = os.path.join(self.dir, "plan.csv")

    def put(self, data):
        with open(self.path, "wb") as f:
            f.write(data)

    def problem(self, call, *args):
        with self.assertRaises(Problem) as c:
            call(*args)
        return str(c.exception)


class SafeCellTests(unittest.TestCase):
    def test_only_text_that_starts_like_a_formula_changes(self):
        for bad in ("=1+1", "+1+cmd", "-2+3", "@SUM(A1)", "\t=1", "\r=1", "  =1", "\uff1d1"):
            self.assertEqual(files.safe_cell(bad), "'" + bad)
        for fine in ("Acme", "a=b", "-500.0", "+15", "", "2026-01-01"):
            self.assertEqual(files.safe_cell(fine), fine)
        self.assertEqual(files.safe_cell(None), "")


class SaveTests(FileCase):
    def test_a_saved_file_reads_back_the_same(self):
        files.save_csv(self.path, ["name", "why"], [["Zoë, Ltd", None], ["=cmd", 'say "hi"\nthere']])
        self.assertEqual(files.read_csv(self.path, ["name"], ""), [
            (2, {"name": "Zoë, Ltd", "why": ""}), (4, {"name": "'=cmd", "why": 'say "hi"\nthere'})])

    def test_a_failure_leaves_the_old_file_and_no_half_file(self):
        self.put(b"old")
        with mock.patch.object(os, "replace", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            self.assertIn("No space left", self.problem(files.save, self.path, "new"))
        self.assertEqual(os.listdir(self.dir), ["plan.csv"])
        with open(self.path) as f:
            self.assertEqual(f.read(), "old")

    def test_only_you_can_read_it(self):
        files.save(self.path, "x")
        self.assertEqual(os.stat(self.path).st_mode & 0o077, 0)


if __name__ == "__main__":
    unittest.main()
