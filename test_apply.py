"""Apply: only approved rows, only after a dry run, only the owner, and each one read back."""
import os
import subprocess
import sys
import unittest

import cleanup
from crm_case import CrmCase


class ApplyCase(CrmCase):
    """Ana left. Her deal goes to the account's owner, her account to her manager."""

    def setUp(self):
        super().setUp()
        self.mia, self.bo = self.user("Mia Berg", Email="mia@demo.example"), self.user("Bo Diaz", Email="bo@demo.example")
        self.ana = self.gone("Ana Ortiz", ManagerId=self.mia)
        self.deal_id = self.deal("Renewal", self.account("Harbor", self.bo), self.ana, StageName="Proposal", Amount=100.0)
        self.acct = self.account("Copper", self.ana)


class DryRunTests(ApplyCase):
    def test_it_shows_what_would_happen_and_writes_nothing(self):
        self.approve()
        said = self.apply()
        self.assertEqual((self.code, self.fake.writes), (0, []))
        self.assertIn(f"Renewal ({self.deal_id}): Ana Ortiz -> Bo Diaz\n", said)
        self.assertIn(f"Copper ({self.acct}): Ana Ortiz -> Mia Berg\n", said)
        self.assertIn("Dry run. Nothing was written. 2 would move.", said)
        self.assertIn("run the same command again with --write", said)

    def test_only_the_word_yes_counts(self):
        for word in ("", "no", "y", "yes?", "TRUE", "x"):
            with self.subTest(word=word):
                self.approve(word=word)
                self.assertIn("No rows are approved, so there is nothing to do.", self.apply())
                self.assertEqual(self.code, 0)
        self.assertIn("2 rows have something else in approve and were left out. Only the word yes counts.", self.out)
        self.approve(word=" Yes ")
        self.assertIn("2 would move", self.apply())

    def test_it_says_for_each_person_that_undo_normally_fails(self):
        self.account("Ridge", self.gone("Cy Hart", ManagerId=self.mia))
        self.approve()
        said = self.apply()
        for who, n in (("Ana Ortiz", "2 records"), ("Cy Hart", "1 record")):
            self.assertIn(f"Normally can't be undone, {n}: {who}'s login is off, and Salesforce refuses to give a record back to a login "
                          "that is off.", said)


