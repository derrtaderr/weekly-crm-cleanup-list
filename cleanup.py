#!/usr/bin/env python3
"""A weekly cleanup list for Salesforce: records of people who left, stale deals, likely duplicate accounts.

Standard library only. It reads the address from SF_INSTANCE_URL and an access token from SF_ACCESS_TOKEN.

    python3 cleanup.py list
    python3 cleanup.py apply cleanup/owner_plan.csv
    python3 cleanup.py undo cleanup/undo.jsonl
"""
import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import sys
import unicodedata
import uuid
from collections import Counter

import files
import jobs
import report
import salesforce
import undo_record
import weekly
from salesforce import Problem, Unknown, clean


CSVS = {"owner_plan.csv": report.PLAN, "left_behind.csv": report.LEFT}


def cmd_list(args):
    out = {name: os.path.join(args.out, name) for name in ("list.md", "owner_plan.csv", "left_behind.csv", "last_run.json")}
    if not files.ours(out["list.md"], report.TITLE):
        raise not_ours(out["list.md"])
    for name, columns in CSVS.items():
        try:
            if os.path.exists(out[name]):
                files.read_csv(out[name], columns, "")
        except files.WrongFile:
            raise not_ours(out[name]) from None
    sf = salesforce.connect()
    me = sf.whoami()
    last = weekly.load(out["last_run.json"], me["org"], args.today)
    crm = jobs.Crm(sf, args.today)
    change, stays = weekly.compare(crm, last), crm.left_behind(crm.handovers())
    # Everything has been read. Files change only from here on.
    os.makedirs(args.out, exist_ok=True)
    print("\n".join([f"Cleanup list for {clean(me['org_name'])}, {args.today}", *report.summary(crm, change), ""]))
    wrote = (last or {}).get("wrote", {})
    files.save(out["list.md"], report.markdown(crm, change, stays, me["org_name"]))
    for name, rows in (("left_behind.csv", report.left_rows(crm, stays)),
                       ("owner_plan.csv", report.plan_rows(crm, change, me["org"], uuid.uuid4().hex[:12]))):
        if changed(out[name], CSVS[name], wrote.get(name)):  # looked at only now, because someone may have saved it while we were reading
            why = f"Your last {name} was changed by hand" if name in wrote else f"There is no telling whether your last {name} was changed by hand"
            print(f"{why}, so it's kept as {keep_aside(out[name])}.")
        files.save_csv(out[name], CSVS[name], rows)
    wrote = {name: files.digest(files.read_csv(out[name], columns, "")) for name, columns in CSVS.items()}
    weekly.save(out["last_run.json"], me["org"], args.today, change, wrote)
    print(f"Read {out['list.md']}")
    if crm.handovers():
        if not crm.frozen_known:
            print(report.FROZEN)
        plan = out["owner_plan.csv"]
        print(f"To give records a new owner, type yes next to them in {plan}. Then run:\npython3 cleanup.py apply {shlex.quote(plan)}")
    return 0


def not_ours(path):
    return Problem(f"{path} is there already and wasn't made by this tool. Use another folder.")


def changed(path, columns, wrote):
    """Whether a CSV file holds anything but what this tool wrote. One that can't be read may."""
    try:
        rows = files.read_csv(path, columns, "")
    except FileNotFoundError:
        return False
    except Problem:
        return True
    return bool(rows) and files.digest(rows) != wrote


def keep_aside(path):
    """Give a file someone worked on another name. Returns that name."""
    base, n = path.removesuffix(".csv"), 1
    while os.path.exists(f"{base}_old_{n}.csv"):
        n += 1
    os.rename(path, f"{base}_old_{n}.csv")
    return f"{base}_old_{n}.csv"


# --- apply ---------------------------------------------------------------------------------------------------

