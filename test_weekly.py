"""New, still open or fixed since the last run. Fixed is said only when it was seen."""
import datetime as dt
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
        self.assertTrue(self.week().first)
        self.assertEqual((self.statuses(), self.fixed()), ({"Harbor": ""}, {}))

    def test_the_second_run_says_what_is_new_and_what_is_not(self):
        self.account("Harbor", self.ana)
        self.week(LAST_WEEK)
        self.account("Copper", self.ana)
        self.assertFalse(self.week().first)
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
                self.week(NEXT_WEEK)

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


if __name__ == "__main__":
    unittest.main()
