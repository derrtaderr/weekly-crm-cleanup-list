"""New, still open or fixed since the last run. Fixed is said only when it was seen."""
import datetime as dt
import os
import unittest

import jobs
import salesforce
import weekly
from crm_case import TODAY, CrmCase

LAST_WEEK, NEXT_WEEK = TODAY - dt.timedelta(7), TODAY + dt.timedelta(7)


class WeeklyCase(CrmCase):
    def setUp(self):
        super().setUp()
        self.file = self.path("last_run.json")
        self.bo, self.ana = self.user("Bo"), self.gone("Ana")

    def week(self, today=TODAY):
        """One run: read the CRM, compare with the last run, keep the result."""
        crm = jobs.Crm(salesforce.connect(), today)
        last = weekly.load(self.file, self.org.id, today)
        self.change = weekly.compare(crm, last)
        weekly.save(self.file, self.org.id, today, self.change)
        return self.change

    def statuses(self):
        return {name: self.change.status(key) for key, name in self.change.names.items()}

    def fixed(self):
        return {f.name: f.why for f in self.change.fixed}


class NewAndStillOpenTests(WeeklyCase):
    def test_the_first_run_has_nothing_to_compare_with(self):
        self.account("Harbor", self.ana)
        self.assertIsNone(self.week().last)
        self.assertEqual((self.statuses(), self.fixed()), ({"Harbor": ""}, {}))

    def test_the_second_run_says_what_is_new_and_what_is_not(self):
        self.account("Harbor", self.ana)
        self.week(LAST_WEEK)
        self.account("Copper", self.ana)
        self.assertEqual(self.week().last, "2026-12-14")
        self.assertEqual(self.statuses(), {"Harbor": "still open since 2026-12-14", "Copper": "new"})
        self.week(NEXT_WEEK)
        self.assertEqual(self.statuses(), {"Harbor": "still open since 2026-12-14", "Copper": "still open since 2026-12-21"})

    def test_every_job_is_followed(self):
        self.deal("Renewal", None, self.bo, CloseDate="2026-12-01")
        a = self.account("Ridge", self.bo, Website="ridge.example", CreatedDate="2020-01-01T00:00:00.000+0000")
        self.account("Ridge 2", self.bo, Website="ridge.example")
        self.week(LAST_WEEK)
        self.week()
        self.assertEqual(self.statuses(), {"Renewal": "still open since 2026-12-14", "Ridge 2": "still open since 2026-12-14"})
        self.assertIsNotNone(a)


class FixedTests(WeeklyCase):
    """An item is fixed when its record was read and is fine now, or Salesforce says it was deleted."""

    def after(self, fix):
        self.week(LAST_WEEK)
        fix()
        self.week()
        return self.fixed()

    def test_a_record_that_got_a_new_owner(self):
        acct, deal = self.account("Harbor", self.ana), self.deal("Renewal", None, self.ana)

        def fix():
            self.org.get("Account", acct)["OwnerId"] = self.org.get("Opportunity", deal)["OwnerId"] = self.bo
        self.assertEqual(self.after(fix), {"Harbor": "now with Bo", "Renewal": "now with Bo"})
        self.week(NEXT_WEEK)
        self.assertEqual(self.fixed(), {}, "it is said once")

    def test_a_record_that_went_to_someone_else_who_left(self):
        acct, cy = self.account("Harbor", self.ana), self.gone("Cy")
        self.assertEqual(self.after(lambda: self.org.get("Account", acct).update(OwnerId=cy)), {})
        self.assertEqual(self.statuses(), {"Harbor": "still open since 2026-12-14"})

    def test_a_deal_that_was_closed(self):
        won, lost = self.deal("W", None, self.ana), self.deal("L", None, self.bo, CloseDate="2026-12-01")

        def fix():
            self.org.get("Opportunity", won).update(IsClosed=True, IsWon=True)
            self.org.get("Opportunity", lost).update(IsClosed=True)
        self.assertEqual(self.after(fix), {"W": "closed as won", "L": "closed as lost"})

    def test_a_close_date_that_was_moved(self):
        deal = self.deal("Renewal", None, self.bo, CloseDate="2026-12-01")
        self.assertEqual(self.after(lambda: self.org.get("Opportunity", deal).update(CloseDate="2027-03-01")),
                         {"Renewal": "close date is now 2027-03-01"})

    def test_a_past_close_date_is_not_fixed_because_its_owner_left(self):
        self.deal("Renewal", None, self.bo, CloseDate="2026-12-01")
        self.assertEqual(self.after(lambda: self.org.get("User", self.bo).update(IsActive=False)), {})
        self.assertEqual({key.split(":")[0]: self.change.status(key) for key in self.change.names},
                         {"owner": "new", "stale": "still open since 2026-12-14"})

    def two(self):
        return [self.account(n, self.bo, Website="ridge.example", CreatedDate=f"202{i}-01-01T00:00:00.000+0000") for i, n in enumerate(("Old", "New"))]

    def test_either_of_two_accounts_was_merged_or_deleted(self):
        for gone in (0, 1):
            with self.subTest(gone=gone):
                self.org.tables["Account"].clear()
                pair = self.two()
                self.assertEqual(self.after(lambda: self.org.delete("Account", pair[gone])), {"New": "one of the two was merged or deleted"})
                os.unlink(self.file)

    def test_two_accounts_that_no_longer_look_the_same(self):
        old, new = self.two()
        self.assertEqual(self.after(lambda: self.org.get("Account", new).update(Website="other.example")),
                         {"New": "no longer looks like the same company"})

    def test_deleted_records(self):
        acct, deal = self.account("Harbor", self.ana), self.deal("Renewal", None, self.bo, CloseDate="2026-12-01")

        def fix():
            self.org.delete("Account", acct)
            self.org.delete("Opportunity", deal)
        self.assertEqual(self.after(fix), {"Harbor": "deleted", "Renewal": "deleted"})


