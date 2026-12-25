"""The undo record: one JSON line before each write and more after it, each forced to disk. Ids only, no names.

Started as a copy of the undo record in fix_deals.py, github.com/derrtaderr/funnel-leak-report.

Lines with the same id describe the same write, and later ones add to earlier ones. The states:

    writing      the write was about to be sent
    not written  Salesforce refused it, or it was looked for later and wasn't there
    done         the record has the new owner. `found` means that was only seen by looking
    undoing      giving it back was about to be sent
    kept         giving it back didn't work, so the record still has the new owner
    undone       the record has its old owner again
"""
import contextlib
import datetime as dt
import json
import os
import uuid
from collections import Counter

import files
import jobs
from salesforce import Problem, full_id, kind_of

try:
    import fcntl  # keeps two runs from writing at once
except ImportError:  # Windows
    fcntl = None

WAIT = 600  # seconds a write with no clear answer may still take. Salesforce ends any transaction by 10 minutes.
STATES = ("writing", "not written", "done", "undoing", "kept", "undone")
MOVED = ("done", "kept")  # the record has the owner this tool gave it
HIDDEN = "It was deleted, or you can't see it, so there is no telling."


class UndoLog:
    def __init__(self, path, org):
        self.path, self.org, self.entries, self.damaged = path, org, {}, 0
        new = not os.path.exists(path)
        self.f = os.fdopen(os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600), "a+", encoding="utf-8", errors="replace")
        try:
            self._lock()
            self._read()
            if new:
                sync_folder(path)
        except BaseException:
            self.close()
            raise

    def _lock(self):
        if fcntl:
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Problem(f"Another run is already using {self.path}. Wait for it to finish.") from None

    def _read(self):
        self.f.seek(0)
        line, cut, junk = "\n", [], 0
        for line in self.f:
            text = line.strip("\ufeff\r\n")  # a text editor may have added these
            try:
                e = json.loads(text)
                self.entries.setdefault(e["id"], {}).update(e)
            except (ValueError, KeyError, TypeError):
                start = '{"id": "'
                if text.startswith(start) or text and start.startswith(text):
                    cut.append(text[len(start):].split('"')[0])
                else:
                    junk += bool(text)
        if junk and not self.entries:
            raise Problem(f"{self.path} isn't an undo record made by this tool.")
        if not line.endswith("\n"):
            self.f.write("\n")
        if any(e.get("org", self.org) != self.org for e in self.entries.values()):
            raise Problem(f"{self.path} belongs to another Salesforce org. Use --undo-file with a new name.")
        # A crash can cut a line short. If the write it belongs to is still known, the rest is worked out by looking.
        lost = {c for c in cut if not c or not any(str(i).startswith(c) for i in self.entries)}
        bad = [i for i, e in self.entries.items() if not sound(e)]
        for i in bad:
            del self.entries[i]
        self.damaged = junk + len(lost) + len(bad)
        if self.damaged:
            print(f"{self.damaged} {'record' if self.damaged == 1 else 'records'} in {self.path} can't be read, so a write may be missing from it. "
                  "Check the records you approved by hand.")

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

    def settle(self, sf):
        """Finish the records an earlier run left open, by looking at what Salesforce has now.

        Returns whether a write may still be on its way, which holds up everything, and the records that can't be
        settled, which hold up only themselves. Each of those is printed with what to do about it.
        """
        open_ones = [i for i, e in self.entries.items() if e["state"] in ("writing", "undoing")]
        count, waiting, held = Counter(), False, set()
        for eid in open_ones:
            e, why = self.entries[eid], None
            undoing = e["state"] == "undoing"
            wanted = e["old"] if undoing else e["new"]
            over = self.free_at(eid)
            now = owner_of(sf, e["record"])
            if now == wanted:
                count["found"] += 1
                self.write(eid, **({"state": "undone"} if undoing else {"state": "done", "found": True}))
            elif dt.datetime.now(dt.timezone.utc) < over:
                waiting = True
                why = (f"and the write may still finish. {self.wait_until(eid)} and run this again. {self.keep()}")
            elif now:
                count["not written"] += 1
                self.write(eid, state="kept" if undoing else "not written")
            else:
                held.add(e["record"])
                why = ("and you can't see the record, or it was deleted for good. Only this record is held up. Run this as a user who can see it. "
                       "If it was deleted for good, there is nothing left to do.")
            if why:
                count["unknown"] += 1
                print(f"UNKNOWN: {named(e['record'])}. An earlier run got no clear answer, {why}")
        if open_ones:
            print(f"An earlier run left {len(open_ones)} unfinished: {count['found']} found in Salesforce, "
                  f"{count['not written']} not written, {count['unknown']} unknown.")
        return waiting, held

    def free_at(self, eid):
        """When a write with no clear answer can't land any more, in local time."""
        return dt.datetime.fromisoformat(self.entries[eid]["at"]).astimezone() + dt.timedelta(seconds=WAIT)

    def wait_until(self, eid):
        """That moment in words, rounded up to a full minute so that running again then really works."""
        return f"Wait until {self.free_at(eid) + dt.timedelta(seconds=59):%H:%M}"

    def keep(self):
        """What to say while a write is unknown. Another undo record knows nothing of it, so it would not wait."""
        return f"Keep using this undo record until it's settled: --undo-file \"{os.path.abspath(self.path)}\""

    def close(self):
        with contextlib.suppress(OSError):  # each line was already saved, or its failure was already said
            self.f.close()


def sound(e):
    """Whether everything the tool needs from an undo record is there and makes sense."""
    try:
        return (e["state"] in STATES and kind_of(e["record"]) in jobs.KIND and bool(e["plan"])
                and all(full_id(e[k], kind) for k, kind in (("org", "Organization"), ("user", "User"), ("old", "User"), ("new", "User")))
                and dt.datetime.fromisoformat(e["at"]).tzinfo is not None)
    except (KeyError, TypeError, ValueError):
        return False


def owner_of(sf, record):
    """Who owns a record now, or owned it when it was deleted or merged away. None if this user can't read it."""
    kind = kind_of(record)
    rows = sf.find(kind, ["OwnerId"], "Id", [record]) or sf.find(kind, ["OwnerId"], "Id", [record], also="IsDeleted = true", deleted=True)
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
