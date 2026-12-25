"""Writes with no clear answer, and runs that died halfway. A write is never sent again blind.

Partly from test_fix_apply.py in github.com/derrtaderr/funnel-leak-report.
"""
import datetime as dt
import json
import os
import unittest
from unittest import mock

import salesforce
import undo_record
from test_apply import ApplyCase


class Crash(BaseException):
    """The program dying on the spot: nothing in the tool catches this."""


OOPS = [{"errorCode": "UNKNOWN_EXCEPTION", "message": "oops", "fields": []}]


class UnknownCase(ApplyCase):
    def setUp(self):
        super().setUp()
        self.approve()
        self.apply()  # the dry run

    def states(self):
        last = {}
        for e in self.log():
            last[e["id"]] = e.get("state", last.get(e["id"]))
        return list(last.values())

    def much_later(self):
        """Pretend the wait after an unknown write is over."""
        over = mock.patch.object(undo_record, "WAIT", 0)
        over.start()
        self.addCleanup(over.stop)

    def die_in(self, name):
        """Run apply and die on entering this part of the connection."""
        with mock.patch.object(salesforce.Salesforce, name, side_effect=Crash), self.assertRaises(Crash):
            self.apply("--write")

    def die_after_the_write(self):
        real = undo_record.UndoLog.write

        def write(log, eid, **fields):
            if fields.get("state") == "done":
                raise Crash
            return real(log, eid, **fields)
        with mock.patch.object(undo_record.UndoLog, "write", write), self.assertRaises(Crash):
            self.apply("--write")


class NoClearAnswerTests(UnknownCase):
    def test_a_write_that_landed_is_found_by_looking(self):
        for lose in (lambda: self.fake.drop_next("PATCH"), lambda: self.fake.break_after("PATCH", 500, OOPS),
                     lambda: self.fake.break_after("PATCH", 503, "<html>busy"), lambda: self.fake.break_after("PATCH", 200, "x", cut=True)):
            with self.subTest():
                self.org.get("Opportunity", self.deal_id)["OwnerId"] = self.org.get("Account", self.acct)["OwnerId"] = self.ana
                lose()
                self.apply("--write")
                self.assertEqual((self.code, len(self.fake.writes), self.owner(self.deal_id)), (0, 2, self.bo), self.out)
                self.assertIn("Found with the new owner after Salesforce gave no clear answer. Someone may have done it by hand, so undo will "
                              "leave it to you.", self.out)
                self.assertIn("1 moved, 1 found.", self.out)
                self.assertTrue(self.log()[-4]["found"])
                os.unlink(self.path("c/undo.jsonl"))

    def test_a_write_that_can_still_land_stops_the_run(self):
        self.fake.hold_next("PATCH")
        self.apply("--write")
        self.assertEqual((self.code, len(self.fake.writes), self.states()), (1, 0, ["writing"]))
        until = (dt.datetime.fromisoformat(self.log()[-1]["at"]).astimezone() + dt.timedelta(minutes=10, seconds=59)).strftime("%H:%M")
        for words in (f"Line 2, deal {self.deal_id}: UNKNOWN. ", "The write may or may not have happened, and may still finish.",
                      f"Wait until {until} and run the same command again. It looks before it writes.", "1 row was not tried", "1 unknown"):
            self.assertIn(words, self.out)

    def test_running_again_too_soon_writes_nothing(self):
        self.fake.hold_next("PATCH")
        self.apply("--write")
        self.apply("--write")
        self.assertEqual((self.code, self.fake.writes), (1, []))
        self.assertIn(f"UNKNOWN: deal {self.deal_id}. An earlier run got no clear answer, and the write may still finish. Wait until", self.out)
        self.assertIn("Nothing was written.", self.out)
        self.fake.land()
        self.fake.writes.clear()
        self.apply("--write")
        self.assertEqual((self.code, self.fake.writes, self.owner(self.deal_id)), (0, [("Account", self.acct, {"OwnerId": self.mia})], self.bo), self.out)
        self.assertIn("An earlier run left 1 unfinished: 1 found in Salesforce, 0 not written, 0 unknown.", self.out)

    def test_after_the_wait_it_is_written_again(self):
        self.fake.answer_next("PATCH", 503, "busy")
        self.apply("--write")
        self.much_later()
        self.apply("--write")
        self.assertEqual((self.code, self.owner(self.deal_id), self.states()), (0, self.bo, ["not written", "done", "done"]), self.out)

    def test_the_wait_is_as_long_as_salesforce_can_take(self):
        self.fake.answer_next("PATCH", 503, "busy")
        self.apply("--write")
        entry = self.log()[0]
        for minutes, unknown in ((9, True), (11, False)):
            sent = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)
            with open(self.path("c/undo.jsonl"), "w") as f:
                f.write(json.dumps({**entry, "at": sent.isoformat(timespec="seconds")}) + "\n")
            self.apply("--write")
            self.assertEqual("UNKNOWN" in self.out, unknown, self.out)

    def test_no_answer_and_no_way_to_check(self):
        self.fake.drop_next("PATCH")
        self.fake.on_write = lambda: self.fake.answer_next("GET", 503, "busy")
        self.apply("--write")
        self.assertEqual((self.code, self.states()), (1, ["writing"]))
        self.assertIn("UNKNOWN", self.out)
        self.fake.on_write = lambda: None
        self.apply("--write")
        self.assertEqual((self.code, len(self.fake.writes)), (0, 1), self.out)

    def test_the_message_names_the_undo_record_to_keep_using(self):
        # A plan moved to another folder would start a new record, which knows nothing of the wait.
        self.fake.hold_next("PATCH")
        for _ in range(2):  # the run it happens in, and the next one
            self.apply("--write")
            self.assertIn(f"Keep using this undo record until it's settled: --undo-file \"{self.path('c/undo.jsonl')}\"", self.out)

    def test_a_row_that_keeps_failing_can_be_left_out(self):
        self.fake.answer_next("PATCH", 500, OOPS)
        self.apply("--write")
        self.assertIn("If the same row fails again, clear its yes, look at a new dry run and carry on with the others.", self.out)
        self.write_plan([{**r, "approve": "yes" if r["record_id"] == self.acct else ""} for r in self.rows()])
        self.much_later()
        self.write()
        self.assertEqual((self.code, self.owner(self.acct), self.owner(self.deal_id)), (0, self.mia, self.ana), self.out)


    def test_the_time_it_names_is_never_too_early(self):
        log = undo_record.UndoLog(self.path("x.jsonl"), self.org.id)
        self.addCleanup(log.close)
        for second, minute in ((0, "10"), (1, "11"), (59, "11")):
            log.entries["a"] = {"at": dt.datetime(2026, 12, 21, 9, 0, second).astimezone().isoformat()}
            self.assertEqual(log.wait_until("a"), f"Wait until 09:{minute}")


