#!/usr/bin/env python3
"""See two weeks of cleanup.py from start to end, without a Salesforce account.

    python3 demo.py

It starts a small stand-in for Salesforce on this machine, fills it with a made-up company, and runs the real
commands against it. The files it makes are in demo-out/ for you to open.
"""
import csv
import os
import shlex
import sys
from unittest import mock

import cleanup
import fake_salesforce

OUT = "demo-out"
PLAN, UNDO = f"{OUT}/owner_plan.csv", f"{OUT}/undo.jsonl"


def say(text):
    print(f"\n--- {text} ---")


def run(*argv, expect=0):
    """Print a command, then run it. Returns whether it ended the way the story says."""
    print(f"\n$ python3 cleanup.py {shlex.join(argv)}")
    return cleanup.main(argv) == expect


def record(org, kind, name):
    return next(r for r in org.all(kind) if r["Name"] == name)


def approve_all():
    """What a person does in a spreadsheet: type yes next to the rows they agree with."""
    with open(PLAN, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["approve"] = "yes"
        print(f"[yes] {r['type']} {r['name']} -> {r['new_owner'].split(' (')[0]}. {r['why']}")
    with open(PLAN, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def a_week_passes(org):
    """People work through the list, and new problems turn up."""
    record(org, "Opportunity", "Ridgeway pilot")["CloseDate"] = "2027-02-26"
    org.delete("Account", record(org, "Account", "Brightwater")["Id"])
    org.add("Account", Name="Quarry Stone Inc", Website="quarrystone.example", OwnerId=record(org, "User", "Bo Diaz")["Id"],
            CreatedDate="2026-12-23T09:00:00.000+0000")


def main():
    for name in os.listdir(OUT) if os.path.isdir(OUT) else ():  # left from the last time
        if name.startswith(("owner_plan", "undo.jsonl", "last_run.json")):
            os.unlink(f"{OUT}/{name}")
    fake = fake_salesforce.FakeSalesforce(fake_salesforce.demo_org())
    org = fake.org
    try:
        with mock.patch.dict(os.environ, {"SF_INSTANCE_URL": fake.url, "SF_ACCESS_TOKEN": org.token}):
            print("A made-up company. Sam Reed left. Nothing here touches a real Salesforce.")
            say("Week 1: what is wrong")
            went = [run("list", "--out", OUT, "--today", "2026-12-21")]
            say("A person reads the plan and types yes. The demo does it here")
            approve_all()
            say("Meanwhile someone gives Old Mill pilot to Priya Nair by hand")
            record(org, "Opportunity", "Old Mill pilot")["OwnerId"] = record(org, "User", "Priya Nair")["Id"]
            say("Look first")
            went.append(run("apply", PLAN, expect=1))
            say("Then write")
            went.append(run("apply", PLAN, "--write", expect=1))
            say("Once more. Nothing is written twice")
            went.append(run("apply", PLAN, "--write", expect=1))
            a_week_passes(org)
            say("Week 2: what is new, still open and fixed")
            went.append(run("list", "--out", OUT, "--today", "2026-12-28"))
            say("Someone wants the records back with Sam Reed")
            went.append(run("undo", UNDO))
            went.append(run("undo", UNDO, "--write", expect=1))
            say("The same, where an admin lets records go to people whose login is off")
            print("This last step was only tried on the stand-in, not on a real Salesforce.")
            org.allow_inactive_owners = True
            went.append(run("undo", UNDO, "--write"))
            print(f"\nOpen {OUT}/list.md to see the list of week 2.")
    finally:
        fake.close()
    return 0 if all(went) else 1


if __name__ == "__main__":
    sys.exit(main())
