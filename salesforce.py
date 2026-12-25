"""The part that talks to Salesforce. Standard library only.

Started as a copy of the client in fix_deals.py, github.com/derrtaderr/funnel-leak-report.
Errors never hold a person's name or id, the token or the address of an org, because people paste errors into tickets.
"""
import os
import re
import unicodedata

LOCAL = ("127.0.0.1", "localhost", "::1")
PREFIX = {"Account": "001", "Contact": "003", "User": "005", "Opportunity": "006", "Organization": "00D"}


class Problem(Exception):
    """Something a person has to know about or fix. The text is one plain line, ready to show.

    stop:   every later call would fail the same way, so end the run.
    unsure: no answer came back, so a write may or may not have happened.
    """

    def __init__(self, text, stop=False, unsure=False):
        super().__init__(clean(text))
        self.stop, self.unsure = stop, unsure


def clean(text):
    """One line, without control or invisible characters, so CRM text can't touch the terminal."""
    text = re.sub(r"\s+", " ", str(text))
    return "".join(c for c in text if unicodedata.category(c)[0] != "C").strip()


def full_id(value, kind):
    """The 18-character form of a Salesforce id, or None if it isn't an id of that kind.

    Reports export 15-character ids. The last three characters are a check on the first 15.
    """
    v = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9]{15}(?:[A-Z0-5]{3})?", v) or not v.startswith(PREFIX[kind]):
        return None
    check = ""
    for i in (0, 5, 10):
        check += "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"[sum(1 << k for k, c in enumerate(v[i:i + 5]) if c.isupper())]
    return v[:15] + check if v[15:] in ("", check) else None


def kind_of(value):
    """Which kind of record an id belongs to, or None if it isn't an id this tool knows."""
    return next((kind for kind in PREFIX if full_id(value, kind)), None)


class Salesforce:
    def __init__(self, url, token):
        self.url, self._token = url, token


def connect():
    """Read the address and the token from the environment."""
    url = os.environ.get("SF_INSTANCE_URL", "").strip().rstrip("/")
    token = os.environ.get("SF_ACCESS_TOKEN", "").strip()
    if not url:
        raise Problem("Set SF_INSTANCE_URL to your Salesforce address, like https://yourcompany.my.salesforce.com")
    if not token:
        raise Problem("Set SF_ACCESS_TOKEN to a Salesforce access token.")
    if re.search(r"[^\x21-\x7e]", token):
        raise Problem("SF_ACCESS_TOKEN has a space or line break inside it. Copy it again.")
    scheme, _, rest = url.partition("://")
    host = re.sub(r":\d+$", "", rest).strip("[]").lower()
    if scheme.lower() != "https" and not (scheme.lower() == "http" and host in LOCAL):
        raise Problem("SF_INSTANCE_URL has to start with https://, so your token is never sent in the clear.")
    port = re.search(r"(?<=:)\d+$", rest)
    label = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
    if not re.fullmatch(rf"({label}\.)*{label}(:\d+)?|\[::1\](:\d+)?", rest, re.I | re.A) or port and int(port[0]) > 65535:
        raise Problem("SF_INSTANCE_URL should be only the address, like https://yourcompany.my.salesforce.com")
    if host.endswith(".lightning.force.com"):
        raise Problem("SF_INSTANCE_URL is the browser address. Use the one that ends in my.salesforce.com")
    return Salesforce(url, token)