class CrashTests(UnknownCase):
    def test_dying_between_the_write_and_the_record(self):
        self.die_after_the_write()
        self.assertEqual(self.states(), ["writing"])
        self.apply("--write")
        self.assertEqual((self.code, len(self.fake.writes), self.states()), (0, 1, ["done", "done"]), self.out)

    def test_dying_before_the_write(self):
        self.die_in("set_owner")
        self.much_later()
        self.apply("--write")
        self.assertEqual((self.code, self.states()), (0, ["not written", "done", "done"]), self.out)

    def test_a_record_someone_reassigned_after_the_crash_is_left_alone(self):
        self.die_in("set_owner")
        self.org.get("Opportunity", self.deal_id)["OwnerId"] = self.user("Cy")
        self.much_later()
        self.apply("--write")
        self.assertEqual(self.states(), ["not written", "done"])
        self.assertIn("1 moved, 1 skipped.", self.out)

    def test_ctrl_c_is_one_plain_line(self):
        with mock.patch.object(salesforce.Salesforce, "set_owner", side_effect=KeyboardInterrupt):
            self.apply("--write")
        self.assertEqual(self.code, 130)
        self.assertIn("Stopped. Run the same command again to pick up where it left off.", self.out)


class OutOfReachTests(UnknownCase):
    """A write that was never settled, on a record that is gone or out of sight. It may hold up that record and nothing else."""

    def next_week(self, *names):
        self.much_later()
        self.approve(*names)
        self.write()

    def test_a_record_that_was_deleted_or_merged_since_is_settled_from_the_recycle_bin(self):
        for die, state in ((self.die_after_the_write, "done"), (lambda: self.die_in("set_owner"), "not written")):
            with self.subTest(state=state):
                deal = self.org.get("Opportunity", self.deal_id)
                deal.update(OwnerId=self.ana, IsDeleted=False)
                self.org.get("Account", self.acct)["OwnerId"] = self.ana
                self.approve()
                self.apply()
                die()
                deal["IsDeleted"] = True
                self.next_week("Copper")
                self.assertEqual((self.code, self.states()), (0, [state, "done"]), self.out)
                self.assertNotIn("UNKNOWN", self.out)
                self.write()
                self.assertNotIn("earlier run", self.out, "it is settled for good")
                os.unlink(self.path("c/undo.jsonl"))

    def test_someone_else_can_settle_it(self):
        self.die_after_the_write()
        self.org.user_id = self.user("Second Admin")
        self.apply("--write")
        self.assertEqual((self.code, self.states()), (0, ["done", "done"]), self.out)

    def test_a_hidden_record_holds_up_only_itself(self):
        self.die_after_the_write()
        self.org.hide(self.deal_id)
        self.next_week("Copper")
        self.assertEqual((self.code, self.states(), self.owner(self.acct)), (0, ["writing", "done"], self.mia), self.out)
        self.assertIn(f"UNKNOWN: deal {self.deal_id}. An earlier run got no clear answer, and you can't see the record, or it was deleted for good. Only "
                      "this record is held up. Run this as a user who can see it. If it was deleted for good, there is nothing left to do.", self.out)
        self.org.hidden.clear()
        self.write()
        self.assertEqual((self.code, self.states()), (0, ["done", "done"]), self.out)

    def test_a_row_for_the_held_up_record_is_not_written(self):
        self.die_in("set_owner")
        self.much_later()
        real = self.fake.rest
        self.fake.rest = lambda *a: self.org.hidden.clear() or real(*a)  # seen again right after it was looked for
        with mock.patch.object(undo_record, "owner_of", lambda *a: None):
            self.apply("--write")
        self.assertEqual((self.code, self.owner(self.deal_id), self.owner(self.acct)), (1, self.ana, self.mia), self.out)
        self.assertIn(f"Line 2, deal {self.deal_id}: UNKNOWN. An earlier write to it was never settled, so it's left alone.", self.out)
        self.assertIn("1 moved, 1 unknown.", self.out)


if __name__ == "__main__":
    unittest.main()
