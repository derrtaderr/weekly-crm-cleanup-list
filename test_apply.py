"""Apply: only approved rows, only after a dry run, only the owner, and each one read back."""
import unittest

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


if __name__ == "__main__":
    unittest.main()
