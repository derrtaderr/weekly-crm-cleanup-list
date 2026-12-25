"""The three jobs: what is listed, what is not, and what is suggested."""
import time
import unittest

import jobs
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
        self.assertEqual(self.suggested(), (None, "No account owner or manager who can take it. A person has to choose."))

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
        self.assertEqual(self.suggested(), (None, "Nobody with open deals there and no manager who can take it. A person has to choose."))
        self.deal("One", self.harbor, self.bo)
        self.deal("Two", self.harbor, self.cy)
        self.assertEqual(self.suggested(), (None, "Its open deals belong to 2 active people and no manager can take it. A person has to choose."))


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


class SiteTests(unittest.TestCase):
    def test_one_company_typed_many_ways(self):
        for url in ("acme.example", "https://www.Acme.example/about?x=1", "http://acme.example:80", " WWW.acme.example ", "info@acme.example",
                    "acme.example."):
            self.assertEqual(jobs.site(url), "acme.example", url)

    def test_not_a_website(self):
        for url in (None, "", "n/a", "n.a.", "none", "http://", "https://[x", "TBD", "10.0.0.1", "a b.example"):
            self.assertEqual(jobs.site(url), "", url)

    def test_a_site_many_companies_share_says_nothing_about_one(self):
        for url in ("fb.com/acme", "https://sites.google.co.uk/acme", "acme.pages.dev"):
            self.assertEqual(jobs.site(url), "", url)
        for url in ("linkedin.com/company/acme", "https://uk.linkedin.com/company/acme", "sites.google.com/view/acme", "acme.wixsite.com/home",
                    "facebook.com/acme", "gmail.com"):
            self.assertEqual(jobs.site(url), "", url)
        self.assertEqual(jobs.site("notlinkedin.com"), "notlinkedin.com")


