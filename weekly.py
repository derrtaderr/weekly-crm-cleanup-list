"""What changed since the last run. The last run is kept in a small file on this machine."""
import json
import os
from dataclasses import dataclass, field

import files
import jobs
from jobs import by_id, day
from salesforce import Problem, kind_of

TOOL = "weekly-crm-cleanup-list"
UNSEEN = "deleted for good, or you can't see it or its owner"

KEEP = 30  # days to remember an item nobody can see any more


@dataclass
class Fixed:
    key: str
    name: str
    why: str


@dataclass
class Unsure:
    """No longer on the list, but nobody saw it fixed."""
    key: str
    name: str
    why: str
    item: dict


@dataclass
class Change:
    """This run next to the last one. Items are known by a key: the job, then the record's id."""
    last: str  # the date of the last run, or None on the first one
    items: dict  # everything open now, by key
    since: dict = field(default_factory=dict)  # key to the date it was first seen, for what was open last time too
    fixed: list = field(default_factory=list)
    unsure: list = field(default_factory=list)
    dropped: list = field(default_factory=list)  # unsure for too long, so this run is the last to name them
    owners: list = field(default_factory=list)  # the people who own a record now that counts as fixed because of them

    @property
    def names(self):
        return {key: item["name"] for key, item in self.items.items()}

    def status(self, key):
        if not self.last:
            return ""
        return f"still open since {self.since[key]}" if key in self.since else "new"


def problems(crm):
    """Everything open now, by key: its name, and for a duplicate the account it looks like."""
    found = {f"owner:{h.row['Id']}": {"name": h.row["Name"]} for h in crm.handovers()}
    found.update({f"stale:{s.row['Id']}": {"name": s.row["Name"]} for s in crm.stale()})
    found.update({f"twin:{t.row['Id']}": {"name": t.row["Name"], "other": t.other["Id"]} for t in crm.twins()})
    return found


def load(path, org, today):
    """The last run, or None if there was none."""
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if data["tool"] != TOOL:
            raise ValueError
        for key, item in data["items"].items():
            job, rid = key.split(":")
            day(item["since"]), day(item["seen"]), item["name"]
            if job not in ("owner", "stale", "twin") or not kind_of(rid) or job == "twin" and not kind_of(item["other"]):
                raise ValueError
        theirs, date, items, wrote = data["org"], day(data["date"]), data["items"], dict(data.get("wrote", {}))
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Problem(f"{path} is damaged or isn't a last run made by this tool. Move it away to start over.") from None
    if theirs != org:
        raise Problem(f"{path} is from another Salesforce org. Use another folder for this one.")
    if date > today:
        raise Problem(f"The last run was on {date}, which is after {today}. Check the date, or use another folder.")
    return {"date": str(date), "items": items, "wrote": wrote}


def save(path, org, today, change, wrote=None):
    """Keep this run. `wrote` is a digest of each CSV file, to see next time whether a person changed it."""
    items = {key: {**item, "since": change.since.get(key, str(today)), "seen": str(today)} for key, item in change.items.items()}
    items.update({u.key: u.item for u in change.unsure})
    files.save(path, json.dumps({"tool": TOOL, "org": org, "date": str(today), "items": items, "wrote": wrote or {}}, indent=1))


def compare(crm, last):
    change = Change(last=last and last["date"], items=problems(crm))
    gone = {}
    for key, item in (last["items"] if last else {}).items():
        if key in change.items:
            change.since[key] = item["since"]
        else:
            gone[key] = item
    look = Look(crm, gone)
    for key, item in gone.items():
        fixed, why = look.at(key, item)
        if fixed:
            change.fixed.append(Fixed(key, item["name"], why))
        else:
            late = (crm.today - day(item["seen"])).days > KEEP
            (change.dropped if late else change.unsure).append(Unsure(key, item["name"], why, item))
    change.owners = look.owners
    return change


class Look:
    """What became of items that are no longer on the list."""

    def __init__(self, crm, gone):
        self.crm, self.owners = crm, []
        ids = {key.split(":")[1] for key in gone} | {item["other"] for item in gone.values() if "other" in item}
        deals, accounts = ({i for i in ids if kind_of(i) == kind} for kind in ("Opportunity", "Account"))
        self.closed = by_id(crm.sf.find("Opportunity", ["IsWon"], "Id", deals - set(crm.deals), also="IsClosed = true"))
        self.deleted = {r["Id"] for kind, missing in (("Opportunity", deals - set(crm.deals) - set(self.closed)), ("Account", accounts - set(crm.accounts)))
                        for r in crm.sf.find(kind, ["Name"], "Id", missing, also="IsDeleted = true", deleted=True)}

    def at(self, key, item):
        """Whether an item was seen to be fixed, and what became of it."""
        job, rid = key.split(":")
        if job == "twin":
            return self._twin(rid, item["other"])
        if rid in self.closed:
            return True, f"closed as {'won' if self.closed[rid]['IsWon'] else 'lost'}"
        if rid in self.deleted:
            return True, "deleted"
        row = self.crm.deals.get(rid) or self.crm.accounts.get(rid)
        if row and job == "stale":
            return True, f"close date is now {row['CloseDate']}"
        owner = row and self.crm.users.get(row["OwnerId"])
        if not owner:
            return False, UNSEEN
        why_not = jobs.why_not(owner)
        if why_not:
            return False, f"now with {owner['Name']}, {why_not}"
        self.owners.append(owner)
        return True, f"now with {owner['Name']}" + (". Couldn't check whether that login is frozen" if owner["unsure"] else "")

    def _twin(self, *pair):
        if self.deleted & set(pair):
            return True, "one of the two was merged or deleted"
        a, b = map(self.crm.accounts.get, pair)
        if not (a and b):
            return False, UNSEEN
        return True, "now linked as parent and child" if self.crm.linked(a, b) else "no longer looks like the same company"