def read_plan(path, org):
    """The approved rows of a plan, as (line number, row), after checking the whole plan was made for this org."""
    rows = files.read_csv(path, report.PLAN, "Use the owner_plan.csv that list wrote.")
    for line, r in rows:
        sound = (salesforce.kind_of(r["record_id"]) in jobs.KIND and salesforce.full_id(r["owner_id"], "User") and r["plan_id"]
                 and salesforce.full_id(r["org_id"], "Organization"))
        if not sound:
            raise Problem(f"{path} line {line} is damaged or was cut short. Run list again.")
        if r["org_id"] != org:
            raise Problem(f"{path} line {line} was made for another Salesforce org. Run list again on this one.")
    approved = [(line, r) for line, r in rows if (r["approve"] or "").strip().lower() == "yes"]
    odd = sum(bool((r["approve"] or "").strip()) for _, r in rows) - len(approved)
    if odd:
        print(f"{odd} {'row has' if odd == 1 else 'rows have'} something else in approve and were left out. Only the word yes counts.")
    return approved


class Skip(Problem):
    """The record isn't what the person approved any more, so it's left alone."""


class Held(Problem):
    """An earlier write to this record was never settled. The other rows can go on."""


def same_text(a, b):
    """Whether two names are the same, however a spreadsheet or a person typed them."""
    def plain(text):
        text = clean(files.without_marks(text or ""))
        return unicodedata.normalize("NFC", (text[1:] if text[:1] == "'" else text).casefold())
    return plain(a) == plain(b)


def new_owner(sf, text):
    """The active person a new_owner cell names. Salesforce would also accept a system user, so this has to refuse one."""
    typed = (text or "").strip()
    typed = typed[1:] if typed[:1] == "'" else typed  # added to keep a spreadsheet from running it
    text = clean(typed)
    if not text:
        raise Problem("new_owner is empty. Type a name, an email or a user id.")
    fields = ["Name", "IsActive", "UserType", "Email", "Username"]
    named = re.fullmatch(r"(.*?)\s*\((005\w+)\)", text)
    uid = salesforce.full_id(named[2] if named else text, "User")
    if uid:
        found = sf.find("User", fields, "Id", [uid])
        if found and named and not same_text(named[1], found[0]["Name"]):
            raise Problem("The name in new_owner isn't the name that goes with its user id. Replace the whole cell with one of them.")
    else:
        found = list(jobs.by_id(u for f in ("Name", "Email", "Username") for u in sf.find("User", fields, f, [text, typed])).values())
    active = [u for u in found if jobs.works(u)]
    if len(active) > 1:
        raise Problem(f"new_owner matches {len(active)} active people. Use an email or a user id.")
    if not active:
        raise Problem(f"new_owner is {jobs.why_not(found[0])}." if found else "new_owner matches nobody your Salesforce user can see.")
    stopped = jobs.frozen(sf, {active[0]["Id"]})
    if stopped:
        raise Problem(f"new_owner is {jobs.why_not({**active[0], 'Frozen': True})}.")
    # Chosen by hand, so show which person with this name it is.
    return {**active[0], "frozen_known": stopped is not None, "shown": active[0]["Name"] if named else f"{active[0]['Name']}, {active[0]['Email'] or active[0]['Username']}"}


class Move:
    """One approved row, checked against what Salesforce holds now."""

    def __init__(self, sf, row):
        self.id, self.kind = row["record_id"], salesforce.kind_of(row["record_id"])
        self.new = new_owner(sf, row["new_owner"])
        found = sf.find(self.kind, ["Name", "OwnerId"] + ["IsClosed"] * (self.kind == "Opportunity"), "Id", [self.id])
        if not found:
            raise Skip("It was deleted, or you can't see it.")
        self.row = found[0]
        self.done = self.row["OwnerId"] == self.new["Id"]
        if self.done:
            return
        if self.row["OwnerId"] != row["owner_id"]:
            raise Skip("Since the plan was made someone else owns it now. Run list again.")
        if self.row.get("IsClosed"):
            raise Skip("The deal was closed since the plan was made.")
        if not same_text(self.row["Name"], row["name"]):
            raise Skip("It has another name now than in the plan. Run list again.")
        old = sf.find("User", ["Name", "IsActive", "UserType"], "Id", [self.row["OwnerId"]])
        if not old:
            raise Skip("You can't see who owns it now, so there is no telling whether they left.")
        if not jobs.left(old[0]):
            raise Skip("The person it belongs to can log in again." if old[0]["UserType"] == "Standard" else
                       "It belongs to a system, partner or customer login now, not to a person who left.")
        self.old = old[0]

    def ids(self):
        """What a dry run has to have shown before this is written. A name in the plan can mean another person by then."""
        return [self.id, self.old["Id"], self.new["Id"]]

    def __str__(self):
        change = f"already with {self.new['shown']}" if self.done else f"{self.old['Name']} -> {self.new['shown']}"
        return clean(f"{self.row['Name']} ({self.id}): {change}")