class CheckTests(ApplyCase):
    """A row is left alone when the record isn't what the person approved any more."""

    def left_alone(self, *words, row="Copper", kind="SKIPPED"):
        self.apply()
        self.assertEqual((self.code, self.fake.writes), (1, []), self.out)
        rid = self.acct if row == "Copper" else self.deal_id
        line = next(x for x in self.out.splitlines() if rid in x)
        self.assertRegex(line, rf"^Line \d, {'account' if row == 'Copper' else 'deal'} {rid}: {kind}\. ")
        for w in words:
            self.assertIn(w, line)
        for private in ("Ana", "Bo", "Mia", "Cy", "Copper", "Renewal", "@", "005"):
            self.assertNotIn(private, line, "no names or user ids in a line people may paste into a ticket")

    def test_reassigned_by_hand_since(self):
        self.approve()
        self.org.get("Account", self.acct)["OwnerId"] = self.user("Cy")
        self.left_alone("someone else owns it now")
        self.assertIn("1 would move, 1 skipped", self.out)

    def test_closed_renamed_deleted_or_hidden_since(self):
        self.approve("Renewal")
        deal = self.org.get("Opportunity", self.deal_id)
        deal["IsClosed"] = True
        self.left_alone("was closed", row="Renewal")
        deal.update(IsClosed=False, Name="Renewal 2")
        self.left_alone("another name now", row="Renewal")
        deal.update(Name="Renewal", IsDeleted=True)
        self.left_alone("deleted, or you can't see it", row="Renewal")
        deal["IsDeleted"] = False
        self.org.hide(self.deal_id)
        self.left_alone("deleted, or you can't see it", row="Renewal")

    def test_the_old_owner_came_back(self):
        self.approve("Copper")
        self.org.get("User", self.ana)["IsActive"] = True
        self.left_alone("The person it belongs to can log in again.")
        self.org.get("User", self.ana)["UserType"] = "AutomatedProcess"
        for on in (True, False):
            self.org.get("User", self.ana)["IsActive"] = on
            self.left_alone("It belongs to a system, partner or customer login now, not to a person who left.")
        self.org.hide(self.ana)
        self.left_alone("can't see")

    def test_already_moved_to_that_person(self):
        self.approve("Copper")
        self.org.get("Account", self.acct)["OwnerId"] = self.mia
        self.assertIn(f"Copper ({self.acct}): already with Mia Berg", self.apply())
        self.assertIn("0 would move, 1 already done.", self.out)
        self.assertEqual(self.code, 0)

    def test_one_record_on_two_rows(self):
        rows = self.approve("Copper")
        self.write_plan(rows + [r for r in rows if r["name"] == "Copper"])
        self.left_alone("on 2 approved rows", kind="NOT POSSIBLE")
        self.assertIn("0 would move, 2 not possible", self.out)

    def test_a_name_with_a_formula_or_odd_spaces_is_no_change(self):
        self.org.get("Account", self.acct)["Name"] = "=Copper "
        self.approve("'=Copper ")
        self.assertIn("1 would move", self.apply())

    def test_a_name_with_a_formula_after_a_semicolon_is_no_change(self):
        odd = "Acme;=1+1;\t@x;-5"
        self.org.get("Account", self.acct)["Name"] = self.org.get("User", self.mia)["Name"] = odd
        rows = self.approve()
        row = next(r for r in rows if r["record_id"] == self.acct)
        self.assertEqual((row["name"], row["new_owner"]), ("Acme;'=1+1;'\t'@x;'-5", f"Acme;'=1+1;'\t'@x;'-5 ({self.mia})"))
        for text in (row["name"], odd):  # as the plan has it, and as a person may type it
            with self.subTest(text=text):
                row.update(name=text, new_owner=f"{text} ({self.mia})")
                self.write_plan([row])
                self.apply()
                self.assertIn("1 would move", self.out)
        self.apply("--write")
        self.assertEqual((self.code, self.owner(self.acct)), (0, self.mia), self.out)


