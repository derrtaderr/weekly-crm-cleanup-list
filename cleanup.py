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
    sf = salesforce.connect()
    me = sf.whoami()
    out = {name: os.path.join(args.out, name) for name in ("list.md", "owner_plan.csv", "last_run.json")}
    last = weekly.load(out["last_run.json"], me["org"], args.today)
    crm = jobs.Crm(sf, args.today)
    change = weekly.compare(crm, last)
    text = report.markdown(crm, change, me["org_name"])  # reads what stays behind, so do it before any file changes
    os.makedirs(args.out, exist_ok=True)
    files.save(out["list.md"], text)
    files.save_csv(out["owner_plan.csv"], report.PLAN, report.plan_rows(crm, change, me["org"], uuid.uuid4().hex[:12]))
    weekly.save(out["last_run.json"], me["org"], args.today, change)
    print("\n".join([f"Cleanup list for {clean(me['org_name'])}, {args.today}", *report.summary(crm, change), "", f"Read {out['list.md']}"]))
    return 0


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
