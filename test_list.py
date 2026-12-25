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


class DealSuggestionTests(CrmCase):
    """The account's owner, then up the manager chain, then nobody. Never a default."""

    def setUp(self):
        super().setUp()
        self.mia = self.user("Mia")
        self.ana = self.gone("Ana", ManagerId=self.mia)

    def suggested(self, account_owner=None):
        self.deal("Renewal", self.account("Harbor", account_owner) if account_owner else None, self.ana)
        h = next(h for h in self.read().handovers() if h.kind == "Opportunity")
        return h.new and h.new["Name"], h.why

    def test_the_accounts_owner(self):
        self.assertEqual(self.suggested(self.user("Bo")), ("Bo", "Owns the account."))

    def test_the_manager_when_the_account_is_theirs_too(self):
        self.assertEqual(self.suggested(self.ana), ("Mia", "Manager of Ana."))

    def test_the_manager_when_there_is_no_account(self):
        self.assertEqual(self.suggested(), ("Mia", "Manager of Ana."))

    def test_an_account_owner_who_is_not_a_person(self):
        self.assertEqual(self.suggested(self.user("Robot", UserType="AutomatedProcess"))[0], "Mia")

    def test_a_manager_who_also_left(self):
        self.org.get("User", self.mia).update(IsActive=False, ManagerId=self.user("Vera"))
        self.assertEqual(self.suggested(), ("Vera", "Nearest active manager above Ana."))

    def test_a_manager_who_is_not_a_person_is_passed_over(self):
        self.org.get("User", self.mia).update(UserType="AutomatedProcess", ManagerId=self.user("Vera"))
        self.assertEqual(self.suggested()[0], "Vera")

    def test_nobody_left_to_suggest(self):
        self.org.get("User", self.mia)["IsActive"] = False
        self.assertEqual(self.suggested(), (None, "No active account owner and no active manager. A person has to choose."))

    def test_managers_in_a_circle(self):
        self.org.get("User", self.mia).update(IsActive=False, ManagerId=self.ana)
        self.assertIsNone(self.suggested()[0])

    def test_a_manager_you_can_not_see(self):
        self.org.hide(self.mia)
        self.assertIsNone(self.suggested()[0])


class AccountSuggestionTests(CrmCase):
    """The one active person with open deals there, then up the manager chain, then nobody."""

    def setUp(self):
        super().setUp()
        self.mia, self.bo, self.cy = (self.user(n) for n in ("Mia", "Bo", "Cy"))
        self.ana = self.gone("Ana", ManagerId=self.mia)
        self.harbor = self.account("Harbor", self.ana)

    def suggested(self):
        h = next(h for h in self.read().handovers() if h.kind == "Account")
        return h.new and h.new["Name"], h.why

    def test_the_one_person_with_open_deals(self):
        self.deal("One", self.harbor, self.bo)
        self.deal("Two", self.harbor, self.bo)
        self.assertEqual(self.suggested(), ("Bo", "The only active person with open deals there."))

    def test_two_people_with_open_deals(self):
        self.deal("One", self.harbor, self.bo)
        self.deal("Two", self.harbor, self.cy)
        self.assertEqual(self.suggested(), ("Mia", "Its open deals belong to 2 active people, so this is the manager of Ana."))

    def test_a_closed_deal_says_nothing(self):
        self.deal("Won", self.harbor, self.bo, IsClosed=True, IsWon=True)
        self.assertEqual(self.suggested(), ("Mia", "Manager of Ana."))

    def test_deals_of_people_who_left_or_of_a_system_user_do_not_count(self):
        self.deal("Hers", self.harbor, self.ana)
        self.deal("Robot's", self.harbor, self.user("Robot", UserType="AutomatedProcess"))
        self.assertEqual(self.suggested()[0], "Mia")
        self.deal("His", self.harbor, self.bo)
        self.assertEqual(self.suggested()[0], "Bo")

    def test_nobody_to_suggest(self):
        self.org.get("User", self.ana)["ManagerId"] = None
        self.assertEqual(self.suggested(), (None, "Nobody active with open deals there and no active manager. A person has to choose."))
        self.deal("One", self.harbor, self.bo)
        self.deal("Two", self.harbor, self.cy)
        self.assertEqual(self.suggested(), (None, "Its open deals belong to 2 active people and there is no active manager. A person has to choose."))


