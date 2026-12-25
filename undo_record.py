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

import files


class UndoLog:
    def __init__(self, path, org):
        self.path, self.org, self.entries = path, org, {}
        new = not os.path.exists(path)
        self.f = os.fdopen(os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600), "a+", encoding="utf-8")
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

    def close(self):
        with contextlib.suppress(OSError):  # each line was already saved, or its failure was already said
            self.f.close()


def sync_folder(path):
    """Make a new file's name survive a power cut, where the system allows it."""
    if os.name == "posix":
        folder = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