class DuplicateTests(CrmCase):
    """An account is compared with the ones older than it, so four accounts of one company are three things to look at."""

    def add(self, name, website=None, year=None, **kw):
        self.year = year or getattr(self, "year", 2020) + 1
        return self.account(name, Website=website, CreatedDate=f"{self.year}-01-01T09:00:00.000+0000", **kw)

    def pairs(self):
        return [(t.how, t.row["Name"], t.other["Name"]) for t in self.read().twins()]

    def test_the_same_website_domain_is_likely(self):
        self.add("Harbor Analytics", "https://www.harbor.example")
        self.add("HA Group", "harbor.example/home")
        self.add("Copper", "copper.example")
        self.assertEqual(self.pairs(), [("likely", "HA Group", "Harbor Analytics")])

    def test_the_older_one_is_the_one_to_compare_with(self):
        self.add("Newer", "harbor.example", year=2024)
        self.add("Older", "harbor.example", year=2021)
        self.assertEqual(self.pairs(), [("likely", "Newer", "Older")])

    def test_four_accounts_of_one_company_are_three_items(self):
        for n in "ABCD":
            self.add(n, "harbor.example")
        self.assertEqual(self.pairs(), [("likely", n, "A") for n in "BCD"])

    def test_a_shared_site_and_no_website(self):
        for n in "AB":
            self.add(n, f"linkedin.com/company/{n}")
        for n in "CD":
            self.add(n)
        self.assertEqual(self.pairs(), [])

    def test_the_same_name_is_possible(self):
        for a, b in (("Copper Logistics", "COPPER LOGISTICS, Inc."), ("Data-Dog", "Data Dog GmbH"), ("A.C.M.E. L.L.C.", "Acme"),
                     ("Ember Co. Ltd", "Ember"), ("O'Neil", "ONeil")):
            with self.subTest(a=a, b=b):
                self.org.tables["Account"].clear()
                self.add(a, "copper.example")
                self.add(b)
                self.assertEqual(self.pairs(), [("possible", b, a)])

    def test_accents_typed_two_ways_and_marks_that_carry_meaning(self):
        self.add("Cafe\u0301 Zoe\u0308")
        self.add("Caf\u00e9 Zo\u00eb Inc")
        self.assertEqual(self.pairs(), [("possible", "Caf\u00e9 Zo\u00eb Inc", "Cafe\u0301 Zoe\u0308")])
        self.org.tables["Account"].clear()
        for name in ("Cafe\u0301", "Cafe", "\u0915\u093f\u0932", "\u0915\u0940\u0932"):  # the last two differ only in a vowel sign
            self.add(name)
        self.assertEqual(self.pairs(), [])

    def test_names_that_are_not_the_same(self):
        for a, b in (("Copper Logistics", "Copper"), ("Acme North", "Acme South"), ("---", "***"), ("Inc", "LLC"), ("Co Op", "Op")):
            with self.subTest(a=a, b=b):
                self.org.tables["Account"].clear()
                self.add(a)
                self.add(b)
                self.assertEqual(self.pairs(), [])

    def test_two_companies_with_one_name_and_different_domains(self):
        self.add("Atlas Labs", "atlaslabs.example")
        self.add("Atlas Labs", "atlas-labs.example")
        self.assertEqual(self.pairs(), [])

    def test_one_with_no_website_is_compared_with_each(self):
        self.add("Atlas Labs", "atlaslabs.example")
        self.add("Atlas Labs Inc", "atlas-labs.example")
        self.add("Atlas Labs LLC")
        self.assertEqual(self.pairs(), [("possible", "Atlas Labs LLC", "Atlas Labs")])

    def test_a_part_of_the_same_website_is_no_conflict(self):
        self.add("Ridge", "ridge.example")
        self.add("Ridge", "shop.ridge.example")
        self.add("Other", "notridge.example")
        self.assertEqual(self.pairs(), [("possible", "Ridge", "Ridge")])

    def test_a_shared_site_is_no_conflict_either(self):
        self.add("Ridge", "ridge.example")
        self.add("Ridge", "linkedin.com/company/ridge")
        self.assertEqual(self.pairs(), [("possible", "Ridge", "Ridge")])

    def test_a_shared_domain_beats_a_shared_name(self):
        self.add("Ridge")
        self.add("Something else", "ridge.example")
        self.add("Ridge", "ridge.example")
        self.assertEqual(self.pairs(), [("likely", "Ridge", "Something else")])

    def test_parent_and_child_are_not_duplicates(self):
        top = self.add("Tidal Group", "tidal.example")
        child = self.add("Tidal", "tidal.example", ParentId=top)
        self.add("Tidal", "tidal.example", ParentId=child)  # the same name as its parent
        self.assertEqual(self.pairs(), [])

    def test_a_parent_added_later_counts_too(self):
        child = self.add("Tidal", "tidal.example")
        self.org.get("Account", child)["ParentId"] = self.add("Tidal Group", "tidal.example")
        self.assertEqual(self.pairs(), [])

    def test_two_children_of_one_parent_count_only_if_they_have_one_name(self):
        top = self.add("Tidal Group", "group.example")
        for name in ("Tidal UK", "Tidal France", "Tidal UK Ltd"):
            self.add(name, "tidal.example", ParentId=top)
        self.assertEqual(self.pairs(), [("likely", "Tidal UK Ltd", "Tidal UK")])

    def test_an_unlinked_account_is_still_compared_with_a_family(self):
        top = self.add("Tidal Group", "tidal.example")
        self.add("Tidal UK", "tidal.example", ParentId=top)
        self.add("Tidal copy", "tidal.example")
        self.assertEqual(self.pairs(), [("likely", "Tidal copy", "Tidal Group")])

    def test_a_parent_you_can_not_see_and_parents_in_a_circle(self):
        top = self.add("Hidden top")
        for name in ("Tidal UK", "Tidal France"):
            self.add(name, "tidal.example", ParentId=top)
        self.org.hide(top)
        a, b = self.add("Loop A", "loop.example"), self.add("Loop B", "loop.example")
        self.org.get("Account", a)["ParentId"], self.org.get("Account", b)["ParentId"] = b, a
        self.assertEqual(self.pairs(), [])

    def test_open_deals_on_both_are_counted(self):
        a, b = self.add("A", "a.example"), self.add("B", "a.example")
        for account, n in ((a, 2), (b, 1)):
            for i in range(n):
                self.deal(f"D{i}", account)
        self.deal("Won", b, IsClosed=True)
        self.assertEqual({r: self.read().open_deals(r) for r in (a, b)}, {a: 2, b: 1})


class HiddenOwnerTests(CrmCase):
    def test_records_whose_owner_you_can_not_see_are_counted(self):
        # Without this, a person who left but is hidden from you would look like nobody left.
        ana = self.gone("Ana")
        self.account("Harbor", ana)
        self.deal("Renewal", None, ana)
        self.account("Copper", self.user("Bo"))
        self.org.hide(ana)
        crm = self.read()
        self.assertEqual((crm.handovers(), {r["Name"] for r in crm.hidden_owner()}), ([], {"Harbor", "Renewal"}))


