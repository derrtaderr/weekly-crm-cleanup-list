"""What is wrong in the CRM: records of people who left, stale deals, likely duplicate accounts. Reads only."""
from dataclasses import dataclass

DEAL = ["Name", "AccountId", "OwnerId", "StageName", "Amount", "CloseDate", "LastActivityDate", "CreatedDate"]
ACCOUNT = ["Name", "Website", "ParentId", "OwnerId", "LastActivityDate", "CreatedDate"]
USER = ["Name", "IsActive", "UserType", "ManagerId"]


@dataclass
class Handover:
    """A record that needs a new owner, because the person it belongs to left."""
    kind: str  # Opportunity or Account
    row: dict
    person: dict
    new: dict  # the suggested owner, or None
    why: str


def by_id(rows):
    return {r["Id"]: r for r in rows}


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
        for kind, rows in (("Opportunity", self.deals), ("Account", self.accounts)):
            for r in rows.values():
                person = self.users.get(r["OwnerId"])
                if left(person):
                    found.append(Handover(kind, r, person, *self._suggest_for_deal(r, person)))
        return sorted(found, key=lambda h: (by_name(h.person), h.kind == "Account", by_name(h.row)))

    def _suggest_for_deal(self, deal, person):
        account = self.accounts.get(deal.get("AccountId"))
        owner = account and self.users.get(account["OwnerId"])
        if works(owner):
            return owner, "Owns the account."
        boss, why = self._manager(person)
        return boss, why or "No active account owner and no active manager. A person has to choose."

    def _manager(self, person):
        """The first active person above someone, and how to say it."""
        seen, boss = {person["Id"]}, self.users.get(person["ManagerId"])
        while boss and boss["Id"] not in seen and not works(boss):
            seen.add(boss["Id"])
            boss = self.users.get(boss["ManagerId"])
        if not works(boss):
            return None, None
        return boss, f"{'Manager of' if boss['Id'] == person['ManagerId'] else 'Nearest active manager above'} {person['Name']}."
