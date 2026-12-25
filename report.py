"""The files a person reads: the owner plan to approve, the list itself, and what stays behind."""
import re
from collections import Counter
from itertools import groupby

from jobs import KIND, by_id, day
from salesforce import clean
from weekly import KEEP

PLAN = ["approve", "status", "type", "name", "account", "close_date", "current_owner", "new_owner", "why", "note", "undo", "record_id", "owner_id",
        "org_id", "plan_id"]
LEFT = ["still_with", "type", "name", "record_id"]
TITLE = "# CRM cleanup list"
OFF = "'s login is off, and Salesforce refuses to give a record back to a login that is off."
MANY = 5  # names to show before counting the rest


def names(rows):
    """The first few names, and how many more there are."""
    return ", ".join([clean(r["Name"]) or "no name" for r in rows[:MANY]] + [f"and {len(rows) - MANY:,} more"] * (len(rows) > MANY))


def not_known(people):
    """A line that names those of these people whose login couldn't be checked, if there are any."""
    who = list(by_id(u for u in people if u and u["unsure"]).values())
    if who:
        yield (f"Couldn't check whether {'this login is' if len(who) == 1 else 'these logins are'} frozen: {names(who)}. "
               "Someone with a frozen login may be about to leave.")


def person(user):
    """A user as a cell a person can read and apply can look up."""
    return f"{user['Name']} ({user['Id']})" if user else ""


def plan_rows(crm, change, org, plan_id):
    """One row for each record that needs a new owner."""
    late = {s.row["Id"]: s.days for s in crm.stale()}
    for h in crm.handovers():
        r, days = h.row, late.get(h.row["Id"])
        account = crm.accounts.get(r.get("AccountId")) or {}
        cells = {"status": change.status(f"owner:{r['Id']}"), "type": KIND[h.kind], "name": r["Name"], "account": account.get("Name"), "close_date": r.get("CloseDate"),
                 "current_owner": h.person["Name"], "new_owner": person(h.new), "why": h.why, "undo": f"Normally can't be undone. {h.person['Name']}{OFF}",
                 "note": f"Also {count(days, 'day')} past its close date." if days else "", "record_id": r["Id"], "owner_id": h.person["Id"],
                 "org_id": org, "plan_id": plan_id}
        yield [cells.get(c) for c in PLAN]


def left_rows(crm, stays):
    """One row for each contact, lead and task that stays with someone who left."""
    for who, rows in stays.items():
        for what, r in rows:
            yield [crm.users[who]["Name"], what, r["Name"], r["Id"]]


def count(n, thing):
    return f"{n:,} {thing}{'' if n == 1 else 's'}"


def md(text):
    """CRM text on one line, as plain words: no links, pictures, HTML or bold. Many readers also turn a bare address into a link."""
    return re.sub(r"([\\`*_~\[\]<>@]|:(?=//)|&(?=#?\w+;)|(?<=\bwww)\.)", r"\\\1", clean(text), flags=re.I)


def ref(row):
    return f"**{md(row['Name'])}** ({row['Id']})"


def shown(crm, change):
    """How many items the list shows as new and as still open. A stale deal of someone who left is shown once, with that person."""
    keys = ([f"owner:{h.row['Id']}" for h in crm.handovers()] + [f"stale:{s.row['Id']}" for s in crm.stale() if not s.owner_left]
            + [f"twin:{t.row['Id']}" for t in crm.twins()])
    old = sum(k in change.since for k in keys)
    return len(keys) - old, old


def each(items):
    """Each record once, as id, name and reason. A deal may have been on the list for two reasons."""
    return list(dict.fromkeys((i.key.split(":")[1], i.name, i.why) for i in items))


def bullets(items):
    return "\n".join(f"- **{md(name)}** ({rid}): {md(why)}" for rid, name, why in each(items))


def since(crm, change):
    if not change.last:
        return "This is the first run, so there is nothing to compare with."
    new, old = shown(crm, change)
    unsure = f", {len(each(change.unsure))} can't tell" if change.unsure else ""
    dropped = f", {len(each(change.dropped))} dropped without an answer" if change.dropped else ""
    return f"Since the last run on {change.last}: {new} new, {old} still open, {len(each(change.fixed))} fixed{unsure}{dropped}."


def summary(crm, change):
    """The list in a few lines."""
    handovers, twins = crm.handovers(), Counter(t.how for t in crm.twins())
    kinds, who = Counter(h.kind for h in handovers), len({h.person["Id"] for h in handovers})
    return [f"People who left: {who} {'person' if who == 1 else 'people'} with {count(kinds['Opportunity'], 'open deal')} and "
            f"{count(kinds['Account'], 'account')}", *not_checked(crm), f"Stale deals: {sum(not s.owner_left for s in crm.stale())}",
            f"Duplicate accounts: {twins['likely']} likely, {twins['possible']} possible", since(crm, change)]


