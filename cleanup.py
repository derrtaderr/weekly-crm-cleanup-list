#!/usr/bin/env python3
"""A weekly cleanup list for Salesforce: records of people who left, stale deals, likely duplicate accounts.

Standard library only. It reads the address from SF_INSTANCE_URL and an access token from SF_ACCESS_TOKEN.

    python3 cleanup.py list
"""
import argparse
import datetime as dt
import os
import sys
import uuid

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


def parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser("list", help="write the cleanup list. Only reads from Salesforce")
    c.add_argument("--out", default="cleanup", metavar="FOLDER", help="where to put the files (default: cleanup)")
    c.add_argument("--today", type=dt.date.fromisoformat, default=dt.date.today(), metavar="YYYY-MM-DD", help="use another date as today")
    c.set_defaults(run=cmd_list)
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
