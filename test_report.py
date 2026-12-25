"""What the list command writes: the owner plan, the readable list and what stays behind."""
import csv
import os
import unittest
from unittest import mock

import files
from crm_case import CrmCase


class ReportCase(CrmCase):
    def setUp(self):
        super().setUp()
        self.bo = self.user("Bo Diaz")
        self.ana = self.gone("Ana Ortiz")

    def put(self, name, text):
        os.makedirs(self.path("c"), exist_ok=True)
        with open(self.path(f"c/{name}"), "w", encoding="utf-8") as f:
            f.write(text)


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


class ListFileTests(ReportCase):
    def md(self):
        self.list()
        self.assertEqual(self.code, 0, self.out)
        return self.text("list.md")

    def section(self, title):
        return self.md().split(f"## {title}\n")[1].split("\n## ")[0]

    def test_people_who_left(self):
        mia = self.user("Mia")
        self.org.get("User", self.ana)["ManagerId"] = mia
        deal = self.deal("Renewal", self.account("Harbor", self.bo), self.ana, CloseDate="2026-12-01")
        self.deal("Alone", None, self.gone("Cy"))
        self.org.add("Contact", Name="Dee", OwnerId=self.ana)
        self.org.add("Contact", Name="Zoe", OwnerId=self.ana)
        self.org.add("Task", Subject="Call back", OwnerId=self.ana)
        said = self.section("1. People who left")
        self.assertIn("### Ana Ortiz\n", said)
        self.assertIn(f"- Deal **Renewal** ({deal}), closes 2026-12-01. New owner: **Bo Diaz**. Owns the account. Also 20 days past its close date.", said)
        self.assertIn("Moving these normally can't be undone. Ana Ortiz's login is off, and Salesforce refuses to give a record back to a "
                      "login that is off.", said)
        self.assertIn("Stays with Ana Ortiz, because this tool doesn't move it: 2 contacts (Dee, Zoe), 1 open task (Call back). All of them are in left_behind.csv.", said)
        self.assertIn("New owner: **you choose**. No account owner or manager who can take it.", said)
        self.assertIn("Nothing else is still with Cy.", said)

    def test_stale_deals_by_rep(self):
        deal = self.deal("Renewal", None, self.bo, CloseDate="2026-12-01", LastActivityDate="2026-12-10")
        self.deal("Hers", None, self.ana, CloseDate="2026-12-01")
        said = self.section("2. Stale deals")
        self.assertIn(f"### Bo Diaz\n\n- **Renewal** ({deal}), 20 days past its close date (2026-12-01). What is the new close date?", said)
        self.assertNotIn("Hers", said)

    def test_a_rep_you_can_not_see_or_whose_login_is_off(self):
        robot = self.gone("Robot", UserType="AutomatedProcess")
        hidden = self.user("X")
        for owner in (robot, hidden):
            self.deal("D", None, owner, CloseDate="2026-12-01")
        self.org.hide(hidden)
        said = self.section("2. Stale deals")
        self.assertIn("### Robot (login is off)", said)
        self.assertIn("### Someone you can't see", said)

    def test_duplicates_side_by_side(self):
        old = self.account("Harbor", self.bo, Website="harbor.example", CreatedDate="2021-12-21T00:00:00.000+0000", LastActivityDate="2026-12-01")
        new = self.account("HA Group", self.bo, Website="harbor.example", CreatedDate="2026-12-11T00:00:00.000+0000")
        self.deal("Renewal", old, self.bo)
        said = self.section("3. Duplicate accounts")
        self.assertIn(f"""### Likely

- **HA Group** and **Harbor**. Same website domain (harbor.example).
  - HA Group ({new}): 10 days old, 0 open deals, no activity logged
  - Harbor ({old}): 5 years old, 1 open deal, last activity 2026-12-01
""", said)
        self.assertNotIn("### Possible", said)

    def test_a_clean_crm(self):
        self.account("Harbor", self.bo)
        md = self.md()
        self.assertEqual(md.count("Nothing here."), 3)

    def test_owners_you_can_not_see_are_said_first(self):
        self.account("Harbor", self.ana)
        self.org.hide(self.ana)
        self.assertTrue(self.section("1. People who left").startswith(
            "\n**1 record couldn't be checked.** Your Salesforce user can't see who owns it, so there is no telling whether that person left."))
        self.assertIn("People who left: 0 people with 0 open deals and 0 accounts\nNot checked: 1 record, because you can't see who owns it\n", self.out)
        self.assertNotIn("Nothing here.", self.section("1. People who left"))
        self.assertIn("Nothing found in what could be checked.", self.section("1. People who left"))
        self.account("Copper", self.ana)
        self.assertIn("**2 records couldn't be checked.** Your Salesforce user can't see who owns them", self.section("1. People who left"))
        self.org.hidden.clear()
        self.assertNotIn("checked", self.md() + self.out)

    def test_text_from_the_crm_can_not_add_links_or_html(self):
        self.account("![x](http://evil.example/a.png) <img src=y> **b** `c` \\\n# Big\x1b[2J", self.ana)
        md = self.md()
        self.assertIn(r"!\[x\](http\://evil.example/a.png) \<img src=y\> \*\*b\*\* \`c\` \\ # Big\[2J", md)
        self.assertNotIn("\n# Big", md)


    def test_a_bare_address_or_underscores_do_nothing_either(self):
        for name, shown in (("see https://evil.example", r"see https\://evil.example"), ("www.evil.example", r"www\.evil.example"),
                            ("WWW.evil.example", r"WWW\.evil.example"), ("a@evil.example", r"a\@evil.example"), ("__Big__ _deal_", r"\_\_Big\_\_ \_deal\_"),
                            ("~~old~~", r"\~\~old\~\~"), ("&lt;b&gt; &#64;", r"\&lt;b\&gt; \&#64;"), ("R&D: 50% a.b", "R&D: 50% a.b")):
            with self.subTest(name=name):
                self.org.tables["Account"].clear()
                self.account(name, self.ana)
                self.assertIn(f"- Account **{shown}** (001", self.md())


