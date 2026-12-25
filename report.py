"""The files a person reads: the owner plan to approve, the list itself, and what stays behind."""
import re
from itertools import groupby

from jobs import day
from salesforce import clean

PLAN = ["approve", "status", "type", "name", "account", "close_date", "current_owner", "new_owner", "why", "note", "undo", "record_id", "owner_id",
        "org_id", "plan_id"]
KIND = {"Opportunity": "deal", "Account": "account"}
OFF = "'s login is off, and Salesforce refuses to give a record back to a login that is off."


def person(user):
    """A user as a cell a person can read and apply can look up."""
    return f"{user['Name']} ({user['Id']})" if user else ""


def plan_rows(crm, org, plan_id):
    """One row for each record that needs a new owner."""
    late = {s.row["Id"]: s.days for s in crm.stale()}
    for h in crm.handovers():
        r, days = h.row, late.get(h.row["Id"])
        account = crm.accounts.get(r.get("AccountId")) or {}
        cells = {"type": KIND[h.kind], "name": r["Name"], "account": account.get("Name"), "close_date": r.get("CloseDate"),
                 "current_owner": h.person["Name"], "new_owner": person(h.new), "why": h.why, "undo": f"Normally can't be undone. {h.person['Name']}{OFF}",
                 "note": f"Also {count(days, 'day')} past its close date." if days else "", "record_id": r["Id"], "owner_id": h.person["Id"],
                 "org_id": org, "plan_id": plan_id}
        yield [cells.get(c) for c in PLAN]


def count(n, thing):
    return f"{n:,} {thing}{'' if n == 1 else 's'}"


def md(text):
    """CRM text on one line, as plain words: no links, pictures, HTML or bold."""
    return re.sub(r"([\\`*\[\]<>])", r"\\\1", clean(text))


def ref(row):
    return f"**{md(row['Name'])}** ({row['Id']})"


def markdown(crm, org_name):
    """The list itself."""
    out = [f"# CRM cleanup list, {crm.today}", f"For {md(org_name)}."]
    out += ["## 1. People who left", *people(crm)] + ["## 2. Stale deals", *stale_deals(crm)] + ["## 3. Duplicate accounts", *duplicates(crm)]
    hidden = len(crm.hidden_owner())
    if hidden:
        out += ["## Owners you can't see", f"{count(hidden, 'record')} {'has' if hidden == 1 else 'have'} an owner your Salesforce user can't see. "
                f"If that person left, {'it is' if hidden == 1 else 'they are'}n't on this list."]
    return "\n\n".join(out) + "\n"


def people(crm):
    handovers = crm.handovers()
    stays, late = crm.left_behind(handovers), {s.row["Id"]: s.days for s in crm.stale()}
    for _, records in groupby(handovers, key=lambda h: h.person["Id"]):
        records = list(records)
        who = records[0].person
        yield f"### {md(who['Name'])}"
        yield "\n".join(handover(h, late.get(h.row["Id"])) for h in records)
        yield f"Moving these normally can't be undone. {md(who['Name'])}{OFF}"
        yield behind(who, stays[who["Id"]])
    if not handovers:
        yield "Nothing here."


def handover(h, days):
    closes = f", closes {h.row['CloseDate']}" if h.kind == "Opportunity" else ""
    new = md(h.new["Name"]) if h.new else "you choose"
    late = f" Also {count(days, 'day')} past its close date." if days else ""
    return f"- {KIND[h.kind].capitalize()} {ref(h.row)}{closes}. New owner: **{new}**. {md(h.why)}{late}"


def behind(who, rows):
    """What is still with someone who left, with the first few names."""
    parts = []
    for what, thing in (("contact", "contact"), ("lead", "lead"), ("task", "open task")):
        names = [md(r["Name"]) or "no name" for kind, r in rows if kind == what]
        if names:
            more = [f"and {len(names) - 5:,} more"] if len(names) > 5 else []
            parts.append(f"{count(len(names), thing)} ({', '.join(names[:5] + more)})")
    if not parts:
        return f"Nothing else is still with {md(who['Name'])}."
    return f"Stays with {md(who['Name'])}, because this tool doesn't move it: {', '.join(parts)}."


def stale_deals(crm):
    deals = [s for s in crm.stale() if not s.owner_left]
    for _, theirs in groupby(deals, key=lambda s: s.rep and s.rep["Id"]):
        theirs = list(theirs)
        rep = theirs[0].rep
        yield "### " + (md(rep["Name"]) + ("" if rep["IsActive"] else " (login is off)") if rep else "Someone you can't see")
        yield "\n".join(f"- {ref(s.row)}, {count(s.days, 'day')} past its close date ({s.row['CloseDate']}). {s.question}" for s in theirs)
    if not deals:
        yield "Nothing here."


def duplicates(crm):
    twins = crm.twins()
    for how, pairs in groupby(twins, key=lambda t: t.how):
        yield f"### {how.capitalize()}"
        yield "\n".join(f"- **{md(t.row['Name'])}** and **{md(t.other['Name'])}**. {t.why}\n  - {facts(crm, t.row)}\n  - {facts(crm, t.other)}"
                        for t in pairs)
    if not twins:
        yield "Nothing here."


def facts(crm, account):
    last = account["LastActivityDate"]
    return (f"{md(account['Name'])} ({account['Id']}): {age(crm.today - day(account['CreatedDate']))} old, "
            f"{count(crm.open_deals(account['Id']), 'open deal')}, {f'last activity {last}' if last else 'no activity logged'}")


def age(gap):
    for thing, days in (("year", 365.25), ("month", 30.4)):
        if gap.days >= 2 * days or thing == "month" and gap.days >= 60:
            return count(round(gap.days / days), thing)
    return count(max(gap.days, 0), "day")
