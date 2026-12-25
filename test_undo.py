"""Undo: gives a record back only when this tool moved it and nobody has touched it since. Salesforce normally refuses."""
import errno
import os
import unittest
from unittest import mock

import undo_record
from test_apply import ApplyCase


class UndoCase(ApplyCase):
    """Both of Ana's records were moved."""

    def setUp(self):
        super().setUp()
        self.approve()
        self.write()
        self.assertEqual((self.owner(self.deal_id), self.owner(self.acct)), (self.bo, self.mia), self.out)

    def allow(self):
        """The org setting and permission that let a record go back to someone whose login is off."""
        self.org.allow_inactive_owners = True

    def state(self, rid):
        last = {}
        for e in self.log():
            last.setdefault(e["id"], {}).update(e)
        return [e["state"] for e in last.values() if e["record"] == rid]


class UndoTests(UndoCase):
    def test_it_shows_what_it_would_do_first(self):
        said = self.undo()
        self.assertEqual((self.code, self.fake.writes), (0, []))
        self.assertIn(f"Copper ({self.acct}): Mia Berg -> Ana Ortiz\n", said)
        self.assertIn("Expect this to fail for 2 records: Ana Ortiz's login is off, and Salesforce refuses to give a record back to a login that "
                      "is off.", said)
        self.assertIn("Dry run. Nothing was written. 2 would go back.", said)
        self.assertIn("run the same command again with --write", said)

    def test_salesforce_refuses_and_the_record_stays_and_can_be_tried_again(self):
        said = self.undo("--write")
        self.assertEqual((self.code, self.owner(self.acct), self.owner(self.deal_id)), (1, self.mia, self.bo))
        self.assertIn(f"account {self.acct}: NOT UNDONE. Salesforce won't give a record to someone whose login is off", said)
        self.assertIn("It stays with its new owner. The old owner is still in the undo record, so you can try again.", said)
        self.assertIn("0 undone, 2 not undone.", said)
        for private in ("Ana", "Mia", "005"):
            self.assertNotIn(private, said)
        entry = next(e for e in self.log() if e.get("record") == self.acct)
        self.assertEqual((entry["old"], self.state(self.acct)), (self.ana, ["kept"]))
        self.org.get("User", self.ana)["IsActive"] = True  # someone turned the login on again
        self.undo("--write")
        self.assertEqual((self.code, self.owner(self.acct), self.owner(self.deal_id)), (0, self.ana, self.ana), self.out)

    def test_where_the_org_allows_it_the_records_go_back(self):
        self.allow()
        said = self.undo("--write")
        self.assertEqual((self.code, self.owner(self.acct), self.owner(self.deal_id)), (0, self.ana, self.ana), said)
        self.assertIn(f"Copper ({self.acct}): Mia Berg -> Ana Ortiz. Undone and checked.\n", said)
        self.assertIn("2 undone.", said)
        self.assertEqual((self.state(self.acct), self.state(self.deal_id)), (["undone"], ["undone"]))

    def test_a_second_undo_does_nothing(self):
        self.allow()
        self.undo("--write")
        self.assertIn("Nothing left to undo.", self.undo("--write"))
        self.assertEqual((self.code, self.fake.writes), (0, []))

    def test_what_a_person_did_since_is_left_alone(self):
        self.allow()
        self.org.get("Account", self.acct)["OwnerId"] = self.user("Cy")
        self.org.get("Opportunity", self.deal_id).update(IsClosed=True, IsWon=True)
        for flags in ((), ("--write",)):
            said = self.undo(*flags)
            self.assertEqual((self.code, self.fake.writes), (1, []))
            self.assertIn(f"account {self.acct}: NOT UNDONE. Someone gave it another owner since, so it's left alone.", said)
            self.assertIn(f"deal {self.deal_id}: NOT UNDONE. The deal was closed since, so it's left alone.", said)

    def test_a_record_that_is_hidden_or_deleted_stays_open_in_the_undo_record(self):
        self.allow()
        self.org.hide(self.acct)
        self.org.delete("Opportunity", self.deal_id)
        said = self.undo("--write")
        self.assertEqual((self.code, self.fake.writes, self.state(self.acct), self.state(self.deal_id)), (1, [], ["done"], ["done"]))
        self.assertEqual(said.count("It was deleted, or you can't see it, so there is no telling."), 2)
        self.org.hidden.clear()
        self.undo("--write")
        self.assertEqual(self.owner(self.acct), self.ana)

    def test_already_back_with_the_old_owner(self):
        self.org.get("Account", self.acct)["OwnerId"] = self.ana
        said = self.undo("--write", "--only", self.acct)
        self.assertEqual((self.code, self.fake.writes, self.state(self.acct)), (0, [], ["undone"]))
        self.assertIn("already back", said)

    def test_undo_then_apply_works_again(self):
        self.allow()
        self.undo("--write")
        self.apply("--write")
        self.assertEqual((self.code, self.owner(self.acct)), (0, self.mia), self.out)
        self.undo("--write")
        self.assertEqual((self.code, self.owner(self.acct)), (0, self.ana), self.out)

    def test_a_missing_file_is_not_created(self):
        code, said = self.run_cmd("undo", self.path("c/nope.jsonl"))
        self.assertEqual((code, os.path.exists(self.path("c/nope.jsonl"))), (1, False))
        self.assertIn("nope.jsonl", said)