class NewOwnerTests(ApplyCase):
    """The new_owner cell can be replaced with a name, an email, a username or an id. It has to be one active person."""

    def chosen(self, text):
        self.approve("Copper", new_owner=text)
        self.apply()
        return self.out.splitlines()[0]

    def test_ways_to_name_someone(self):
        self.org.get("User", self.bo)["Username"] = "bo.diaz@demo.example.prod"
        for text in ("Bo Diaz", "  bo  diaz ", "BO@demo.example", "bo.diaz@demo.example.prod", self.bo, self.bo[:15]):
            with self.subTest(text=text):
                self.assertTrue(self.chosen(text).endswith("Ana Ortiz -> Bo Diaz, bo@demo.example"), self.out)
        self.assertTrue(self.chosen(f"Bo Diaz ({self.bo})").endswith("Ana Ortiz -> Bo Diaz"), self.out)

    def test_someone_whose_login_is_frozen(self):
        self.approve("Copper")
        self.org.freeze(self.mia)  # suggested before that
        self.apply()
        self.assertIn("NOT POSSIBLE. new_owner is someone whose login is frozen.", self.out)
        self.org.freeze(self.bo)
        self.refused("Bo Diaz", "new_owner is someone whose login is frozen.")
        self.user("Bo Diaz")
        self.refused("Bo Diaz", "2 active people")

    def test_someone_who_is_frozen_after_the_dry_run(self):
        self.approve("Copper")
        self.apply()
        self.org.freeze(self.mia)
        self.apply("--write")
        self.assertEqual((self.code, self.fake.writes), (1, []))
        self.assertIn("NOT DONE. new_owner is someone whose login is frozen.", self.out)

    def test_the_dry_run_names_the_new_owners_whose_login_could_not_be_checked(self):
        self.approve()
        self.assertNotIn("frozen", self.apply())
        self.org.delete("UserLogin", next(r["Id"] for r in self.org.all("UserLogin") if r["UserId"] == self.mia), purge=True)
        self.assertIn("\nCouldn't check whether this login is frozen: Mia Berg. Someone with a frozen login may be about to leave.\n", self.apply())
        self.org.no_access.add("UserLogin")
        self.assertIn("\nCouldn't check whether these logins are frozen: Bo Diaz, Mia Berg. ", self.apply())
        self.assertEqual(self.code, 0)

    def test_a_name_with_two_spaces_or_accents_typed_another_way(self):
        self.org.get("User", self.bo)["Name"] = "Bo  Di\u0301az"
        for text in ("Bo  Di\u0301az", f"Bo D\u00edaz ({self.bo})"):
            with self.subTest(text=text):
                self.chosen(text)
                self.assertIn("1 would move", self.out)

    def test_two_people_with_one_name_can_be_told_apart(self):
        self.gone("Bo Diaz", Email="other@demo.example")
        self.assertTrue(self.chosen("Bo Diaz").endswith("Ana Ortiz -> Bo Diaz, bo@demo.example"), self.out)
        self.org.get("User", self.bo).update(Email=None, Username="bo.diaz@demo.example.prod")
        self.assertTrue(self.chosen("Bo Diaz").endswith("Ana Ortiz -> Bo Diaz, bo.diaz@demo.example.prod"), self.out)

    def refused(self, text, why):
        line = self.chosen(text)
        self.assertIn("NOT POSSIBLE. ", line)
        self.assertIn(why, line)
        self.assertEqual(self.code, 1)
        self.assertNotIn("005", line)

    def test_who_is_refused(self):
        robot = self.user("Robot", UserType="AutomatedProcess")  # Salesforce itself would accept this one
        self.user("Bo Diaz")
        for text, why in (("", "new_owner is empty"), ("  ", "new_owner is empty"), (robot, "a system, partner or customer login"),
                          ("Robot", "a system, partner or customer login"), (self.ana, "whose login is off"), ("Ana Ortiz", "whose login is off"), ("Nobody", "nobody"),
                          (self.org.new_id("User"), "nobody"), ("Bo Diaz", "2 active people"), (f"Mia Berg ({self.bo})", "isn't the name"),
                          (f"Mia Berg ({self.mia[:-3]}AAX)", "nobody"), (self.acct, "nobody")):
            with self.subTest(text=text):
                self.refused(text, why)

    def test_a_suggested_name_that_starts_like_a_formula(self):
        self.org.get("User", self.mia)["Name"] = "@mia"
        self.approve("Copper")
        self.assertIn("-> @mia", self.apply())


class PlanFileTests(ApplyCase):
    def refused(self, *words):
        self.apply()
        self.assertEqual((self.code, self.fake.writes), (1, []), self.out)
        for w in words:
            self.assertIn(w, self.out)

    def test_a_plan_from_another_org(self):
        rows = self.approve()
        rows[0]["org_id"] = self.org.new_id("Organization")
        self.write_plan(rows)
        self.refused("line 2", "another Salesforce org")

    def test_a_damaged_or_cut_row_refuses_the_whole_plan(self):
        rows = self.approve()
        for column, bad in (("record_id", "001/../x"), ("record_id", self.bo), ("owner_id", "x"), ("org_id", ""), ("plan_id", "")):
            with self.subTest(column=column):
                self.write_plan([rows[0], {**rows[1], column: bad}])
                self.refused("line 3", "Run list again")

    def test_a_file_that_is_not_a_plan(self):
        self.list()
        self.write_plan([{"approve": "yes", "name": "x"}])
        self.refused("column")
        os.unlink(self.path("c/owner_plan.csv"))
        self.refused("owner_plan.csv")