class CanNotTellTests(WeeklyCase):
    """A record this user can't read looks the same as a fixed one, so it is never called fixed."""

    def hidden_since(self, *records):
        self.week(LAST_WEEK)
        for r in records:
            self.org.hide(r)
        self.week()
        self.assertEqual(self.fixed(), {})
        return [u.name for u in self.change.unsure]

    def test_a_record_that_is_hidden_now(self):
        acct, deal = self.account("Harbor", self.ana), self.deal("Renewal", None, self.bo, CloseDate="2026-12-01")
        self.assertEqual(self.hidden_since(acct, deal), ["Harbor", "Renewal"])

    def test_the_owner_is_hidden_now(self):
        self.account("Harbor", self.ana)
        self.assertEqual(self.hidden_since(self.ana), ["Harbor"])

    def test_either_of_two_accounts_is_hidden_now(self):
        for i in (0, 1):
            with self.subTest(hidden=i):
                self.org.tables["Account"].clear()
                self.org.hidden.clear()
                pair = [self.account(n, self.bo, Website="ridge.example", CreatedDate=f"202{y}-01-01T00:00:00.000+0000")
                        for y, n in enumerate(("Old", "New"))]
                self.assertEqual(self.hidden_since(pair[i]), ["New"])
                os.unlink(self.file)

    def test_a_record_deleted_for_good(self):
        acct = self.account("Harbor", self.ana)
        self.week(LAST_WEEK)
        self.org.delete("Account", acct, purge=True)
        self.week()
        self.assertEqual(([u.name for u in self.change.unsure], self.fixed()), (["Harbor"], {}))

    def test_a_deal_opened_again_while_we_were_reading(self):
        deal = self.deal("Renewal", None, self.ana)
        self.week(LAST_WEEK)
        self.org.get("Opportunity", deal)["IsClosed"] = True
        crm = jobs.Crm(salesforce.connect(), TODAY)
        self.org.get("Opportunity", deal)["IsClosed"] = False
        change = weekly.compare(crm, weekly.load(self.file, self.org.id, TODAY))
        self.assertEqual((change.fixed, [u.name for u in change.unsure]), ([], ["Renewal"]))

    def test_it_keeps_its_date_and_comes_back_as_still_open(self):
        acct = self.account("Harbor", self.ana)
        self.hidden_since(acct)
        self.org.hidden.clear()
        self.week(NEXT_WEEK)
        self.assertEqual(self.statuses(), {"Harbor": "still open since 2026-12-14"})

    def test_it_is_dropped_after_30_days(self):
        acct = self.account("Harbor", self.ana)
        self.hidden_since(acct)
        self.week(LAST_WEEK + dt.timedelta(30))
        self.assertEqual(len(self.change.unsure), 1)
        self.week(LAST_WEEK + dt.timedelta(31))
        self.assertEqual((self.change.unsure, self.fixed()), ([], {}))

    def test_the_list_that_drops_it_says_so_once(self):
        acct = self.account("Harbor", self.ana)
        self.list(LAST_WEEK)
        self.org.hide(acct)
        self.list(LAST_WEEK + dt.timedelta(30))
        self.assertIn("1 can't tell.", self.out)
        self.assertNotIn("last time", self.text("list.md"))
        said, md = self.list(LAST_WEEK + dt.timedelta(31)), self.text("list.md")
        for text in (said, md):
            self.assertIn("0 fixed, 1 dropped without an answer.", text)
        self.assertIn("## Can't tell\n\nThis is the last time the list names these. They were last seen open more than 30 days ago, and there is still no "
                      f"telling what became of them.\n\n- **Harbor** ({acct}): deleted for good, or you can't see it or its owner\n", md)
        self.assertNotIn("Harbor", self.list(LAST_WEEK + dt.timedelta(32)) + self.text("list.md"))

    def test_a_failed_read_leaves_the_last_run_as_it_was(self):
        self.account("Harbor", self.ana)
        self.week(LAST_WEEK)
        with open(self.file) as f:
            before = f.read()
        self.fake.page_size = 1
        self.account("Copper", self.ana)
        for status, body in ((503, "busy"), (200, {"totalSize": 5, "done": True, "records": []})):
            self.fake.answer_next("GET", status, body)
            with self.assertRaises(salesforce.Problem):
                self.week()
        with open(self.file) as f:
            self.assertEqual(f.read(), before)


