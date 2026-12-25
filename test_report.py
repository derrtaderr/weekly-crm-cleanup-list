"""What the list command writes: the owner plan, the readable list and what stays behind."""
import unittest

from crm_case import CrmCase


class ReportCase(CrmCase):
    def setUp(self):
        super().setUp()
        self.bo = self.user("Bo Diaz")
        self.ana = self.gone("Ana Ortiz")


class PlanFileTests(ReportCase):
    def test_one_row_for_each_record_of_someone_who_left(self):
        acct = self.account("Harbor", self.bo)
        deal = self.deal("Renewal", acct, self.ana, CloseDate="2026-12-01")
        copper = self.account("Copper", self.ana)
        self.list()
        self.assertEqual(self.code, 0, self.out)
        a, b = self.rows()
        self.assertEqual({k: a[k] for k in ("approve", "type", "name", "account", "close_date", "current_owner", "new_owner", "why", "note",
                                            "record_id", "owner_id", "org_id")},
                         {"approve": "", "type": "deal", "name": "Renewal", "account": "Harbor", "close_date": "2026-12-01",
                          "current_owner": "Ana Ortiz", "new_owner": f"Bo Diaz ({self.bo})", "why": "Owns the account.",
                          "note": "Also 20 days past its close date.", "record_id": deal, "owner_id": self.ana, "org_id": self.org.id})
        self.assertEqual((b["type"], b["name"], b["record_id"], b["new_owner"], b["why"][:7], b["note"]),
                         ("account", "Copper", copper, "", "Nobody ", ""))
        self.assertEqual(a["plan_id"], b["plan_id"])
        self.assertNotEqual(a["plan_id"], "")

    def test_every_row_says_undo_normally_fails_and_for_whom(self):
        self.account("Copper", self.ana)
        self.list()
        self.assertEqual(self.rows()[0]["undo"], "Normally can't be undone. Ana Ortiz's login is off, and Salesforce refuses to give a record "
                                                 "back to a login that is off.")

    def test_nothing_is_written_to_salesforce(self):
        self.account("Copper", self.ana)
        self.list()
        self.assertEqual(self.fake.writes, [])

    def test_a_name_that_looks_like_a_formula_is_made_safe(self):
        self.account("=HYPERLINK(1)", self.ana)
        self.list()
        self.assertEqual(self.rows()[0]["name"], "'=HYPERLINK(1)")

    def test_a_problem_is_one_plain_line(self):
        self.fake.answer_next("GET", 503, "busy")
        self.list()
        self.assertEqual((self.code, self.out), (1, "Salesforce couldn't answer (HTTP 503). Try again later.\n"))


if __name__ == "__main__":
    unittest.main()
