"""Undo: gives a record back only when this tool moved it and nobody has touched it since. Salesforce normally refuses."""
import os
import unittest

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


if __name__ == "__main__":
    unittest.main()
