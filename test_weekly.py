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


if __name__ == "__main__":
    unittest.main()