class WriteTests(ApplyCase):
    def test_approved_rows_and_only_those_change_owner_and_nothing_else_moves(self):
        person = self.org.add("Contact", Name="Dee", OwnerId=self.ana)
        self.approve("Renewal")
        said = self.write()
        self.assertEqual((self.code, self.fake.writes), (0, [("Opportunity", self.deal_id, {"OwnerId": self.bo})]), said)
        self.assertEqual((self.owner(self.deal_id), self.owner(self.acct), self.org.get("Contact", person)["OwnerId"]), (self.bo, self.ana, self.ana))
        self.assertIn(f"Renewal ({self.deal_id}): Ana Ortiz -> Bo Diaz. Moved and checked.\n", said)
        self.assertIn("1 moved.\n", said)
        self.assertIn("Contacts, leads and tasks stay with the person who left. left_behind.csv names them. Save a copy: once someone has no "
                      "open deals and no accounts, the next list leaves them out.", said)

    def test_a_second_run_writes_nothing(self):
        self.approve()
        self.write()
        self.apply("--write")
        self.assertEqual((self.code, self.fake.writes), (0, []))
        self.assertIn("0 moved, 2 already done.", self.out)
        self.assertNotIn("left_behind", self.out)

    def test_one_bad_row_does_not_stop_the_next(self):
        self.approve()
        self.fake.answer_next("PATCH", 400, [{"errorCode": "FIELD_CUSTOM_VALIDATION_EXCEPTION", "message": "Pick a region", "fields": []}])
        self.write()
        self.assertEqual((self.code, self.owner(self.deal_id), self.owner(self.acct)), (1, self.ana, self.mia))
        self.assertIn(f"Line 2, deal {self.deal_id}: NOT DONE. A validation rule in your org blocked this: Pick a region", self.out)
        self.assertIn("1 moved, 1 not done.", self.out)
        self.apply("--write")
        self.assertEqual((self.code, self.owner(self.deal_id)), (0, self.bo), "a second run picks up the one that failed")

    def test_an_expired_token_stops_the_run_and_says_what_was_left(self):
        self.approve()
        self.fake.answer_next("PATCH", 401, [{"errorCode": "INVALID_SESSION_ID", "message": ""}])
        self.write()
        self.assertEqual((self.code, self.owner(self.acct)), (1, self.ana))
        self.assertIn("SF_ACCESS_TOKEN", self.out)
        self.assertIn("Stopped here. 1 row was not tried.", self.out)

    def test_a_record_that_changed_is_skipped_and_the_rest_goes_on(self):
        self.approve()
        self.apply()
        self.org.get("Opportunity", self.deal_id)["OwnerId"] = self.user("Cy")
        self.apply("--write")
        self.assertEqual((self.code, self.owner(self.acct), len(self.fake.writes)), (1, self.mia, 1))
        self.assertIn("1 moved, 1 skipped.", self.out)


class DryRunFirstTests(ApplyCase):
    def refused(self):
        self.apply("--write")
        self.assertEqual((self.code, self.fake.writes), (1, []))
        self.assertIn("No dry run has shown exactly these approved rows yet. Run apply without --write first and read it.", self.out)

    def test_nothing_is_written_before_a_dry_run(self):
        self.approve()
        self.refused()

    def test_a_row_added_or_changed_after_the_dry_run_has_to_be_shown_first(self):
        rows = self.approve("Copper")
        self.apply()
        self.write_plan([{**r, "approve": "yes"} for r in rows])
        self.refused()
        self.write_plan([{**r, "new_owner": "Bo Diaz"} for r in rows])
        self.refused()
        self.write_plan(rows)
        self.apply("--write")
        self.assertEqual((self.code, len(self.fake.writes)), (0, 1), self.out)

    def test_a_dry_run_of_another_plan_does_not_count(self):
        rows = self.approve()
        self.apply()
        self.write_plan([{**r, "plan_id": "another"} for r in rows])
        self.refused()

    def test_the_file_that_remembers_it_holds_ids_only(self):
        self.approve()
        self.apply()
        with open(self.path("c/owner_plan.csv.shown")) as f:
            text = f.read()
        for private in ("Ana", "Bo", "Mia", "Copper", "Renewal", "@"):
            self.assertNotIn(private, text)

    def test_a_file_that_can_not_be_read_counts_as_no_dry_run(self):
        self.approve()
        for text in ("", "0" * 64, "[]", '{"rows": 1}', "\x00"):
            with open(self.path("c/owner_plan.csv.shown"), "w") as f:
                f.write(text)
            self.refused()