class LastRunFileTests(WeeklyCase):
    def refused(self, today=TODAY, org=None):
        with self.assertRaises(salesforce.Problem) as c:
            weekly.load(self.file, org or self.org.id, today)
        return str(c.exception)

    def test_a_file_from_another_org(self):
        self.week()
        self.assertIn("another Salesforce org", self.refused(org=self.org.new_id("Organization")))

    def test_a_run_dated_before_the_last_one(self):
        # An earlier today would make a passed close date look fixed.
        self.week()
        self.assertIn("2026-12-21", self.refused(LAST_WEEK))

    def test_a_file_that_is_damaged_or_something_else(self):
        self.account("Harbor", self.ana)
        self.week()
        with open(self.file) as f:
            good = f.read()
        for text in ("", good[:-20], "[]", "{}", '{"tool": "x"}', good.replace('"since"', '"sinc"'), good.replace("owner:001", "owner:00Z"),
                     good.replace('"seen": "2026', '"seen": "soon')):
            with self.subTest(text=text[:30]):
                with open(self.file, "w") as f:
                    f.write(text)
                self.assertIn("Move it away to start over", self.refused())


class NotReallyFixedTests(WeeklyCase):
    """Off the list is not the same as fixed. The record has to be with a person who works here."""

    def moved_to(self, **user):
        acct = self.account("Harbor", self.ana)
        self.week(LAST_WEEK)
        self.org.get("Account", acct)["OwnerId"] = self.user("Robot", **user)
        self.week()
        os.unlink(self.file)
        self.org.tables["Account"].clear()
        return self.fixed(), [(u.name, u.why) for u in self.change.unsure]

    def test_a_record_that_went_to_a_login_that_is_not_a_person(self):
        for on in (True, False):
            with self.subTest(on=on):
                self.assertEqual(self.moved_to(UserType="AutomatedProcess", IsActive=on),
                                 ({}, [("Harbor", "now with Robot, a system, partner or customer login")]))

    def test_a_record_that_went_to_someone_whose_login_is_frozen(self):
        acct, cy = self.account("Harbor", self.ana), self.user("Cy")
        self.week(LAST_WEEK)
        self.org.get("Account", acct)["OwnerId"] = cy
        self.org.freeze(cy)
        self.week()
        self.assertEqual((self.fixed(), self.change.unsure[0].why), ({}, "now with Cy, someone whose login is frozen"))

    def test_a_new_owner_whose_login_could_not_be_checked_is_said_even_if_nobody_left(self):
        acct, cy = self.account("Harbor", self.ana), self.user("Cy")
        self.list(LAST_WEEK)
        self.org.get("Account", acct)["OwnerId"] = cy
        self.org.no_access.add("UserLogin")
        said = self.list()
        self.assertIn("People who left: 0 people", said)
        self.assertIn("\nCouldn't check whether this login is frozen: Cy. Someone with a frozen login may be about to leave.\n", said)
        self.assertIn(f"## Fixed since the last run\n\n- **Harbor** ({acct}): now with Cy. Couldn't check whether that login is frozen\n", self.text("list.md"))
        self.assertNotIn("frozen", self.list() + self.text("list.md"), "it is said once")

    def test_two_accounts_that_were_linked(self):
        old, new = (self.account(n, self.bo, Website="ridge.example", CreatedDate=f"202{i}-01-01T00:00:00.000+0000") for i, n in enumerate(("Old", "New")))
        self.week(LAST_WEEK)
        self.org.get("Account", new)["ParentId"] = old
        self.week()
        self.assertEqual(self.fixed(), {"New": "now linked as parent and child"})


if __name__ == "__main__":
    unittest.main()