class FoundTests(UndoCase):
    def test_a_move_salesforce_never_confirmed_is_left_for_a_person(self):
        self.allow()
        ridge = self.account("Ridge", self.ana)
        self.approve("Ridge")
        self.apply()
        self.fake.answer_next("PATCH", 503, "busy")  # nothing was written
        self.apply("--write")
        self.org.get("Account", ridge)["OwnerId"] = self.mia  # the same user does it by hand
        for flags in ((), ("--write",), ("--write",)):
            said = self.undo(*flags)
            self.assertEqual((self.code, self.fake.writes), (1, []), said)
            self.assertIn(f"account {ridge}: LEFT FOR YOU. Salesforce never confirmed that this tool moved it, so someone may have done it by hand. "
                          "Look at the record.", said)
            self.assertIn("1 left for you", said)


class ScopeTests(UndoCase):
    """The record grows every week, so undo covers the last plan unless told otherwise."""

    def setUp(self):
        super().setUp()
        self.allow()
        self.ridge = self.account("Ridge", self.ana)
        self.approve("Ridge")
        self.write()

    def owners(self):
        return [self.owner(r) for r in (self.acct, self.deal_id, self.ridge)]

    def test_only_the_last_plan(self):
        said = self.undo("--write")
        self.assertEqual((self.code, self.owners()), (0, [self.mia, self.bo, self.ana]))
        self.assertIn("2 moves from earlier plans were left out. Add --all for those too, or --only with record ids.", said)
        self.undo("--write")
        self.assertEqual(self.fake.writes, [], "a second undo doesn't go on to the plan before")
        self.assertIn("Nothing left to undo from the last plan.", self.out)

    def test_every_plan(self):
        self.undo("--write", "--all")
        self.assertEqual((self.code, self.owners()), (0, [self.ana] * 3), self.out)

    def test_records_by_id_from_any_plan(self):
        self.undo("--write", "--only", self.acct[:15])
        self.assertEqual((self.code, self.owners()), (0, [self.ana, self.bo, self.mia]), self.out)

    def test_an_id_that_is_not_in_the_record(self):
        for rid in ("x", self.org.new_id("Account")):
            self.assertIn("has no move of", self.undo("--write", "--only", rid))
            self.assertEqual((self.code, self.fake.writes), (1, []))

    def test_a_record_that_moved_twice_goes_back_step_by_step(self):
        self.org.get("User", self.mia).update(IsActive=False, ManagerId=self.bo)
        self.approve("Copper")
        self.write()
        self.assertEqual(self.owner(self.acct), self.bo, self.out)
        self.undo("--write", "--all")
        self.assertEqual((self.code, self.owner(self.acct)), (0, self.ana), self.out)


class UnknownUndoTests(UndoCase):
    """Undo is a write too: saved before it is sent, looked up when the answer is lost, never sent again blind."""

    def setUp(self):
        super().setUp()
        self.allow()

    def one(self):
        return self.undo("--write", "--only", self.acct)

    def test_the_intent_is_saved_before_the_write(self):
        seen = []
        self.fake.on_write = lambda: seen.append(self.state(self.acct))
        self.one()
        self.assertEqual((seen, self.state(self.acct)), ([["undoing"]], ["undone"]))

    def test_a_lost_answer_is_looked_up(self):
        self.fake.drop_next("PATCH")
        said = self.one()
        self.assertEqual((self.code, len(self.fake.writes), self.state(self.acct)), (0, 1, ["undone"]), said)

    def test_a_write_that_can_still_land_stops_undo_and_apply(self):
        self.fake.hold_next("PATCH")
        said = self.undo("--write")
        self.assertEqual((self.code, self.fake.writes, self.state(self.acct), self.state(self.deal_id)), (1, [], ["undoing"], ["done"]))
        self.assertIn(f"account {self.acct}: UNKNOWN. ", said)
        self.assertIn("may still finish", said)
        for run in (lambda: self.undo("--write"), lambda: self.apply("--write")):
            run()
            self.assertEqual((self.code, self.fake.writes), (1, []), self.out)
            self.assertIn(f"UNKNOWN: account {self.acct}. An earlier run got no clear answer", self.out)
        self.fake.land()
        self.undo("--write")
        self.assertEqual((self.code, self.state(self.acct), self.owner(self.deal_id)), (0, ["undone"], self.ana), self.out)

    def test_one_that_never_landed_can_be_tried_again_after_the_wait(self):
        self.fake.answer_next("PATCH", 503, "busy")
        self.one()
        with mock.patch.object(undo_record, "WAIT", 0):
            said = self.one()
        self.assertEqual((self.code, self.owner(self.acct), self.state(self.acct)), (0, self.ana, ["undone"]), said)
        self.assertIn("0 found in Salesforce, 1 not written, 0 unknown", said)

    def test_a_person_who_changed_it_during_the_wait_is_respected(self):
        self.fake.answer_next("PATCH", 503, "busy")
        self.one()
        self.org.get("Account", self.acct)["OwnerId"] = self.user("Cy")
        with mock.patch.object(undo_record, "WAIT", 0):
            said = self.one()
        self.assertEqual((self.code, self.fake.writes, self.state(self.acct)), (1, [], ["kept"]))
        self.assertIn("Someone gave it another owner since", said)

    def test_a_record_that_went_out_of_sight_stays_open(self):
        self.fake.on_write = lambda: self.org.hide(self.acct)
        self.fake.drop_next("PATCH")
        self.one()
        self.assertEqual((self.code, self.state(self.acct)), (1, ["undoing"]))

    def test_automation_that_gives_it_to_someone_else_at_once(self):
        real = self.fake.change

        def change(*args):
            real(*args)
            self.org.get("Account", self.acct)["OwnerId"] = self.bo
        self.fake.change = change
        said = self.one()
        self.assertEqual((self.code, self.state(self.acct)), (1, ["kept"]))
        self.assertIn("NOT UNDONE. Salesforce took the change, but the record doesn't show the old owner. Look at the record.", said)

    def test_a_dry_run_sends_nothing_after_an_unfinished_undo(self):
        self.fake.hold_next("PATCH")
        self.one()
        self.undo()
        self.assertEqual((self.code, self.fake.writes), (1, []))
        self.assertIn("UNKNOWN", self.out)

    def test_a_full_disk_after_the_write(self):
        real, calls = os.fsync, []

        def fsync(f):
            calls.append(f)
            if len(calls) == 2:
                raise OSError(errno.ENOSPC, "No space left on device")
            real(f)
        with mock.patch.object(os, "fsync", fsync):
            said = self.one()
        self.assertEqual((self.code, self.owner(self.acct)), (1, self.ana))
        self.assertIn("Salesforce made the change, but it isn't in the undo record.", said)
        self.assertNotIn("NOT UNDONE", said)
        self.one()
        self.assertEqual((self.code, self.fake.writes, self.state(self.acct)), (0, [], ["undone"]))


