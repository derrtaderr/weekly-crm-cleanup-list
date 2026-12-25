"""The files the tool writes and reads back. Partly from test_fix_export.py in github.com/derrtaderr/funnel-leak-report."""
import csv
import errno
import io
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
        for bad in ("=1+1", "+1+cmd", "-2+3", "@SUM(A1)", "  =1", "\uff1d1"):
            self.assertEqual(files.safe_cell(bad), "'" + bad)
        for fine in ("Acme", "a=b", "-500.0", "+15", "", "2026-01-01", "Lee; Co", "a\tb", "a, -b", "say \"=1\""):
            self.assertEqual(files.safe_cell(fine), fine)
        self.assertEqual(files.safe_cell(None), "")

    def test_a_formula_after_a_place_where_a_spreadsheet_may_split(self):
        for bad, safe in (("Acme;=1+1;x", "Acme;'=1+1;x"), ("a\t@b", "a\t'@b"), ("a\n-1", "a\n'-1"), ("a\r+1", "a\r'+1"), ("a; \uff1d1", "a;' \uff1d1"),
                          ('a;"=1"', 'a;\'"=1"'), ("a;\t=1", "a;'\t'=1"), ("\t=1", "\t'=1")):
            with self.subTest(bad=bad):
                self.assertEqual(files.safe_cell(bad), safe)
                self.assertEqual(files.safe_cell(safe), safe, "a second time changes nothing")


class SaveTests(FileCase):
    def test_no_cell_is_a_formula_whatever_a_spreadsheet_splits_on(self):
        starts = [f"{split}{gap}{sign}1+1" for split in ("", "x;", "x\t", "x\n", "x\r\n", "x,", ";;", '";', "\t;") for gap in ("", " ", '"', '" "', "\n", "\u00a0")
                  for sign in ("=", "+", "-", "@", "\uff1d")]
        for end in ("", ";x", ";", '"', '";'):
            files.save_csv(self.path, ["name", "why", "x"], [[start + end] * 3 for start in starts])
            with open(self.path, encoding="utf-8-sig", newline="") as f:
                text = f.read()
            for mark in ";\t,":
                cells = [c for row in csv.reader(io.StringIO(text, newline=""), delimiter=mark) for c in row]
                self.assertEqual([c for c in cells if c.strip()[:1] in tuple("=+-@\uff1d")], [], repr(mark))

    def test_a_saved_file_reads_back_the_same(self):
        files.save_csv(self.path, ["name", "why"], [["Zoë, Ltd", None], ["=cmd", 'say "hi"\nthere']])
        self.assertEqual(files.read_csv(self.path, ["name"], ""), [
            (2, {"name": "Zoë, Ltd", "why": ""}), (4, {"name": "'=cmd", "why": 'say "hi"\nthere'})])

    def test_a_cell_another_country_would_split_is_quoted(self):
        files.save_csv(self.path, ["name", "why"], [["Lee; Co", "a\tb"], ["plain", " x"], ['say "hi"', "a,b"], ["a\nb", None]])
        with open(self.path, encoding="utf-8-sig", newline="") as f:
            self.assertEqual(f.read(), 'name,why\r\n"Lee; Co","a\tb"\r\nplain, x\r\n"say ""hi""","a,b"\r\n"a\nb",\r\n')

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


class SpreadsheetTests(FileCase):
    """What a spreadsheet does to a file between saving and reading."""

    def test_semicolons_and_tabs(self):
        for mark in (b";", b"\t"):
            self.put(b"approve" + mark + b"name\r\nyes" + mark + b"\"Lee; Co\"\r\n")
            self.assertEqual(files.read_csv(self.path, ["approve"], ""), [(2, {"approve": "yes", "name": "Lee; Co"})])

    def test_blank_rows_are_left_out(self):
        self.put(b"approve,name\r\n,\r\n , \r\n\r\nyes,Acme\r\n,,,,\r\n")
        self.assertEqual([r["name"] for _, r in files.read_csv(self.path, ["approve"], "")], ["Acme"])

    def test_a_cell_that_is_too_long_is_a_plain_line(self):
        self.put(b"a,b\n1,2\n1," + b"x" * 200000 + b"\n")
        self.assertRegex(self.problem(files.read_csv, self.path, ["a"], ""), r"plan.csv line 3 can't be read: field larger than field limit")

    def test_a_missing_column_is_named(self):
        self.put(b"approve\r\nyes\r\n")
        self.assertIn("no name column. Run list again.", self.problem(files.read_csv, self.path, ["approve", "name"], "Run list again."))
        self.put(b"")
        self.assertIn("no approve column", self.problem(files.read_csv, self.path, ["approve"], ""))

    def test_an_older_text_format_says_how_to_save_it(self):
        self.put(b"approve,name\r\nyes,Zo\xeb\r\n")
        self.assertIn("CSV UTF-8", self.problem(files.read_csv, self.path, ["approve"], ""))


if __name__ == "__main__":
    unittest.main()
