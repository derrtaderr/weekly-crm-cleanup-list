"""What changed since the last run. The last run is kept in a small file on this machine."""
import json
import os
from dataclasses import dataclass, field

import files

TOOL = "weekly-crm-cleanup-list"


@dataclass
class Change:
    """This run next to the last one. Items are known by a key: the job, then the record's id."""
    first: bool
    names: dict  # key to record name, for everything open now
    since: dict = field(default_factory=dict)  # key to the date it was first seen, for what was open last time too
    fixed: list = field(default_factory=list)

    def status(self, key):
        if self.first:
            return ""
        return f"still open since {self.since[key]}" if key in self.since else "new"


def problems(crm):
    """Everything open now, by key."""
    found = {f"owner:{h.row['Id']}": h.row for h in crm.handovers()}
    found.update({f"stale:{s.row['Id']}": s.row for s in crm.stale()})
    found.update({f"twin:{t.row['Id']}": t.row for t in crm.twins()})
    return {key: row["Name"] for key, row in found.items()}


def load(path, org, today):
    """The items of the last run, or None if there was none."""
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)["items"]


def save(path, org, today, change):
    items = {key: {"name": name, "since": change.since.get(key, str(today))} for key, name in change.names.items()}
    files.save(path, json.dumps({"tool": TOOL, "org": org, "date": str(today), "items": items}, indent=1))


def compare(crm, last):
    change = Change(first=last is None, names=problems(crm))
    for key, item in (last or {}).items():
        if key in change.names:
            change.since[key] = item["since"]
    return change