class ShownMoveTests(ApplyCase):
    """The rows can be the same while what they mean has changed. Only a move the dry run spelled out is written."""

    def off(self, *people):
        for p in people:
            self.org.get("User", p)["IsActive"] = False

    def on(self, *people):
        for p in people:
            self.org.get("User", p)["IsActive"] = True

    def not_written(self):
        self.apply("--write")
        self.assertEqual((self.code, self.fake.writes, self.owner(self.acct)), (1, [], self.ana), self.out)
        self.assertIn(f"account {self.acct}: NOT DONE. No dry run has shown this move. Run apply without --write, read it, and then write.", self.out)

    def test_two_people_had_that_name_and_one_of_them_left(self):
        first, _ = self.user("Alex Kim"), self.user("Alex Kim")
        self.approve("Copper", new_owner="Alex Kim")
        self.assertIn("NOT POSSIBLE", self.apply())
        self.off(first)
        self.not_written()

    def test_the_old_owner_could_log_in_at_the_dry_run(self):
        self.approve("Copper")
        self.on(self.ana)
        self.assertIn("SKIPPED", self.apply())
        self.off(self.ana)
        self.not_written()

    def test_the_name_means_someone_else_now(self):
        first, second = self.user("Alex Kim"), self.gone("Alex Kim")
        self.approve("Copper", new_owner="Alex Kim")
        self.assertIn("1 would move", self.apply())
        self.off(first)
        self.on(second)
        self.not_written()
        self.apply()
        self.apply("--write")
        self.assertEqual((self.code, self.owner(self.acct)), (0, second), "a new dry run is enough")

    def test_the_other_rows_go_on(self):
        self.approve()
        self.apply()
        self.org.get("User", self.bo)["IsActive"] = False
        self.org.get("Account", self.org.get("Opportunity", self.deal_id)["AccountId"])["OwnerId"] = self.mia
        self.apply("--write")
        self.assertEqual((self.code, self.owner(self.acct), self.owner(self.deal_id)), (1, self.mia, self.ana), self.out)


class ReadBackTests(ApplyCase):
    """Written is not the same as right: each record is read again before it's called checked."""

    def not_checked(self, *words, row=None):
        self.write()
        self.assertEqual(self.code, 1, self.out)
        line = next(x for x in self.out.splitlines() if "MOVED BUT NOT CHECKED" in x)
        self.assertRegex(line, r"^Line \d, (deal|account) \w{18}: ")
        for w in words:
            self.assertIn(w, line)
        self.assertIn("1 not checked", self.out)

    def on_write(self, change):
        real = self.fake.change

        def and_then(*args):
            real(*args)
            change()
        self.fake.change = and_then

    def test_automation_that_gives_it_to_someone_else(self):
        self.approve("Copper")
        self.on_write(lambda: self.org.get("Account", self.acct).update(OwnerId=self.bo))
        self.not_checked("it has another owner than the one it was given")

    def test_automation_that_changes_the_deal(self):
        self.approve("Renewal")
        for field, value, said in (("StageName", "Negotiation", "its stage changed"), ("Amount", 1.0, "its amount changed"),
                                   ("CloseDate", "2027-05-05", "its close date changed")):
            with self.subTest(field=field):
                deal = self.org.get("Opportunity", self.deal_id)
                old = dict(deal)
                self.on_write(lambda f=field, v=value: deal.update({f: v}))
                self.not_checked(said)
                deal.update(old)

    def test_automation_that_moves_an_accounts_open_deals(self):
        deal = self.deal("Side deal", self.acct, self.bo)
        self.approve("Copper", new_owner=self.mia)
        self.on_write(lambda: self.org.get("Opportunity", deal).update(OwnerId=self.mia))
        self.not_checked("1 of its open deals changed owner too")

    def test_a_record_that_can_not_be_read_any_more(self):
        self.approve("Copper")
        self.on_write(lambda: self.org.hide(self.acct))
        self.not_checked("it can't be read any more")

    def test_a_read_that_fails(self):
        self.approve("Copper")
        self.on_write(lambda: self.fake.answer_next("GET", 403, [{"errorCode": "REQUEST_LIMIT_EXCEEDED", "message": ""}]))
        self.not_checked("request limit")