class FrozenLoginTests(CrmCase):
    """A frozen login is often the first step of someone leaving, so nobody with one is suggested."""

    def setUp(self):
        super().setUp()
        self.vera = self.user("Vera")
        self.mia = self.user("Mia", ManagerId=self.vera)
        self.bo = self.user("Bo", ManagerId=self.vera)
        self.ana = self.gone("Ana", ManagerId=self.mia)

    def suggested(self, kind):
        self.crm = self.read()
        h = next(h for h in self.crm.handovers() if h.kind == kind)
        return h.new and h.new["Name"]

    def test_the_next_rule_is_used(self):
        self.deal("Renewal", self.account("Harbor", self.bo), self.ana)
        self.assertEqual(self.suggested("Opportunity"), "Bo")
        self.org.freeze(self.bo)
        self.assertEqual(self.suggested("Opportunity"), "Mia")
        self.org.freeze(self.mia)
        self.assertEqual(self.suggested("Opportunity"), "Vera")
        self.org.freeze(self.vera)
        self.assertIsNone(self.suggested("Opportunity"))

    def test_deals_of_a_frozen_person_point_to_nobody(self):
        self.deal("Renewal", self.account("Harbor", self.ana), self.bo)
        self.assertEqual(self.suggested("Account"), "Bo")
        self.org.freeze(self.bo)
        self.assertEqual(self.suggested("Account"), "Mia")

    def test_their_own_records_are_not_handed_over(self):
        self.account("Harbor", self.bo)
        self.org.freeze(self.bo)
        self.assertEqual(self.read().handovers(), [])

    LINE = "Couldn't check whether {} is frozen: {}. Someone with a frozen login may be about to leave."

    def no_row(self, *users):
        for login in [r for r in self.org.all("UserLogin") if r["UserId"] in users]:
            self.org.delete("UserLogin", login["Id"], purge=True)

    def said(self):
        """What the terminal and section 1 of the list say about frozen logins."""
        out = self.list()
        self.assertEqual(self.code, 0, out)
        both = [[line for line in text.splitlines() if "frozen" in line.casefold()] for text in (out, self.text("list.md").split("\n## ")[1])]
        self.assertEqual(*both)
        return both[0]

    def test_a_suggested_owner_without_a_row_is_named(self):
        self.account("Harbor", self.ana)
        self.no_row(self.mia)
        self.assertEqual(self.suggested("Account"), "Mia", "a missing row is normal and doesn't say someone is frozen")
        self.assertEqual(self.said(), [self.LINE.format("this login", "Mia")])

    def test_only_the_one_without_a_row_is_named_when_two_are_looked_up_together(self):
        for owner in (self.bo, self.vera):
            self.deal("Renewal", self.account("Copper", owner), self.ana)
        self.no_row(self.vera)
        self.assertEqual(self.said(), [self.LINE.format("this login", "Vera")])

    def test_someone_who_is_not_suggested_is_not_named(self):
        self.account("Harbor", self.ana)
        self.account("Copper", self.bo)
        self.no_row(self.bo, self.vera)
        self.assertEqual(self.said(), [])

    def test_a_refused_or_empty_answer_is_carried_on_with_and_said(self):
        self.account("Harbor", self.ana)
        self.deal("Renewal", self.account("Copper", self.bo), self.ana)

        def empty():
            self.org.no_access.clear()
            self.org.tables["UserLogin"].clear()
        for deny in (lambda: self.org.no_access.add("UserLogin"), empty):
            deny()
            self.assertEqual(self.said(), [self.LINE.format("these logins", "Bo, Mia").replace(" is ", " are ")])

    def test_many_people_are_counted(self):
        self.org.no_access.add("UserLogin")
        for i in range(7):
            self.deal(f"D{i}", self.account(f"A{i}", self.user(f"P{i}")), self.ana)
        self.assertEqual(self.said(), [self.LINE.format("these logins", "P0, P1, P2, P3, P4, and 2 more").replace(" is ", " are ")])

    def test_any_other_failure_stops_the_run(self):
        self.account("Harbor", self.ana)
        real = self.fake.rest
        self.fake.rest = lambda m, path, body: (503, "busy") if "UserLogin" in path else real(m, path, body)
        self.list()
        self.assertEqual(self.code, 1)

    def test_it_is_not_mentioned_when_it_could_be_checked_or_nobody_left(self):
        self.account("Harbor", self.ana)
        self.assertEqual(self.said(), [])
        self.org.tables["Account"].clear()
        self.org.no_access.add("UserLogin")
        self.assertEqual(self.said(), [])


class SpeedTests(unittest.TestCase):
    def test_accounts_without_a_website_are_not_compared_one_by_one(self):
        crm = jobs.Crm.__new__(jobs.Crm)
        crm.accounts = {str(i): {"Id": str(i), "Name": f"Company {i}", "Website": None, "ParentId": None, "CreatedDate": f"{i:06}"} for i in range(40000)}
        start = time.process_time()
        self.assertEqual(crm.twins(), [])
        self.assertLess(time.process_time() - start, 1)


if __name__ == "__main__":
    unittest.main()