def cmd_apply(args):
    sf = salesforce.connect()
    me = sf.whoami()
    approved = read_plan(args.plan, me["org"])
    if not approved:
        print("No rows are approved, so there is nothing to do.")
        return 0
    if args.write:
        shown = last_shown(args.plan, approved)
        if shown is None:
            raise Problem("No dry run has shown exactly these approved rows yet. Run apply without --write first and read it.")
        log = undo_record.UndoLog(args.undo_file or os.path.join(os.path.dirname(args.plan), "undo.jsonl"), me["org"])
        try:
            waiting, held = log.settle(sf)
            if waiting:
                print("Nothing was written.")
                return 1
            return write_rows(sf, log, me["user"], approved, shown, held) or int(log.damaged > 0)
        finally:
            log.close()
    code, moves = dry_run(sf, approved)
    files.save(f"{args.plan}.shown", json.dumps({"rows": fingerprint(approved), "moves": moves}) + "\n")
    return code


def fingerprint(approved):
    """The approved rows as the plan has them."""
    seen = sorted([r[c] for c in ("plan_id", "record_id", "owner_id", "new_owner")] for _, r in approved)
    return hashlib.sha256(json.dumps(seen).encode()).hexdigest()


def last_shown(plan, approved):
    """The moves a dry run of exactly these rows spelled out, or None if there was none."""
    try:
        with open(f"{plan}.shown", encoding="utf-8") as f:
            last = json.load(f)
        return last["moves"] if last["rows"] == fingerprint(approved) else None
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        return None


def place(line, row):
    """How a row is named when something is wrong with it: no names, because people paste these lines into tickets."""
    return f"Line {line}, {undo_record.named(row['record_id'])}"


def once(approved, row):
    """Refuse a record that is on two approved rows, because only one of them can be right."""
    twice = sum(r["record_id"] == row["record_id"] for _, r in approved)
    if twice > 1:
        raise Problem(f"This record is on {twice} approved rows. Keep the yes on one of them.")


def tally(count, kinds):
    """The first count always, and the others if there are any."""
    return ", ".join(f"{count[k]} {k}" for k in kinds if count[k] or k == kinds[0]) + "."


def dry_run(sf, approved):
    """Show what would happen. Returns the exit code and the moves that were shown."""
    count, old, moves, frozen_known = Counter(), Counter(), [], True
    for line, row in approved:
        try:
            once(approved, row)
            move = Move(sf, row)
            print(move)
            count["already done" if move.done else "would move"] += 1
            if not move.done:
                old[move.old["Name"]] += 1
                moves.append(move.ids())
                frozen_known = frozen_known and move.new["frozen_known"]
        except Skip as e:
            count["skipped"] += 1
            print(f"{place(line, row)}: SKIPPED. {e}")
        except Problem as e:
            if e.stop or e.unsure:
                raise
            count["not possible"] += 1
            print(f"{place(line, row)}: NOT POSSIBLE. {e}")
    print()
    for name, n in old.items():
        print(clean(f"Normally can't be undone, {report.count(n, 'record')}: {name}{report.OFF}"))
    if not frozen_known:
        print(report.FROZEN.replace("suggested", "new"))
    print(f"\nDry run. Nothing was written. {tally(count, ('would move', 'already done', 'skipped', 'not possible'))}")
    if count["would move"]:
        print("If that is right, run the same command again with --write.")
    return 1 if count["skipped"] or count["not possible"] else 0, moves


