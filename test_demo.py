"""The made-up company has a known answer, the demo tells the truth, and the README's examples come from it."""
import datetime as dt
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import cleanup
import fake_salesforce
import jobs
import salesforce

HERE = os.path.dirname(os.path.abspath(__file__))


class AnswerKeyTests(unittest.TestCase):
    """What the list has to find in the demo company, and what it has to leave out."""

    @classmethod
    def setUpClass(cls):
        cls.org = fake_salesforce.demo_org()
        fake = fake_salesforce.FakeSalesforce(cls.org)
        cls.addClassCleanup(fake.close)
        with mock.patch.dict(os.environ, {"SF_INSTANCE_URL": fake.url, "SF_ACCESS_TOKEN": cls.org.token}):
            cls.crm = jobs.Crm(salesforce.connect(), dt.date(2026, 12, 21))
        cls.accounts = [a["Name"] for a in cls.org.all("Account")]

    def test_people_who_left(self):
        self.assertEqual([(h.row["Name"], h.person["Name"], h.new and h.new["Name"], h.why) for h in self.crm.handovers()], [
            ("Harbor renewal", "Sam Reed", "Bo Diaz", "Owns the account."),
            ("Old Mill pilot", "Sam Reed", "Lena Fox", "Owns the account."),
            ("Copper Kettle Foods", "Sam Reed", "Lena Fox", "The only active person with open deals there."),
            # Two people have deals there and Sam's manager left too.
            ("Tidewater Labs", "Sam Reed", "Priya Nair",
             "Its open deals belong to 2 active people, so this is the nearest active manager above Sam Reed."),
        ])

    def test_what_is_not_about_someone_who_left(self):
        users = {u["Name"]: u for u in self.org.all("User")}
        owned = {r["Name"]: r["OwnerId"] for kind in ("Account", "Opportunity") for r in self.org.all(kind)}
        self.assertEqual((users["Import Bot"]["IsActive"], owned["Fern Florists"]), (False, users["Import Bot"]["Id"]), "a system user, not a person")
        self.assertEqual(owned["Harbor first year"], users["Sam Reed"]["Id"], "a closed deal stays as it is")
        listed = {h.row["Name"] for h in self.crm.handovers()}
        self.assertFalse(listed & {"Fern Florists", "Harbor first year"})

    def test_stale_deals(self):
        self.assertEqual([(s.row["Name"], s.rep["Name"], s.days, s.question, s.owner_left) for s in self.crm.stale()], [
            ("Ridgeway pilot", "Bo Diaz", 24, "What is the new close date?", False),
            ("Quarry seats", "Lena Fox", 52, "No activity in 30 days. Is this still alive?", False),
            ("Old Mill pilot", "Sam Reed", 21, "No activity was ever logged. Is this still alive?", True),
        ])
        self.assertEqual([d["CloseDate"] for d in self.org.all("Opportunity") if d["Name"] == "Harbor add-on"], ["2026-12-21"], "closes today, so not stale")

    def test_duplicates(self):
        self.assertEqual([(t.row["Name"], t.other["Name"], t.how) for t in self.crm.twins()],
                         [("Brightwater", "Brightwater Inc.", "likely"), ("Fern Florists LLC", "Fern Florists", "possible")])
        self.assertEqual(self.accounts.count("Lakeside Partners"), 2, "one name, two websites, so two companies")
        alder = {a["Name"]: a for a in self.org.all("Account") if a["Name"].startswith("Alder")}
        self.assertEqual(alder["Alder Group Canada"]["ParentId"], alder["Alder Group"]["Id"], "linked on purpose")
        self.assertEqual(jobs.site(alder["Alder Group Canada"]["Website"]), jobs.site(alder["Alder Group"]["Website"]))

    def test_what_stays_behind(self):
        (left,) = self.crm.left_behind(self.crm.handovers()).values()
        self.assertEqual([(what, r["Name"]) for what, r in left],
                         [("contact", "Dee Moss"), ("contact", "Raj Bell"), ("lead", "Ira Voss"), ("task", "Send the new price")])


