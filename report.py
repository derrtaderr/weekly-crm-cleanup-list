"""The files a person reads: the owner plan to approve, the list itself, and what stays behind."""

PLAN = ["approve", "status", "type", "name", "account", "close_date", "current_owner", "new_owner", "why", "note", "undo", "record_id", "owner_id",
        "org_id", "plan_id"]
KIND = {"Opportunity": "deal", "Account": "account"}


def person(user):
    """A user as a cell a person can read and apply can look up."""
    return f"{user['Name']} ({user['Id']})" if user else ""


def no_undo(name):
    return f"Normally can't be undone. {name}'s login is off, and Salesforce refuses to give a record back to a login that is off."


def plan_rows(crm, org, plan_id):
    """One row for each record that needs a new owner."""
    late = {s.row["Id"]: s.days for s in crm.stale()}
    for h in crm.handovers():
        r, days = h.row, late.get(h.row["Id"])
        account = crm.accounts.get(r.get("AccountId")) or {}
        cells = {"type": KIND[h.kind], "name": r["Name"], "account": account.get("Name"), "close_date": r.get("CloseDate"),
                 "current_owner": h.person["Name"], "new_owner": person(h.new), "why": h.why, "undo": no_undo(h.person["Name"]),
                 "note": f"Also {count(days, 'day')} past its close date." if days else "", "record_id": r["Id"], "owner_id": h.person["Id"],
                 "org_id": org, "plan_id": plan_id}
        yield [cells.get(c) for c in PLAN]


def count(n, thing):
    return f"{n:,} {thing}{'' if n == 1 else 's'}"
