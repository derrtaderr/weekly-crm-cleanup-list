#!/usr/bin/env python3
"""A weekly cleanup list for Salesforce: records of people who left, stale deals, likely duplicate accounts.

Standard library only. It reads the address from SF_INSTANCE_URL and an access token from SF_ACCESS_TOKEN.

    python3 cleanup.py list
    python3 cleanup.py apply cleanup/owner_plan.csv
"""
import argparse
import datetime as dt
import os
import sys
import uuid
from collections import Counter

import files
import jobs
import report
import salesforce
import weekly
from salesforce import Problem, clean


def cmd_list(args):
    out = {name: os.path.join(args.out, name) for name in ("list.md", "owner_plan.csv", "left_behind.csv", "last_run.json")}
    for name, start in (("list.md", report.TITLE), ("owner_plan.csv", report.PLAN), ("left_behind.csv", report.LEFT)):
        if not files.ours(out[name], start):
            raise Problem(f"{out[name]} is there already and wasn't made by this tool. Use another folder.")
    approved = os.path.exists(out["owner_plan.csv"]) and any((r["approve"] or "").strip() for _, r in files.read_csv(out["owner_plan.csv"], report.PLAN, ""))
    sf = salesforce.connect()
    me = sf.whoami()
    last = weekly.load(out["last_run.json"], me["org"], args.today)
    crm = jobs.Crm(sf, args.today)
    change, stays = weekly.compare(crm, last), crm.left_behind(crm.handovers())
    # Everything has been read. Files change only from here on.
    os.makedirs(args.out, exist_ok=True)
    print("\n".join([f"Cleanup list for {clean(me['org_name'])}, {args.today}", *report.summary(crm, change), ""]))
    if approved:
        print(f"Your last plan has a yes in it, so it's kept as {keep_aside(out['owner_plan.csv'])}. The new one starts empty.")
    files.save(out["list.md"], report.markdown(crm, change, stays, me["org_name"]))
    files.save_csv(out["left_behind.csv"], report.LEFT, report.left_rows(crm, stays))
    files.save_csv(out["owner_plan.csv"], report.PLAN, report.plan_rows(crm, change, me["org"], uuid.uuid4().hex[:12]))
    weekly.save(out["last_run.json"], me["org"], args.today, change)
    print(f"Read {out['list.md']}")
    return 0


def keep_aside(path):
    """Give a plan someone worked on another name. Returns that name."""
    base, n = path.removesuffix(".csv"), 1
    while os.path.exists(f"{base}_old_{n}.csv"):
        n += 1
    os.rename(path, f"{base}_old_{n}.csv")
    return f"{base}_old_{n}.csv"


# --- apply ---------------------------------------------------------------------------------------------------

def read_plan(path, org):
    """The approved rows of a plan, as (line number, row)."""
    rows = files.read_csv(path, report.PLAN, "Use the owner_plan.csv that list wrote.")
    approved = [(line, r) for line, r in rows if (r["approve"] or "").strip().lower() == "yes"]
    odd = sum(bool((r["approve"] or "").strip()) for _, r in rows) - len(approved)
    if odd:
        print(f"{odd} {'row has' if odd == 1 else 'rows have'} something else in approve and were left out. Only the word yes counts.")
    return approved


class Move:
    """One approved row, checked against what Salesforce holds now."""

    def __init__(self, sf, row):
        self.id, self.kind = row["record_id"], salesforce.kind_of(row["record_id"])
        self.row = sf.find(self.kind, ["Name", "OwnerId"], "Id", [self.id])[0]
        self.old = sf.find("User", ["Name"], "Id", [self.row["OwnerId"]])[0]
        self.new = sf.find("User", ["Name"], "Id", [row["new_owner"].split("(")[1].rstrip(")")])[0]

    def __str__(self):
        return clean(f"{self.row['Name']} ({self.id}): {self.old['Name']} -> {self.new['Name']}")


def cmd_apply(args):
    sf = salesforce.connect()
    approved = read_plan(args.plan, sf.whoami()["org"])
    if not approved:
        print("No rows are approved, so there is nothing to do.")
        return 0
    return dry_run(sf, approved)


def dry_run(sf, approved):
    old = Counter()
    for _, row in approved:
        move = Move(sf, row)
        print(move)
        old[move.old["Name"]] += 1
    print()
    for name, n in old.items():
        print(clean(f"Normally can't be undone, {report.count(n, 'record')}: {name}{report.OFF}"))
    print(f"\nDry run. Nothing was written. {len(approved)} would move.")
    print("If that is right, run the same command again with --write.")
    return 0


# --- command line --------------------------------------------------------------------------------------------

def parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser("list", help="write the cleanup list. Only reads from Salesforce")
    c.add_argument("--out", default="cleanup", metavar="FOLDER", help="where to put the files (default: cleanup)")
    c.add_argument("--today", type=dt.date.fromisoformat, default=dt.date.today(), metavar="YYYY-MM-DD", help="use another date as today")
    c.set_defaults(run=cmd_list)
    c = sub.add_parser("apply", help="show what the rows you approved would change. With --write, change it")
    c.add_argument("plan", metavar="PLAN.csv")
    c.set_defaults(run=cmd_apply)
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.run(args)
    except Problem as e:
        print(e, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