class StatusTests(ReportCase):
    def test_the_first_run_says_so(self):
        self.account("Harbor", self.ana)
        said = self.list()
        for text in (said, self.text("list.md")):
            self.assertIn("This is the first run, so there is nothing to compare with.", text)
        self.assertEqual(self.rows()[0]["status"], "")

    def test_the_next_run_says_what_changed(self):
        acct = self.account("Harbor", self.ana)
        fixed = self.account("Copper", self.ana)
        hidden = self.account("Ridge", self.ana)
        self.list("2026-12-14")
        self.org.get("Account", fixed)["OwnerId"] = self.bo
        self.org.hide(hidden)
        self.deal("Renewal", None, self.bo, CloseDate="2026-12-01")
        said, md = self.list(), self.text("list.md")
        for text in (said, md):
            self.assertIn("Since the last run on 2026-12-14: 1 new, 1 still open, 1 fixed, 1 can't tell.", text)
        self.assertIn(f"- Account **Harbor** ({acct}). New owner: **you choose**. Nobody with open deals there and no manager who can take it. "
                      "A person has to choose. *Still open since 2026-12-14.*", md)
        self.assertIn("Is this still alive? *New.*", md)
        self.assertIn(f"## Fixed since the last run\n\n- **Copper** ({fixed}): now with Bo Diaz", md)
        self.assertIn(f"## Can't tell\n\nThese were on the last list. They aren't on this one, and they aren't called fixed.\n\n- **Ridge** ({hidden}): "
                      "deleted for good, or you can't see it or its owner", md)
        self.assertEqual(self.rows()[0]["status"], "still open since 2026-12-14")

    def test_a_deal_with_two_problems_is_counted_once(self):
        deal = self.deal("Renewal", None, self.ana, CloseDate="2026-12-01")
        self.assertIn("Stale deals: 0", self.list("2026-12-14"))
        self.assertIn("0 new, 1 still open", self.list())
        self.org.get("Opportunity", deal).update(IsClosed=True, IsWon=True)
        self.assertIn("0 new, 0 still open, 1 fixed", self.list("2026-12-28"))
        self.assertEqual(self.text("list.md").count("closed as won"), 1)

    def test_the_summary(self):
        self.account("Harbor", self.ana)
        self.deal("Renewal", None, self.ana)
        for i in "AB":
            self.account(i, self.bo, Website="ridge.example")
        self.deal("Late", None, self.bo, CloseDate="2026-12-01")
        said = self.list()
        for line in ("Cleanup list for Demo Org, 2026-12-21", "People who left: 1 person with 1 open deal and 1 account", "Stale deals: 1",
                     "Duplicate accounts: 1 likely, 0 possible", f"Read {self.path('c/list.md')}"):
            self.assertIn(line + "\n", said)


