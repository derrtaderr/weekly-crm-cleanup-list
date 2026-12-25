"""What is wrong in the CRM: records of people who left, stale deals, likely duplicate accounts. Reads only."""
import datetime as dt
import functools
import re
import unicodedata
import urllib.parse
from dataclasses import dataclass

from salesforce import NoAccess

DEAL = ["Name", "AccountId", "OwnerId", "StageName", "Amount", "CloseDate", "LastActivityDate", "CreatedDate"]
ACCOUNT = ["Name", "Website", "ParentId", "OwnerId", "LastActivityDate", "CreatedDate"]
KIND = {"Opportunity": "deal", "Account": "account"}  # what people call them
RECENT = 30  # days
USER = ["Name", "IsActive", "UserType", "ManagerId"]

# Websites many companies share. One of these on an account says nothing about which company it is.
SHARED_SITES = {
    "linkedin.com", "facebook.com", "instagram.com", "twitter.com", "x.com", "youtube.com", "tiktok.com", "crunchbase.com", "yelp.com",
    "google.com", "goo.gl", "bit.ly", "linktr.ee", "medium.com", "github.com", "github.io", "gitlab.io", "notion.site", "notion.so",
    "wixsite.com", "wix.com", "squarespace.com", "wordpress.com", "blogspot.com", "weebly.com", "webflow.io", "godaddysites.com",
    "myshopify.com", "shopify.com", "etsy.com", "amazon.com", "ebay.com", "carrd.co", "framer.website", "netlify.app", "vercel.app",
    "herokuapp.com", "fb.com", "google.co.uk", "pages.dev", "business.site", "gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com", "example.com",
}

LEGAL = {"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co", "company", "plc", "lp", "llp", "pllc", "gmbh", "ag", "kg",
         "sa", "sas", "sarl", "srl", "spa", "bv", "nv", "ab", "as", "aps", "oy", "pty", "pte", "kk"}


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


@dataclass
class Twin:
    """An account that may be the same company as an older one."""
    row: dict
    other: dict
    how: str  # likely or possible
    why: str


@functools.lru_cache(maxsize=None)
def site(url):
    """The domain of a website, however it was typed. Blank if it can't be read, or if many companies share it."""
    url = (url or "").strip().lower()
    try:
        host = (urllib.parse.urlsplit(url if "//" in url else "//" + url).hostname or "").rstrip(".")
    except ValueError:
        return ""
    if not re.fullmatch(r"([^\W_]([\w-]*[^\W_])?\.)+[^\W\d_][\w-]*[^\W_]", host):
        return ""
    if any(host == s or host.endswith("." + s) for s in SHARED_SITES):
        return ""
    return host[4:] if host.startswith("www.") else host


@functools.lru_cache(maxsize=None)
def name_key(name):
    """A company name without case, punctuation and legal endings. Blank if nothing is left."""
    text = re.sub("[.'\u2018\u2019`]", "", unicodedata.normalize("NFC", (name or "").casefold()))
    words = "".join(c if c.isalnum() or unicodedata.category(c)[0] == "M" else " " for c in text).split()  # M: accents and vowel signs
    while words and words[-1] in LEGAL:
        words.pop()
    return "".join(words)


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
    return bool(user) and why_not(user) is None


def why_not(user):
    """What keeps a user from being given a record, or None."""
    if user["UserType"] != "Standard":
        return "a system, partner or customer login"
    if not user["IsActive"]:
        return "someone whose login is off"
    return "someone whose login is frozen" if user.get("Frozen") else None


def frozen(sf, ids):
    """Which of these users have a frozen login, or None if there is no telling.

    Someone whose login is frozen still counts as active. Some users have no row at all, so one that is missing says nothing.
    """
    try:
        rows = sf.find("UserLogin", ["UserId", "IsFrozen"], "UserId", ids)
    except NoAccess as e:
        if e.unsure:
            raise
        rows = []
    return {r["UserId"] for r in rows if r["IsFrozen"]} if rows or not ids else None