WATCHED = {"StageName": "stage", "Amount": "amount", "CloseDate": "close date"}
KINDS = ("moved", "found", "not checked", "unknown", "already done", "skipped", "not done")


class Before:
    """What should not change when a record gets a new owner."""

    def __init__(self, sf, kind, rid):
        self.sf, self.kind, self.id = sf, kind, rid
        self.fields = ["Name"] + ["IsClosed", *WATCHED] * (kind == "Opportunity")
        self.record, self.deals = self._look()

    def _look(self):
        deals = self.sf.find("Opportunity", ["OwnerId"], "AccountId", [self.id], also="IsClosed = false") if self.kind == "Account" else []
        rows = self.sf.find(self.kind, ["OwnerId", *self.fields], "Id", [self.id])  # last, so little time passes before the write
        return rows and rows[0], {d["Id"]: d["OwnerId"] for d in deals}

    def after(self):
        """The owner after the write, or None if the record can't be read, and what else changed."""
        now, deals = self._look()
        if not now:
            return None, []
        out = [f"its {name} changed" for f, name in WATCHED.items() if f in self.fields and now[f] != self.record[f]]
        moved = sum(d in deals and deals[d] != was for d, was in self.deals.items())
        return now["OwnerId"], out + ([f"{moved} of its open deals changed owner too"] if moved else [])


LOOK = "Automation in your org may have done this. Look at the record."


def send(sf, log, entry, record, owner, refused):
    """Change one owner. Returns whether that was only found by looking. `refused` is the state to record after a clear no."""
    try:
        sf.set_owner(salesforce.kind_of(record), record, owner)
        return False
    except Problem as e:
        if not e.unsure:
            log.write(entry, state=refused)
            raise
        try:
            if undo_record.owner_of(sf, record) == owner:
                return True
        except Problem:
            pass
        raise Unknown(f"{str(e).rstrip('.')}. The write may or may not have happened, and may still finish. "
                      f"{log.wait_until(entry)} and run the same command again. It looks before it writes. {log.keep()}") from None


def save_done(log, entry, **fields):
    try:
        log.write(entry, **fields)
    except Problem as e:
        raise Unknown(f"Salesforce made the change, but it isn't in the undo record. {e} Run the same command again once that is fixed. "
                      "It looks before it writes.") from None


def move_row(sf, log, move, **who):
    """Write one checked row and read it back. Returns what happened, as a kind to count and words to print."""
    before = Before(sf, move.kind, move.id)
    if not before.record or any(before.record[f] != was for f, was in move.row.items() if f in before.record and f != "attributes"):
        raise Skip("It changed while it was being checked. Run list again.")
    entry = log.start(record=move.id, old=move.old["Id"], new=move.new["Id"], **who)
    try:
        found = send(sf, log, entry, move.id, move.new["Id"], refused="not written")
    except Unknown as e:
        raise Unknown(f"{e} If the same row fails again, clear its yes, look at a new dry run and carry on with the others.") from None
    save_done(log, entry, state="done", **({"found": True} if found else {}))
    try:
        owner, wrong = before.after()
        if owner != move.new["Id"]:
            wrong = ["it has another owner than the one it was given" if owner else "it can't be read any more", *wrong]
        if not wrong and not found:
            log.write(entry, verified=True)
    except Problem as e:
        wrong = [str(e).rstrip(".")]
    if wrong:
        return "not checked", f"MOVED BUT NOT CHECKED: {'; '.join(wrong)}. {LOOK}"
    if found:
        return "found", ("Found with the new owner after Salesforce gave no clear answer. Someone may have done it by hand, so undo will leave "
                         "it to you.")
    return "moved", "Moved and checked."