class UndoReadBackTests(UndoCase):
    """Salesforce said yes, but the record can't be read again. That's not "not undone", and not checked either."""

    def setUp(self):
        super().setUp()
        self.allow()

    def test_it_stays_open_until_someone_can_look(self):
        for hide in (lambda: self.fake.answer_next("GET", 503, "busy"), lambda: self.org.hide(self.acct)):
            with self.subTest():
                self.org.get("Account", self.acct)["OwnerId"] = self.mia
                self.approve_again()
                self.fake.on_write = hide
                said = self.undo("--write", "--only", self.acct)
                self.fake.on_write = lambda: None
                self.assertEqual((self.code, self.state(self.acct)[-1]), (1, "undoing"), said)
                self.assertIn("UNKNOWN. Salesforce took the change, but the record can't be read again to check it.", said)
                self.assertNotIn("NOT UNDONE", said)
                self.org.hidden.clear()
                self.undo("--write", "--only", self.acct)
                self.assertEqual((self.code, self.fake.writes, self.state(self.acct)[-1]), (0, [], "undone"), self.out)

    def approve_again(self):
        """Move the account once more if an earlier round gave it back."""
        if self.state(self.acct)[-1] == "undone":
            self.org.get("Account", self.acct)["OwnerId"] = self.ana
            self.apply("--write")
            self.assertEqual(self.code, 0, self.out)


class SideEffectTests(UndoCase):
    """Undo is watched like apply: the owner, a deal's stage, amount and close date, and who owns an account's open deals."""

    def setUp(self):
        super().setUp()
        self.allow()

    def undone_with(self, rid, change, words):
        real = self.fake.change
        self.fake.change = lambda *args: real(*args) or change()
        said = self.undo("--write", "--only", rid)
        self.assertEqual((self.code, self.owner(rid), self.state(rid)), (1, self.ana, ["undone"]), said)
        self.assertIn(f"{rid}: UNDONE BUT NOT CHECKED: {words}. Automation in your org may have done this. Look at the record.", said)
        self.assertIn("0 undone, 1 not checked.", said)

    def test_automation_that_moves_an_accounts_open_deals(self):
        side = self.deal("Side deal", self.acct, self.bo)
        self.undone_with(self.acct, lambda: self.org.get("Opportunity", side).update(OwnerId=self.ana), "1 of its open deals changed owner too")

    def test_automation_that_changes_the_deal(self):
        self.undone_with(self.deal_id, lambda: self.org.get("Opportunity", self.deal_id).update(Amount=1.0), "its amount changed")

    def test_a_deal_closed_while_it_was_being_checked(self):
        real = self.fake.rest

        def rest(method, path, body):
            out = real(method, path, body)
            if "FROM+User" in path:
                self.org.get("Opportunity", self.deal_id)["IsClosed"] = True
            return out
        self.fake.rest = rest
        said = self.undo("--write", "--only", self.deal_id)
        self.assertEqual((self.code, self.fake.writes, self.state(self.deal_id)), (1, [], ["done"]), said)


if __name__ == "__main__":
    unittest.main()