class LastMomentTests(ApplyCase):
    def test_a_change_made_while_the_row_was_being_checked(self):
        cy, real = self.user("Cy"), self.fake.rest
        for rid in (self.acct, self.deal_id):
            for change in ({"OwnerId": cy}, {"IsDeleted": True}, {"Name": "Another"}) + (({"IsClosed": True},) if rid == self.deal_id else ()):
                with self.subTest(rid=rid, change=change):
                    self.approve("Copper" if rid == self.acct else "Renewal")
                    self.apply()
                    before = dict(self.org.get("Account" if rid == self.acct else "Opportunity", rid))

                    def rest(method, path, body, rid=rid, change=change):
                        out = real(method, path, body)
                        if "FROM+User" in path and self.ana in path:  # the last thing the check looks at
                            self.org.get("Account" if rid == self.acct else "Opportunity", rid).update(change)
                        return out
                    self.fake.rest = rest
                    self.apply("--write")
                    self.fake.rest = real
                    self.assertEqual((self.code, self.fake.writes), (1, []), self.out)
                    self.assertIn("SKIPPED. It changed while it was being checked.", self.out)
                    self.org.get("Account" if rid == self.acct else "Opportunity", rid).update(before)


class TerminalTests(ApplyCase):
    def test_a_name_the_terminal_can_not_show_does_not_stop_the_run(self):
        self.org.get("Account", self.acct)["Name"] = "Copper \u6771\u4eac"
        self.list()
        self.write_plan([{**r, "approve": "yes"} for r in self.rows()])
        env = {**os.environ, "PYTHONIOENCODING": "ascii", "PYTHONUTF8": "0"}
        cmd = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(cleanup.__file__)), "cleanup.py"), "apply", self.path("c/owner_plan.csv")]
        for flags in ([], ["--write"]):
            done = subprocess.run(cmd + flags, env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Copper \\u6771", done.stdout)
        self.assertEqual(self.owner(self.acct), self.mia)


class RequestTests(ApplyCase):
    def test_the_readme_is_right_about_how_many_requests_a_row_takes(self):
        took = {}
        for what, name, new_owner in (("deal", "Renewal", None), ("account", "Copper", None), ("typed", "Copper", "Bo Diaz")):
            self.org.get("Account", self.acct)["OwnerId"] = self.ana
            self.approve(name, new_owner=new_owner)
            for how, flags in (("dry run", ()), ("--write", ("--write",))):
                self.fake.hits = 0
                self.apply(*flags)
                self.assertEqual(self.code, 0, self.out)
                took[what, how] = self.fake.hits - 1  # one call asks which org this is
        with open(os.path.join(os.path.dirname(os.path.abspath(cleanup.__file__)), "README.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn(f"The dry run makes {took['deal', 'dry run']} requests to Salesforce for each approved row. `--write` makes "
                      f"{took['deal', '--write']} for a deal and {took['account', '--write']} for an account. A new owner typed as a name or an email "
                      f"takes {took['typed', 'dry run'] - took['account', 'dry run']} more.", text)
        self.assertEqual(took["deal", "dry run"], took["account", "dry run"])
        self.assertEqual(took["typed", "--write"] - took["account", "--write"], took["typed", "dry run"] - took["account", "dry run"])


if __name__ == "__main__":
    unittest.main()