def not_checked(crm):
    hidden = len(crm.hidden_owner())
    if hidden:
        yield f"Not checked: {count(hidden, 'record')}, because you can't see who owns {'it' if hidden == 1 else 'them'}"


def markdown(crm, change, stays, org_name):
    """The list itself."""
    def tag(key):
        said = change.status(key)
        return f" *{said[0].upper()}{said[1:]}.*" if said else ""
    out = [f"{TITLE}, {crm.today}", f"For {md(org_name)}. {since(crm, change)}"]
    out += ["## 1. People who left", *people(crm, stays, tag), "## 2. Stale deals", *stale_deals(crm, tag), "## 3. Duplicate accounts", *duplicates(crm, tag)]
    if change.fixed:
        out += ["## Fixed since the last run", bullets(change.fixed)]
    if change.unsure or change.dropped:
        out += ["## Can't tell"]
    if change.unsure:
        out += ["These were on the last list. They aren't on this one, and they aren't called fixed.", bullets(change.unsure)]
    if change.dropped:
        out += [f"This is the last time the list names these. They were last seen open more than {KEEP} days ago, and there is still no telling what became "
                "of them.", bullets(change.dropped)]
    return "\n\n".join(out) + "\n"


def people(crm, stays, tag):
    handovers, late = crm.handovers(), {s.row["Id"]: s.days for s in crm.stale()}
    hidden = len(crm.hidden_owner())
    if hidden:
        yield (f"**{count(hidden, 'record')} couldn't be checked.** Your Salesforce user can't see who owns {'it' if hidden == 1 else 'them'}, so there "
               "is no telling whether that person left.")
    if handovers:
        yield "To move any of these, type yes next to them in owner_plan.csv. Then run apply."
        yield from map(md, not_known(h.new for h in handovers))
    for _, records in groupby(handovers, key=lambda h: h.person["Id"]):
        records = list(records)
        who = records[0].person
        yield f"### {md(who['Name'])}"
        yield "\n".join(handover(h, late.get(h.row["Id"])) + tag(f"owner:{h.row['Id']}") for h in records)
        yield f"Moving these normally can't be undone. {md(who['Name'])}{OFF}"
        yield behind(who, stays[who["Id"]])
    if not handovers:
        yield "Nothing found in what could be checked." if hidden else "Nothing here."


def handover(h, days):
    closes = f", closes {h.row['CloseDate']}" if h.kind == "Opportunity" else ""
    new = md(h.new["Name"]) if h.new else "you choose"
    late = f" Also {count(days, 'day')} past its close date." if days else ""
    return f"- {KIND[h.kind].capitalize()} {ref(h.row)}{closes}. New owner: **{new}**. {md(h.why)}{late}"


def behind(who, rows):
    """What is still with someone who left, with the first few names."""
    parts = []
    for what, thing in (("contact", "contact"), ("lead", "lead"), ("task", "open task")):
        theirs = [r for kind, r in rows if kind == what]
        if theirs:
            parts.append(f"{count(len(theirs), thing)} ({md(names(theirs))})")
    if not parts:
        return f"Nothing else is still with {md(who['Name'])}."
    return f"Stays with {md(who['Name'])}, because this tool doesn't move it: {', '.join(parts)}. All of them are in left_behind.csv."


def stale_deals(crm, tag):
    deals = [s for s in crm.stale() if not s.owner_left]
    for _, theirs in groupby(deals, key=lambda s: s.rep and s.rep["Id"]):
        theirs = list(theirs)
        rep = theirs[0].rep
        yield "### " + (md(rep["Name"]) + ("" if rep["IsActive"] else " (login is off)") if rep else "Someone you can't see")
        yield "\n".join(f"- {ref(s.row)}, {count(s.days, 'day')} past its close date ({s.row['CloseDate']}). {s.question}{tag('stale:' + s.row['Id'])}"
                        for s in theirs)
    if not deals:
        yield "Nothing here."


def duplicates(crm, tag):
    twins = crm.twins()
    for how, pairs in groupby(twins, key=lambda t: t.how):
        yield f"### {how.capitalize()}"
        yield "\n".join(f"- **{md(t.row['Name'])}** and **{md(t.other['Name'])}**. {t.why}{tag('twin:' + t.row['Id'])}\n  - {facts(crm, t.row)}\n  - {facts(crm, t.other)}"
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