class LeftBehindTests(CrmCase):
    """What stays with someone who left. This version names it and moves none of it."""

    def test_contacts_unconverted_leads_and_open_tasks_are_named(self):
        ana, bo = self.gone("Ana"), self.user("Bo")
        self.account("Harbor", ana)
        for owner in (ana, bo):
            self.org.add("Contact", Name="Zoe", OwnerId=owner)
            self.org.add("Contact", Name="Dee", OwnerId=owner)
            self.org.add("Lead", Name="Eli", Company="Ember", OwnerId=owner)
            self.org.add("Lead", Name="Old", Company="Ember", OwnerId=owner, IsConverted=True)
            self.org.add("Task", Subject="Call back", OwnerId=owner)
            self.org.add("Task", Subject="Done", OwnerId=owner, IsClosed=True)
        crm = self.read()
        got = crm.left_behind(crm.handovers())
        self.assertEqual({who: [(kind, r["Name"]) for kind, r in rows] for who, rows in got.items()},
                         {ana: [("contact", "Dee"), ("contact", "Zoe"), ("lead", "Eli"), ("task", "Call back")]})

    def test_nobody_left_means_no_questions(self):
        self.account("Harbor", self.user("Bo"))
        crm = self.read()
        asked = self.fake.hits
        self.assertEqual((crm.left_behind(crm.handovers()), self.fake.hits), ({}, asked))


class StaleDealTests(CrmCase):
    def questions(self):
        return {s.row["Name"]: s.question for s in self.read().stale()}

    def test_past_its_close_date_is_stale_and_today_is_not(self):
        for name, date in (("yesterday", "2026-12-20"), ("today", "2026-12-21"), ("tomorrow", "2026-12-22")):
            self.deal(name, CloseDate=date)
        self.deal("won", CloseDate="2026-01-01", IsClosed=True, IsWon=True)
        self.assertEqual(set(self.questions()), {"yesterday"})

    def test_the_question_depends_on_the_last_activity(self):
        for name, last in (("yesterday", "2026-12-20"), ("next week", "2026-12-28"), ("30 days", "2026-11-21"), ("31 days", "2026-11-20"),
                           ("never", None)):
            self.deal(name, CloseDate="2026-12-01", LastActivityDate=last)
        new, alive = "What is the new close date?", "Is this still alive?"
        self.assertEqual(self.questions(), {"yesterday": new, "next week": new, "30 days": new, "31 days": f"No activity in 30 days. {alive}",
                                            "never": f"No activity was ever logged. {alive}"})

    def test_they_come_by_rep_with_the_oldest_first(self):
        cy, bo = self.user("Cy"), self.user("Bo")
        for name, owner, date in (("a", cy, "2026-12-01"), ("b", bo, "2026-12-02"), ("c", bo, "2026-11-01")):
            self.deal(name, None, owner, CloseDate=date)
        self.assertEqual([(s.rep["Name"], s.row["Name"], s.days) for s in self.read().stale()], [("Bo", "c", 50), ("Bo", "b", 19), ("Cy", "a", 20)])

    def test_a_stale_deal_of_someone_who_left_is_marked_so_it_is_shown_once(self):
        self.deal("hers", None, self.gone("Ana"), CloseDate="2026-12-01")
        self.deal("his", None, self.user("Bo"), CloseDate="2026-12-01")
        crm = self.read()
        self.assertEqual({s.row["Name"]: s.owner_left for s in crm.stale()}, {"hers": True, "his": False})


if __name__ == "__main__":
    unittest.main()