class LeftBehindFileTests(ReportCase):
    def test_everything_that_stays_is_named(self):
        self.account("Harbor", self.ana)
        ids = [self.org.add("Contact", Name=f"C{i}", OwnerId=self.ana) for i in range(7)]
        self.org.add("Lead", Name="Eli", OwnerId=self.ana)
        self.list()
        rows = self.rows("left_behind.csv")
        self.assertEqual(rows[0], {"still_with": "Ana Ortiz", "type": "contact", "name": "C0", "record_id": ids[0]})
        self.assertEqual([r["name"] for r in rows], [f"C{i}" for i in range(7)] + ["Eli"])
        self.assertIn("7 contacts (C0, C1, C2, C3, C4, and 2 more), 1 lead (Eli). All of them are in left_behind.csv.", self.text("list.md"))


class EarlierFilesTests(ReportCase):
    def test_a_file_this_tool_did_not_make_is_never_replaced(self):
        self.account("Harbor", self.ana)
        for name, text in (("list.md", "# My notes\n"), ("owner_plan.csv", "name,phone\nx,1\n"), ("left_behind.csv", "still_with,notes\n"),
                           ("owner_plan.csv", "")):
            with self.subTest(name=name):
                self.put(name, text)
                hits = self.fake.hits
                self.assertIn(f"{name} is there already and wasn't made by this tool. Use another folder.", self.list())
                self.assertEqual((self.code, self.fake.hits, os.listdir(self.path("c")), self.text(name)), (1, hits, [name], text))
                os.unlink(self.path(f"c/{name}"))

    def kept(self, name, n=1):
        return (f"Your last {name} was changed by hand, so it's kept as {self.path('c/' + name.replace('.csv', f'_old_{n}.csv'))}.\n")

    def test_a_file_someone_worked_on_is_kept_under_another_name(self):
        self.account("Harbor, Inc", self.ana)
        self.org.add("Contact", Name="Dee", OwnerId=self.ana)
        for name, row, column, value in (
                ("owner_plan.csv", 0, "approve", "yes"), ("owner_plan.csv", 0, "new_owner", "Bo Diaz"), ("owner_plan.csv", 0, "note", "ask Bo first"),
                ("owner_plan.csv", 0, "my own column", "call them"), ("left_behind.csv", 0, "name", "Dee, done")):
            with self.subTest(column=column):
                self.list()
                self.assertNotIn("kept as", self.out)
                rows = self.rows(name)
                rows[row][column] = value
                self.save_rows(name, rows)
                text = self.text(name)
                self.assertIn(self.kept(name), self.list())
                self.assertEqual(self.code, 0)
                old = name.replace(".csv", "_old_1.csv")
                self.assertEqual(self.text(old), text)
                self.assertNotEqual(self.text(name), text)
                os.unlink(self.path(f"c/{old}"))

    def save_rows(self, name, rows, **how):
        with open(self.path(f"c/{name}"), "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, list(rows[0]), **how)
            w.writeheader()
            w.writerows(rows)

    def test_the_next_one_gets_another_number(self):
        self.account("Harbor", self.ana)
        self.list()
        for n in (1, 2):
            rows = self.rows()
            rows[0]["approve"] = "yes"
            self.save_rows("owner_plan.csv", rows)
            self.assertIn(self.kept("owner_plan.csv", n), self.list())
            self.assertEqual(self.rows()[0]["approve"], "")

    def test_a_file_that_was_only_opened_and_saved_is_replaced(self):
        self.account("Harbor", self.ana)
        self.list()
        self.save_rows("owner_plan.csv", [{**r, "": ""} for r in self.rows()], delimiter=";", quoting=csv.QUOTE_ALL)
        self.assertNotIn("kept as", self.list())
        self.assertEqual(sorted(os.listdir(self.path("c"))), ["last_run.json", "left_behind.csv", "list.md", "owner_plan.csv"])

    def test_when_there_is_no_telling_it_is_kept(self):
        self.account("Harbor", self.ana)
        self.list()
        os.unlink(self.path("c/last_run.json"))
        self.assertIn("There is no telling whether your last owner_plan.csv was changed by hand, so it's kept as", self.list())

    def test_a_failed_run_changes_no_file(self):
        self.account("Harbor", self.ana)
        self.list("2026-12-14")
        before = {n: self.text(n) for n in os.listdir(self.path("c"))}
        self.account("Copper", self.ana)
        calls = self.fake.hits
        self.list()
        for n in range(1, self.fake.hits - calls + 1):  # every read of the run fails once
            for name, text in before.items():
                self.put(name, text)
            real, self.left = self.fake.rest, n - 2  # the first call is the SOAP one

            def rest(*args):
                self.left -= 1
                return (503, "busy") if self.left < 0 else real(*args)
            if n == 1:
                self.fake.answer_next("SOAP", 503, "busy")
            else:
                self.fake.rest = rest
            with self.subTest(call=n):
                self.list()
                self.assertEqual((self.code, {f: self.text(f) for f in os.listdir(self.path("c"))}), (1, before), self.out)
            self.fake.rest = real

    def while_reading(self, change):
        """Run list, and let a person do something to a file halfway through."""
        real, self.left = self.fake.rest, 3

        def rest(*args):
            self.left -= 1
            if not self.left:
                change()
            return real(*args)
        self.fake.rest = rest
        self.list()
        self.fake.rest = real
        self.assertEqual((self.code, self.left < 0), (0, True), self.out)

    def test_a_file_saved_while_the_list_is_made_is_kept(self):
        self.account("Harbor", self.ana)
        self.org.add("Contact", Name="Dee", OwnerId=self.ana)
        for name in ("owner_plan.csv", "left_behind.csv"):
            for encoding in ("utf-8", "utf-16"):  # one that can't be read may hold work too
                with self.subTest(name=name, encoding=encoding):
                    self.list()
                    text = self.text(name).replace("Ana Ortiz", "Ana, ask Bo").encode(encoding)

                    def save():
                        with open(self.path(f"c/{name}"), "wb") as f:
                            f.write(text)
                    self.while_reading(save)
                    self.assertIn(self.kept(name), self.out)
                    old = self.path(f"c/{name}".replace(".csv", "_old_1.csv"))
                    with open(old, "rb") as f:
                        self.assertEqual(f.read(), text)
                    os.unlink(old)

    def test_a_file_saved_right_after_the_tool_wrote_it_is_kept_next_time(self):
        self.account("Harbor", self.ana)
        real = files.save

        def save(path, text, *how):
            real(path, text, *how)
            if path.endswith("owner_plan.csv"):
                real(path, text.replace("Ana Ortiz", "Ana, ask Bo"), *how)
        with mock.patch.object(files, "save", save):
            self.list()
        self.assertIn(self.kept("owner_plan.csv"), self.list())

    def test_a_file_that_came_or_went_while_the_list_was_made(self):
        self.account("Harbor", self.ana)
        self.while_reading(lambda: self.put("owner_plan.csv", "name\nmine\n"))
        self.assertIn("There is no telling whether your last owner_plan.csv was changed by hand, so it's kept as", self.out)
        self.assertEqual(self.text("owner_plan_old_1.csv"), "name\nmine\n")
        self.while_reading(lambda: os.unlink(self.path("c/owner_plan.csv")))
        self.assertNotIn("kept as", self.out)
        self.assertEqual(len(self.rows()), 1)


class NextStepTests(CrmCase):
    def test_it_says_how_to_go_on_when_there_is_something_to_approve(self):
        said = self.list()
        self.assertNotIn("type yes", said + self.text("list.md"))
        self.account("Copper", self.gone("Ana", ManagerId=self.user("Mia")))
        said = self.list()
        self.assertIn(f"To give records a new owner, type yes next to them in {self.path('c/owner_plan.csv')}. Then run:\n"
                      f"python3 cleanup.py apply {self.path('c/owner_plan.csv')}\n", said)
        self.assertIn("To move any of these, type yes next to them in owner_plan.csv.", self.text("list.md"))


class SpreadsheetFileTests(ReportCase):
    """What a spreadsheet does to a file doesn't make it someone else's. `list` takes back whatever `apply` takes."""

    def setUp(self):
        super().setUp()
        self.account("Harbor", self.ana)
        self.org.add("Contact", Name="Dee", OwnerId=self.ana)
        self.list("2026-12-14")

    def test_added_columns_and_empty_ones_at_the_end(self):
        for name in ("owner_plan.csv", "left_behind.csv"):
            head, *rows = self.text(name).splitlines()
            for extra in (",my notes", ",,,", ";"):
                with self.subTest(name=name, extra=extra):
                    lines = [head + extra] + [r + "," * extra.count(",") for r in rows]
                    self.put(name, "\n".join(lines if extra != ";" else [x.replace(",", ";") for x in [head] + rows]))
                    self.list()
                    self.assertEqual(self.code, 0, self.out)

    def test_another_text_format_is_called_that(self):
        for name in ("owner_plan.csv", "left_behind.csv"):
            for encoding in ("utf-16", "utf-16-le", "utf-16-be"):
                with self.subTest(name=name, encoding=encoding):
                    text = self.text(name)
                    with open(self.path(f"c/{name}"), "wb") as f:
                        f.write(text.encode(encoding))
                    self.list()
                    self.assertEqual(self.code, 1)
                    self.assertIn(f"{name} was saved in another text format. Save it again as CSV UTF-8.", self.out)
                    self.assertNotIn("wasn't made by this tool", self.out)
                    self.put(name, text)


if __name__ == "__main__":
    unittest.main()
