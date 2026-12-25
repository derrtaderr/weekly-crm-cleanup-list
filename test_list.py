"""The three jobs: what is listed, what is not, and what is suggested."""
import unittest

from crm_case import CrmCase


class WhoLeftTests(CrmCase):
    def listed(self):
        return {h.row["Name"] for h in self.read().handovers()}

    def test_open_deals_and_accounts_of_someone_whose_login_is_off(self):
        ana = self.gone("Ana")
        self.deal("Renewal", self.account("Harbor", ana), ana)
        self.assertEqual(self.listed(), {"Renewal", "Harbor"})

    def test_a_closed_deal_stays_with_whoever_closed_it(self):
        self.deal("Won", None, self.gone("Ana"), IsClosed=True, IsWon=True)
        self.assertEqual(self.listed(), set())

    def test_people_who_still_work_here_and_logins_that_are_not_people(self):
        self.account("Active", self.user("Bo"))
        for kind in ("AutomatedProcess", "CloudIntegrationUser", "PowerPartner", "CspLitePortal"):
            self.account(kind, self.gone(kind, UserType=kind))
        self.assertEqual(self.listed(), set())

    def test_they_come_by_person_with_deals_first(self):
        cy, ana = self.gone("Cy"), self.gone("Ana")
        self.account("A1", cy)
        self.account("B2", ana)
        self.deal("D2", None, ana)
        self.deal("D1", None, ana)
        self.assertEqual([(h.person["Name"], h.row["Name"]) for h in self.read().handovers()],
                         [("Ana", "D1"), ("Ana", "D2"), ("Ana", "B2"), ("Cy", "A1")])


if __name__ == "__main__":
    unittest.main()
