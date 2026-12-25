"""The undo record: saved before each write, finished after it, and never trusted when it's damaged.

Partly from test_fix_apply.py and test_fix_undo.py in github.com/derrtaderr/funnel-leak-report.
"""
import errno
import json
import os
import unittest
from unittest import mock

import undo_record
from test_apply import ApplyCase


class RecordTests(ApplyCase):
    def setUp(self):
        super().setUp()
        self.approve("Copper")

    def test_it_is_there_before_the_write_and_finished_after(self):
        seen = []
        self.fake.on_write = lambda: seen.extend(self.log())
        self.write()
        self.assertEqual(self.code, 0, self.out)
        self.assertEqual([(e["state"], e["record"], e["old"], e["new"], e["user"], e["org"]) for e in seen],
                         [("writing", self.acct, self.ana, self.mia, self.org.user_id, self.org.id)])
        self.assertEqual([e.get("state") for e in self.log()], ["writing", "done", None])
        self.assertTrue(self.log()[-1]["verified"])
        self.assertIn(f"Undo record: {self.path('c/undo.jsonl')}", self.out)

    def test_it_is_forced_to_disk_before_salesforce_is_asked(self):
        order, real = [], os.fsync
        self.fake.on_write = lambda: order.append("write")

        def fsync(f):
            order.append("disk")
            real(f)
        with mock.patch.object(os, "fsync", fsync):
            self.write()
        self.assertEqual((order[order.index("write") - 1], order[order.index("write") + 1]), ("disk", "disk"))

    def test_it_holds_ids_only_and_only_you_can_read_it(self):
        self.write()
        with open(self.path("c/undo.jsonl")) as f:
            text = f.read()
        for private in ("Ana", "Mia", "Copper", "demo.example", self.org.token):
            self.assertNotIn(private, text)
        self.assertEqual(os.stat(self.path("c/undo.jsonl")).st_mode & 0o077, 0)

    def test_no_record_means_no_write(self):
        self.apply()
        self.apply("--write", "--undo-file", self.path("no/such/folder/undo.jsonl"))
        self.assertEqual((self.code, self.fake.writes), (1, []))

    def test_a_refused_write_is_recorded_as_not_written(self):
        self.fake.answer_next("PATCH", 400, [{"errorCode": "UNABLE_TO_LOCK_ROW", "message": "busy", "fields": []}])
        self.write()
        self.assertEqual([e["state"] for e in self.log()], ["writing", "not written"])

    def test_a_row_that_was_skipped_leaves_no_record(self):
        self.apply()
        self.org.get("Account", self.acct)["OwnerId"] = self.bo
        self.apply("--write")
        self.assertEqual(self.log(), [])


class DiskTests(ApplyCase):
    """A full disk, at each moment a line is saved."""

    def full_disk_on_save(self, n):
        self.approve("Copper")
        self.apply()
        real, calls = os.fsync, []

        def fsync(f):
            calls.append(f)
            if len(calls) == n:
                raise OSError(errno.ENOSPC, "No space left on device")
            real(f)
        with mock.patch.object(os, "fsync", fsync):
            self.apply("--write")
        self.assertEqual(self.code, 1)
        self.assertIn("Couldn't save", self.out)
        self.assertIn("No space left", self.out)

    def test_before_the_write(self):
        self.full_disk_on_save(2)  # the first is the folder of the new file
        self.assertEqual(self.fake.writes, [])

    def test_after_the_write(self):
        self.full_disk_on_save(3)
        self.assertEqual(self.owner(self.acct), self.mia)
        self.assertIn("Salesforce made the change, but it isn't in the undo record.", self.out)
        self.assertNotIn("NOT DONE", self.out)

    def test_after_the_check(self):
        self.full_disk_on_save(4)
        self.assertIn("MOVED BUT NOT CHECKED", self.out)


class OwnFileTests(ApplyCase):
    def setUp(self):
        super().setUp()
        self.approve()
        self.apply()

    def put(self, text):
        with open(self.path("c/undo.jsonl"), "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode())

    def lines(self):
        with open(self.path("c/undo.jsonl"), encoding="utf-8") as f:
            return f.read().splitlines()

    def refused(self, *words):
        self.apply("--write")
        self.assertEqual((self.code, self.fake.writes), (1, []), self.out)
        for w in words:
            self.assertIn(w, self.out)

    def test_two_runs_at_once_are_refused(self):
        held = undo_record.UndoLog(self.path("c/undo.jsonl"), self.org.id)
        self.refused("Another run is already using")
        held.close()
        self.apply("--write")
        self.assertEqual(self.code, 0, self.out)

    def test_a_record_from_another_org(self):
        self.apply("--write")
        self.put("\n".join(self.lines()).replace(self.org.id, "00D000000000001EAA"))
        self.refused("belongs to another Salesforce org")

    def test_a_file_that_is_something_else(self):
        for text in ("name,phone\nx,1\n", "[1]\n", '{"a": 1}\n', "null\n", b"\xff\xfe"):
            with self.subTest(text=text):
                self.put(text)
                self.refused("isn't an undo record made by this tool")

    def test_a_line_cut_short_by_a_crash_loses_nothing_while_its_write_is_known(self):
        self.apply("--write")
        first = self.log()[0]["id"]
        with open(self.path("c/undo.jsonl"), "a") as f:
            f.write('{"id": "' + first + '", "sta')
        self.apply("--write")
        self.assertEqual((self.code, len(self.lines())), (0, 7), self.out)
        self.apply("--write")
        self.assertEqual(self.code, 0, self.out)

    def test_a_write_nobody_can_read_back_is_said_and_never_exit_0(self):
        self.apply("--write")
        good = self.lines()
        first = [x for x in good if json.loads(x)["id"] == json.loads(good[0])["id"]]
        for damaged in ([x[:20] for x in first], first[1:], [first[0], "\0" * 40, *first[1:]], [first[0].replace(self.deal_id, "006x"), *first[1:]],
                        [first[0].replace('"writing"', '"odd"')], [first[0].replace('"plan": "', '"plna": "'), *first[1:]]):
            with self.subTest(damaged=damaged[0][:40]):
                self.put("\n".join(damaged + good[3:]) + "\n")
                self.apply("--write")
                self.assertEqual((self.code, self.fake.writes), (1, []), self.out)
                self.assertIn("1 record in", self.out)
                self.assertIn("can't be read, so a write may be missing from it. Check the records you approved by hand.", self.out)

    def test_a_file_saved_by_a_text_editor_still_works(self):
        self.apply("--write")
        self.put("\ufeff" + "\r\n".join(self.lines()) + "\r\n")
        self.apply("--write")
        self.assertEqual(self.code, 0, self.out)
        self.assertNotIn("can't be read", self.out)


if __name__ == "__main__":
    unittest.main()
