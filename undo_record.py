"""The undo record: one JSON line before each write and more after it, each forced to disk. Ids only, no names.

Started as a copy of the undo record in fix_deals.py, github.com/derrtaderr/funnel-leak-report.

Lines with the same id describe the same write, and later ones add to earlier ones. The states:

    writing      the write was about to be sent
    not written  Salesforce refused it, or it was looked for later and wasn't there
    done         the record has the new owner. `found` means that was only seen by looking
"""
import contextlib
import datetime as dt
import json
import os
import uuid
from collections import Counter

import files
import jobs
from salesforce import kind_of

WAIT = 600  # seconds a write with no clear answer may still take. Salesforce ends any transaction by 10 minutes.
HIDDEN = "It was deleted, or you can't see it, so there is no telling."


class UndoLog:
    def __init__(self, path, org):
        self.path, self.org, self.entries = path, org, {}
        new = not os.path.exists(path)
        self.f = os.fdopen(os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600), "a+", encoding="utf-8")
        self.f.seek(0)
        for line in self.f:
            e = json.loads(line)
            self.entries.setdefault(e["id"], {}).update(e)
        if new:
            sync_folder(path)

    def write(self, eid, **fields):
        fields = {"id": eid, **fields, "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
        try:
            self.f.write(json.dumps(fields) + "\n")
            self.f.flush()
            os.fsync(self.f.fileno())
        except OSError as e:
            raise files.not_saved(self.path, e) from None
        self.entries.setdefault(eid, {}).update(fields)

    def start(self, **fields):
        eid = uuid.uuid4().hex
        self.write(eid, state="writing", org=self.org, **fields)
        return eid

    def settle(self, sf, user):
        """Finish the records an earlier run left open, by looking at what Salesforce has now.

        Returns how many are still unknown. Each of those is printed with what to do about it.
        """
        open_ones = [i for i, e in self.entries.items() if e["state"] == "writing"]
        count = Counter()
        for eid in open_ones:
            e, now, why = self.entries[eid], None, None
            over = dt.datetime.fromisoformat(e["at"]) + dt.timedelta(seconds=WAIT)
            if e["user"] != user:
                why = "An unfinished run by another Salesforce user left this. Run it again as that user."
            else:
                now = owner_of(sf, e["record"])
                if now != e["new"] and dt.datetime.now(dt.timezone.utc) < over:
                    why = ("An earlier run got no clear answer, and the write may still finish. "
                           f"Wait until {over.astimezone():%H:%M} and run this again. {self.keep()}")
                elif not now:
                    why = f"An earlier run got no clear answer. {HIDDEN} Run it again as a user who can see it."
            if why:
                count["unknown"] += 1
                print(f"UNKNOWN: {named(e['record'])}. {why}")
            elif now == e["new"]:
                count["found"] += 1
                self.write(eid, state="done", found=True)
            else:
                count["not written"] += 1
                self.write(eid, state="not written")
        if open_ones:
            print(f"An earlier run left {len(open_ones)} unfinished: {count['found']} found in Salesforce, "
                  f"{count['not written']} not written, {count['unknown']} unknown.")
        return count["unknown"]

    def keep(self):
        """What to say while a write is unknown. Another undo record knows nothing of it, so it would not wait."""
        return f"Keep using this undo record until it's settled: --undo-file \"{os.path.abspath(self.path)}\""

    def close(self):
        with contextlib.suppress(OSError):  # each line was already saved, or its failure was already said
            self.f.close()


def owner_of(sf, record):
    """Who owns a record now, or None if this user can't read it."""
    rows = sf.find(kind_of(record), ["OwnerId"], "Id", [record])
    return rows[0]["OwnerId"] if rows else None


def named(record):
    return f"{jobs.KIND[kind_of(record)]} {record}"


def sync_folder(path):
    """Make a new file's name survive a power cut, where the system allows it."""
    if os.name == "posix":
        folder = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