class DemoTests(unittest.TestCase):
    """Two weeks at the made-up company, with the real commands."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.dir)
        env = {k: v for k, v in os.environ.items() if not k.startswith("SF_")}
        # Twice, because the files of the first time are still there.
        cls.runs = [subprocess.run([sys.executable, os.path.join(HERE, "demo.py")], cwd=cls.dir, env=env, capture_output=True, text=True) for _ in "12"]
        cls.out = cls.runs[0].stdout

    def in_order(self, *lines):
        at = 0
        for line in lines:
            self.assertIn(line, self.out[at:], f"missing or in another place: {line}")
            at = self.out.index(line, at) + len(line)

    def test_it_runs_and_a_second_time_says_the_same(self):
        for done in self.runs:
            self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout)
        self.assertEqual(self.runs[0].stdout, self.runs[1].stdout)

    def test_the_story(self):
        self.in_order(
            "Week 1", "$ python3 cleanup.py list --out demo-out --today 2026-12-21", "This is the first run",
            "type yes", "Harbor renewal", "$ python3 cleanup.py apply demo-out/owner_plan.csv\n", "SKIPPED. Since the plan was made someone else owns it now.",
            "Normally can't be undone, 3 records: Sam Reed's login is off", "Nothing was written. 3 would move, 1 skipped.",
            "$ python3 cleanup.py apply demo-out/owner_plan.csv --write", "3 moved, 1 skipped.",
            "$ python3 cleanup.py apply demo-out/owner_plan.csv --write", "0 moved, 3 already done, 1 skipped.",
            "Week 2", "$ python3 cleanup.py list --out demo-out --today 2026-12-28",
            "Since the last run on 2026-12-21: 3 new, 3 still open, 6 fixed.",
            "$ python3 cleanup.py undo demo-out/undo.jsonl\n", "Expect this to fail for 3 records", "$ python3 cleanup.py undo demo-out/undo.jsonl --write",
            "NOT UNDONE. Salesforce won't give a record to someone whose login is off", "0 undone, 3 not undone.",
            "$ python3 cleanup.py undo demo-out/undo.jsonl --write", "3 undone.")

    def test_it_says_which_part_was_never_seen_on_a_real_salesforce(self):
        self.assertIn("This last step was only tried on the stand-in, not on a real Salesforce.", self.out)

    def test_the_second_list(self):
        with open(os.path.join(self.dir, "demo-out/list.md"), encoding="utf-8") as f:
            text = f.read()
        for words in ("**Quarry seats** (006000001000023AAA), 59 days past its close date (2026-10-30). No activity in 30 days. Is this still alive? "
                      "*Still open since 2026-12-21.*", "*New.*", "## Fixed since the last run"):
            self.assertIn(words, text)


    def test_the_metrics_commands_count_what_the_demo_did(self):
        with open(os.path.join(HERE, ".vibecodepm/metrics.md"), encoding="utf-8") as f:
            patterns = re.findall("grep -c '(.+)'", f.read())
        with open(os.path.join(self.dir, "demo-out/undo.jsonl"), encoding="utf-8") as f:
            lines = f.readlines()
        self.assertEqual({p: sum(p in line for line in lines) for p in patterns},
                         {'"verified": true': 3, '"state": "done"': 3, '"state": "undone"': 3, '"found": true': 0})

    # The README's examples come from the demo, so they are checked against it.

    def readme(self):
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as f:
            return f.read()

    def blocks(self, kind):
        return re.findall(rf"```{kind}\n(.*?)```", self.readme(), re.S)

    def test_the_readme_shows_what_the_demo_prints(self):
        shown = self.blocks("text")
        self.assertTrue(shown)
        for block in shown:
            self.in_order(*(line + "\n" for line in block.splitlines() if line and line != "..."))

    def test_the_readme_shows_the_list_the_demo_writes(self):
        with open(os.path.join(self.dir, "demo-out/list.md"), encoding="utf-8") as f:
            real = f.read().splitlines()
        (block,) = self.blocks("markdown")
        for line in block.splitlines():
            self.assertIn(line, real)

    def test_the_readme_commands_work_and_name_every_option(self):
        text = self.readme()
        commands = [shlex.split(line, comments=True)[2:] for block in self.blocks("bash") for line in block.splitlines()
                    if line.startswith("python3 cleanup.py")]
        self.assertEqual({c[0] for c in commands}, {"list", "apply", "undo"})
        for c in commands:
            cleanup.parser().parse_args(c)  # exits if it can't be read
        (subs,) = [a for a in cleanup.parser()._actions if a.dest == "command"]
        for name, sub in subs.choices.items():
            for option in sub._option_string_actions:
                if option not in ("-h", "--help"):
                    self.assertIn(f"`{option}", text, f"{name} {option} isn't in the README")

    def test_the_readme_is_plain_and_private(self):
        for bad in ("\u2014", "\u2013", "/Users/", "/home/", "demo-token"):
            self.assertNotIn(bad, self.readme())


class PaperTests(unittest.TestCase):
    """The spec and the product notes name tests, so the names have to be real."""

    def text(self, name):
        with open(os.path.join(HERE, name), encoding="utf-8") as f:
            return f.read()

    def test_the_spec_names_every_test_file(self):
        named = set(re.findall(r"unittest (test_\w+)", self.text("docs/SPEC.md")))
        self.assertEqual(named, {f[:-3] for f in os.listdir(HERE) if f.startswith("test_") and f.endswith(".py")})

    def test_the_metrics_name_real_tests(self):
        text = self.text(".vibecodepm/metrics.md")
        named = re.findall(r"`(test_\w+\.\w+)`", text)
        self.assertTrue(named)
        suite = unittest.defaultTestLoader.loadTestsFromNames(named)
        self.assertGreaterEqual(suite.countTestCases(), len(named))

    def test_the_flow_quotes_what_the_tool_says(self):
        code = "".join(self.text(f) for f in ("cleanup.py", "report.py", "undo_record.py", "weekly.py"))
        quotes = re.findall(r'"([^"]+)"', self.text(".vibecodepm/flow.md").split("## States")[1])
        self.assertTrue(quotes)
        for q in quotes:
            self.assertIn(q, code)


class PracticeServerTests(unittest.TestCase):
    def test_it_prints_the_two_settings_and_answers(self):
        p = subprocess.Popen([sys.executable, "-u", os.path.join(HERE, "fake_salesforce.py"), "--port", "0"], stdout=subprocess.PIPE, text=True,
                             preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))  # a shell's background job ignores Ctrl-C
        self.addCleanup(p.stdout.close)
        try:
            lines = [p.stdout.readline().strip() for _ in range(2)]
            env = dict(line.removeprefix("export ").split("=", 1) for line in lines)
            with mock.patch.dict(os.environ, env):
                self.assertEqual(salesforce.connect().whoami()["org_name"], "Demo Org")
        finally:
            p.send_signal(signal.SIGINT)
            self.assertEqual(p.wait(10), 0)


if __name__ == "__main__":
    unittest.main()
