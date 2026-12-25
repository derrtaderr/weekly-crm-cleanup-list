"""What is wrong in the CRM: records of people who left, stale deals, likely duplicate accounts. Reads only."""
import datetime as dt
from dataclasses import dataclass

DEAL = ["Name", "AccountId", "OwnerId", "StageName", "Amount", "CloseDate", "LastActivityDate", "CreatedDate"]
ACCOUNT = ["Name", "Website", "ParentId", "OwnerId", "LastActivityDate", "CreatedDate"]
RECENT = 30  # days
USER = ["Name", "IsActive", "UserType", "ManagerId"]


@dataclass
class Handover:
    """A record that needs a new owner, because the person it belongs to left."""
    kind: str  # Opportunity or Account
    row: dict
    person: dict
    new: dict  # the suggested owner, or None
    why: str


@dataclass
class Stale:
    """An open deal whose close date has passed."""
    row: dict
    rep: dict  # None if you can't see who owns it
    days: int  # since the close date
    question: str
    owner_left: bool  # shown with the person who left, not with the reps


def by_id(rows):
    return {r["Id"]: r for r in rows}


def day(text):
    """The date at the start of a Salesforce date or time."""
    return dt.date.fromisoformat(text[:10])


def by_name(row):
    return (row["Name"] or "").casefold(), row["Id"]


def left(user):
    """Whether this is a person whose login is off. System, partner and customer logins aren't people who left."""
    return bool(user) and not user["IsActive"] and user["UserType"] == "Standard"


def works(user):
    """Whether this is a person who can be given a record. Salesforce itself would accept a system user."""
    return bool(user) and user["IsActive"] and user["UserType"] == "Standard"


class Crm:
    """Every open deal and every account, and the people who own them."""

    def __init__(self, sf, today):
        self.sf, self.today = sf, today
        self.deals = by_id(sf.query(f"SELECT Id, {', '.join(DEAL)} FROM Opportunity WHERE IsClosed = false"))
        self.accounts = by_id(sf.query(f"SELECT Id, {', '.join(ACCOUNT)} FROM Account"))
        owners = {r["OwnerId"] for rows in (self.deals, self.accounts) for r in rows.values()} - {None}
        self.users = self._people(owners)
        self.deals_at = {}
        for d in self.deals.values():
            self.deals_at.setdefault(d["AccountId"], []).append(d)

    def _people(self, ids):
        """These users, and the managers above everyone who can't be given a record."""
        users, asked = {}, set()
        while ids:
            asked |= ids
            found = by_id(self.sf.find("User", USER, "Id", ids))
            users.update(found)
            ids = {u["ManagerId"] for u in found.values() if not works(u)} - {None} - asked
        return users

    def handovers(self):
        found = []
        for kind, rows, suggest in (("Opportunity", self.deals, self._suggest_for_deal), ("Account", self.accounts, self._suggest_for_account)):
            for r in rows.values():
                person = self.users.get(r["OwnerId"])
                if left(person):
                    found.append(Handover(kind, r, person, *suggest(r, person)))
        return sorted(found, key=lambda h: (by_name(h.person), h.kind == "Account", by_name(h.row)))

    def _suggest_for_deal(self, deal, person):
        account = self.accounts.get(deal.get("AccountId"))
        owner = account and self.users.get(account["OwnerId"])
        if works(owner):
            return owner, "Owns the account."
        boss, why = self._manager(person)
        return boss, why or "No active account owner and no active manager. A person has to choose."

    def _suggest_for_account(self, account, person):
        owners = by_id(self.users[d["OwnerId"]] for d in self.deals_at.get(account["Id"], ())
                       if works(self.users.get(d["OwnerId"])))
        if len(owners) == 1:
            return *owners.values(), "The only active person with open deals there."
        boss, why = self._manager(person)
        if len(owners) > 1:
            split = f"Its open deals belong to {len(owners)} active people"
            return boss, f"{split}, so this is the {why[0].lower()}{why[1:]}" if boss else (
                f"{split} and there is no active manager. A person has to choose.")
        return boss, why or "Nobody active with open deals there and no active manager. A person has to choose."

    def _manager(self, person):
        """The first active person above someone, and how to say it."""
        seen, boss = {person["Id"]}, self.users.get(person["ManagerId"])
        while boss and boss["Id"] not in seen and not works(boss):
            seen.add(boss["Id"])
            boss = self.users.get(boss["ManagerId"])
        if not works(boss):
            return None, None
        return boss, f"{'Manager of' if boss['Id'] == person['ManagerId'] else 'Nearest active manager above'} {person['Name']}."

    def left_behind(self, handovers):
        """The contacts, unconverted leads and open tasks still with the people who left, as (kind, row) by person."""
        out = {h.person["Id"]: [] for h in handovers}
        for what, kind, name, also in (("contact", "Contact", "Name", None), ("lead", "Lead", "Name", "IsConverted = false"),
                                       ("task", "Task", "Subject", "IsClosed = false")):
            rows = [{"Id": r["Id"], "Name": r[name], "OwnerId": r["OwnerId"]} for r in self.sf.find(kind, [name, "OwnerId"], "OwnerId", out, also)]
            for r in sorted(rows, key=by_name):
                out[r["OwnerId"]].append((what, r))
        return out

    def stale(self):
        """Every open deal past its close date, by rep, oldest first."""
        found = []
        for d in self.deals.values():
            days = (self.today - day(d["CloseDate"])).days if d["CloseDate"] else 0
            if days > 0:
                rep = self.users.get(d["OwnerId"])
                found.append(Stale(d, rep, days, self._question(d["LastActivityDate"]), left(rep)))
        return sorted(found, key=lambda s: (by_name(s.rep or {"Name": "", "Id": ""}), -s.days, by_name(s.row)))

    def _question(self, last):
        if not last:
            return "No activity was ever logged. Is this still alive?"
        if (self.today - day(last)).days > RECENT:
            return f"No activity in {RECENT} days. Is this still alive?"
        return "What is the new close date?"