def write_rows(sf, log, user, approved, shown, held):
    count = Counter()
    for i, (line, row) in enumerate(approved):
        stop = False
        try:
            once(approved, row)
            if row["record_id"] in held:
                raise Held("An earlier write to it was never settled, so it's left alone.")
            move = Move(sf, row)
            if move.done:
                kind, words = "already done", f"{move}."
            elif move.ids() not in shown:
                raise Problem("No dry run has shown this move. Run apply without --write, read it, and then write.")
            else:
                kind, words = move_row(sf, log, move, user=user, plan=row["plan_id"])
                words = f"{move}. {words}" if kind in ("moved", "found") else f"{place(line, row)}: {words}"
        except Skip as e:
            kind, words = "skipped", f"{place(line, row)}: SKIPPED. {e}"
        except Held as e:
            kind, words = "unknown", f"{place(line, row)}: UNKNOWN. {e}"
        except Unknown as e:
            kind, words, stop = "unknown", f"{place(line, row)}: UNKNOWN. {e}", True
        except Problem as e:
            kind, words, stop = "not done", f"{place(line, row)}: NOT DONE. {e}", e.stop
        count[kind] += 1
        print(words)
        if stop:
            left = len(approved) - i - 1
            print(f"Stopped here. {report.count(left, 'row')} {'was' if left == 1 else 'were'} not tried.")
            break
    print(f"\n{tally(count, KINDS)}")
    if count["moved"] or count["found"] or count["not checked"]:
        print("Contacts, leads and tasks stay with the person who left. left_behind.csv names them. Save a copy: once someone has no open deals "
              "and no accounts, the next list leaves them out.")
    if log.entries:
        print(f"Undo record: {log.path}")
    return 1 if set(count) - {"moved", "found", "already done"} else 0


# --- undo ----------------------------------------------------------------------------------------------------

STAYS = "It stays with its new owner. The old owner is still in the undo record, so you can try again."


def chosen(log, args):
    """The moves to undo, newest first: those of the last plan, or as asked."""
    moved = [(i, e) for i, e in reversed(log.entries.items()) if e["state"] in undo_record.MOVED]
    if args.only:
        ids = {rid: salesforce.full_id(rid, kind) if (kind := salesforce.kind_of(rid)) else None for rid in args.only}
        for rid, full in ids.items():
            if not any(e["record"] == full for e in log.entries.values()):
                raise Problem(f"{args.file} has no move of {rid}.")
        return [(i, e) for i, e in moved if e["record"] in ids.values()]
    if args.all or not log.entries:
        return moved
    plan = list(log.entries.values())[-1]["plan"]
    mine = [(i, e) for i, e in moved if e["plan"] == plan]
    if len(mine) < len(moved):
        print(f"{report.count(len(moved) - len(mine), 'move')} from earlier plans {'was' if len(moved) - len(mine) == 1 else 'were'} left out. "
              "Add --all for those too, or --only with record ids.\n")
    return mine


def cmd_undo(args):
    if not os.path.exists(args.file):
        raise Problem(f"There is no file {args.file}")
    sf = salesforce.connect()
    log = undo_record.UndoLog(args.file, sf.whoami()["org"])
    try:
        waiting, held = log.settle(sf)
        if waiting and args.write:
            print("Nothing was written.")
            return 1
        return undo_rows(sf, log, chosen(log, args), args) or int(waiting or bool(held) or log.damaged > 0)
    finally:
        log.close()


def undo_rows(sf, log, moves, args):
    if not moves:
        earlier = any(e["state"] in undo_record.MOVED for e in log.entries.values()) and not args.only
        print(f"Nothing left to undo{' from the last plan' if earlier else ''}.")
        return 0
    first = "undone" if args.write else "would go back"
    count, off, stop = Counter(), Counter(), False
    for eid, e in moves:
        try:
            kind, words = undo_one(sf, log, eid, e, args.write, off)
        except Unknown as p:
            kind, words, stop = "unknown", f"{undo_record.named(e['record'])}: UNKNOWN. {p}", True
        except Problem as p:
            kind, words, stop = "not undone", f"{undo_record.named(e['record'])}: NOT UNDONE. {p}", p.stop
        count[kind] += 1
        print(words)
        if stop:
            break
    print()
    for name, n in off.items():
        print(clean(f"Expect this to fail for {report.count(n, 'record')}: {name}{report.OFF}"))
    kinds = (first, "not checked", "already back", "left for you", "not undone", "unknown")
    print(tally(count, kinds) if args.write else f"\nDry run. Nothing was written. {tally(count, kinds)}")
    if count["would go back"]:
        print("If that is right, run the same command again with --write.")
    return 1 if set(count) - {first, "already back"} else 0


