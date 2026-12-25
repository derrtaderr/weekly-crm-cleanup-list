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


def by_id(rows):
    return {r["Id"]: r for r in rows}


def by_name(row):
    return (row["Name"] or "").casefold(), row["Id"]


def left(user):
    """Whether this is a person whose login is off. System, partner and customer logins aren't people who left."""
    return bool(user) and not user["IsActive"] and user["UserType"] == "Standard"


class Crm:
    """Every open deal and every account, and the people who own them."""

    def __init__(self, sf, today):
        self.sf, self.today = sf, today
        self.deals = by_id(sf.query(f"SELECT Id, {', '.join(DEAL)} FROM Opportunity WHERE IsClosed = false"))
        self.accounts = by_id(sf.query(f"SELECT Id, {', '.join(ACCOUNT)} FROM Account"))
        owners = {r["OwnerId"] for rows in (self.deals, self.accounts) for r in rows.values()} - {None}
        self.users = by_id(sf.find("User", USER, "Id", owners))

    def handovers(self):
        found = [Handover(kind, r, self.users[r["OwnerId"]]) for kind, rows in (("Opportunity", self.deals), ("Account", self.accounts))
                 for r in rows.values() if left(self.users.get(r["OwnerId"]))]
        return sorted(found, key=lambda h: (by_name(h.person), h.kind == "Account", by_name(h.row)))