class Crm:
    """Every open deal and every account, and the people who own them."""

    def __init__(self, sf, today):
        self.sf, self.today = sf, today
        self.deals = by_id(sf.select("Opportunity", DEAL, "IsClosed = false"))
        self.accounts = by_id(sf.select("Account", ACCOUNT))
        owners = {r["OwnerId"] for rows in (self.deals, self.accounts) for r in rows.values()} - {None}
        self.frozen_known = True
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
            could = {i for i, u in found.items() if works(u)}
            stopped = frozen(self.sf, could)
            self.frozen_known = self.frozen_known and stopped is not None
            for i in stopped or ():
                users[i]["Frozen"] = True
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
        account = self.accounts.get(deal["AccountId"])
        owner = account and self.users.get(account["OwnerId"])
        if works(owner):
            return owner, "Owns the account."
        boss, why = self._manager(person)
        return boss, why or "No account owner or manager who can take it. A person has to choose."

    def _suggest_for_account(self, account, person):
        owners = by_id(self.users[d["OwnerId"]] for d in self.deals_at.get(account["Id"], ())
                       if works(self.users.get(d["OwnerId"])))
        if len(owners) == 1:
            return *owners.values(), "The only active person with open deals there."
        boss, why = self._manager(person)
        if len(owners) > 1:
            split = f"Its open deals belong to {len(owners)} active people"
            return boss, f"{split}, so this is the {why[0].lower()}{why[1:]}" if boss else (
                f"{split} and no manager can take it. A person has to choose.")
        return boss, why or "Nobody with open deals there and no manager who can take it. A person has to choose."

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

    def twins(self):
        """Each account that may be the same company as an older one, with the oldest such account."""
        found, at_site, named = [], {}, {}
        for a in sorted(self.accounts.values(), key=lambda a: (a["CreatedDate"], a["Id"])):
            domain, name = site(a["Website"]), name_key(a["Name"])
            same_site, same_name = at_site.setdefault(domain, []), named.setdefault(name, [])
            other = next((o for o in same_site if not self._family(a, o)), None) if domain else None
            if other:
                found.append(Twin(a, other, "likely", f"Same website domain ({domain})."))
            else:
                other = next((o for o in same_name if not self._clash(domain, site(o["Website"])) and not self._family(a, o)), None) if name else None
                if other:
                    found.append(Twin(a, other, "possible", "Same name, and their websites don't say they are two companies."))
            same_site.append(a)
            same_name.append(a)
        return sorted(found, key=lambda t: (t.how, by_name(t.other), by_name(t.row)))

    @staticmethod
    def _clash(a, b):
        """Whether two websites say these are two companies. A part of one website, like shop.acme.com, doesn't."""
        return bool(a and b) and not f".{a}".endswith(f".{b}") and not f".{b}".endswith(f".{a}")

    def _family(self, a, b):
        """Whether two accounts were linked on purpose: one is above the other, or they share a top parent under two names."""
        if self.linked(a, b):
            return True
        above_a, above_b = self._above(a), self._above(b)
        return bool(above_a and above_b) and above_a[-1] == above_b[-1] and name_key(a["Name"]) != name_key(b["Name"])

    def linked(self, a, b):
        """Whether one of two accounts is somewhere above the other."""
        return a["Id"] in self._above(b) or b["Id"] in self._above(a)

    def _above(self, account):
        """The ids of an account's parent, its parent's parent and so on."""
        ids = []
        while account and account["ParentId"] and account["ParentId"] not in ids:
            ids.append(account["ParentId"])
            account = self.accounts.get(ids[-1])
        return ids

    def open_deals(self, account_id):
        return len(self.deals_at.get(account_id, ()))

    def hidden_owner(self):
        """Records whose owner this user can't see, so there is no telling whether that person left."""
        return [r for rows in (self.deals, self.accounts) for r in rows.values() if r["OwnerId"] not in self.users]