def undo_one(sf, log, eid, e, write, off):
    """Give one record back. Returns what happened, as a kind to count and words to print."""
    kind, place = salesforce.kind_of(e["record"]), undo_record.named(e["record"])
    people = jobs.by_id(sf.find("User", ["Name", "IsActive"], "Id", [e["old"], e["new"]]))
    before = Before(sf, kind, e["record"])  # last, so little time passes before the write
    row = before.record
    if not row:
        raise Problem(undo_record.HIDDEN + " Run undo again as someone who can see it.")
    if row["OwnerId"] == e["old"]:
        if write:
            log.write(eid, state="undone")
        return "already back", f"{place}: already back with the old owner."
    if e.get("found"):
        return "left for you", (f"{place}: LEFT FOR YOU. Salesforce never confirmed that this tool moved it, so someone may have done it by hand. "
                                "Look at the record.")
    if row["OwnerId"] != e["new"]:
        raise Problem("Someone gave it another owner since, so it's left alone.")
    if row.get("IsClosed"):
        raise Problem("The deal was closed since, so it's left alone.")
    name = {k: people[e[k]]["Name"] if e[k] in people else "someone you can't see" for k in ("old", "new")}
    words = clean(f"{row['Name']} ({e['record']}): {name['new']} -> {name['old']}")
    if not write:
        if e["old"] in people and not people[e["old"]]["IsActive"]:
            off[name["old"]] += 1
        return "would go back", words
    log.write(eid, state="undoing")
    try:
        send(sf, log, eid, e["record"], e["old"], refused="kept")
    except Unknown:
        raise
    except Problem as p:
        raise Problem(f"{p} {STAYS}", stop=p.stop) from None
    try:
        owner, changed = before.after()
    except Problem:
        owner, changed = None, []
    if not owner:
        raise Unknown(f"Salesforce took the change, but the record can't be read again to check it. Run the same command again. {log.keep()}")
    if owner != e["old"]:
        log.write(eid, state="kept")
        raise Problem("Salesforce took the change, but the record doesn't show the old owner. Look at the record.")
    save_done(log, eid, state="undone")
    if changed:
        return "not checked", f"{place}: UNDONE BUT NOT CHECKED: {'; '.join(changed)}. {LOOK}"
    return "undone", f"{words}. Undone and checked."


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
    c.add_argument("--write", action="store_true", help="change the owners in Salesforce")
    c.add_argument("--undo-file", metavar="FILE", help="where to keep the undo record (default: undo.jsonl next to the plan)")
    c.set_defaults(run=cmd_apply)
    c = sub.add_parser("undo", help="show what giving records back would change. With --write, try it. Salesforce normally refuses")
    c.add_argument("file", metavar="UNDO.jsonl")
    c.add_argument("--write", action="store_true", help="change the owners back in Salesforce")
    c.add_argument("--all", action="store_true", help="also undo the moves of earlier plans")
    c.add_argument("--only", nargs="+", metavar="ID", help="only these deals and accounts, from any plan")
    c.set_defaults(run=cmd_undo)
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.run(args)
    except Problem as e:
        print(e, file=sys.stderr)
    except KeyboardInterrupt:
        print("Stopped. Run the same command again to pick up where it left off.", file=sys.stderr)
        return 130
    except OSError as e:
        print(clean(f"Couldn't use {e.filename}: {e.strerror}" if e.filename else f"Couldn't read or save a file: {e}"), file=sys.stderr)
    return 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")  # a name this terminal can't show must not stop a run halfway
    sys.exit(main())
