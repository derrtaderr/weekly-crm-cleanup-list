"""The part that talks to Salesforce. Standard library only.

Started as a copy of the client in fix_deals.py, github.com/derrtaderr/funnel-leak-report.
Errors never hold a person's name or id, the token or the address of an org, because people paste errors into tickets.
"""
import http.client
import json
import os
import re
import socket
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

API = "68.0"
TIMEOUT = 60  # seconds to wait for one answer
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


class NoAccess(Problem):
    """This user may not read or change this kind of record, or one of its fields."""


class Unknown(Problem):
    """A write that may or may not have happened, or may still happen. Nothing more is written until that is settled."""

    def __init__(self, text):
        super().__init__(text, stop=True, unsure=True)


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


def quote(text):
    """Text as a query string that can't end early."""
    for raw, safe in (("\\", "\\\\"), ("'", "\\'"), ("\n", "\\n"), ("\r", "\\r"), ("\t", "\\t"), ("\b", "\\b"), ("\f", "\\f")):
        text = text.replace(raw, safe)
    return f"'{text}'"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Following a redirect would send the token to another address."""

    def redirect_request(self, *args):
        return None


class Salesforce:
    def __init__(self, url, token):
        self.url, self._token = url, token
        self._host = urllib.parse.urlsplit(url).hostname
        self._open = urllib.request.build_opener(NoRedirect, *[urllib.request.ProxyHandler({})] * (self._host in LOCAL)).open

    def _send(self, method, path, body=None, headers=None):
        req = urllib.request.Request(self.url + path, data=body, method=method, headers=headers or {})
        if not path.startswith("/services/Soap/"):  # SOAP carries the token in its body
            req.add_header("Authorization", f"Bearer {self._token}")
        try:
            with self._open(req, timeout=TIMEOUT) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            try:
                with e:
                    body = e.read()
            except (OSError, http.client.HTTPException):
                raise Problem(f"Salesforce's answer was cut off (HTTP {e.code}).", unsure=True) from None
            raise refusal(e.code, body) from None
        except socket.timeout:  # its own class before Python 3.10
            raise Problem("Salesforce didn't answer in time.", unsure=True) from None
        except (OSError, http.client.HTTPException) as e:
            if isinstance(getattr(e, "reason", None), socket.timeout):
                raise Problem("Salesforce didn't answer in time.", unsure=True) from None
            why = re.sub(re.escape(self._host), "that address", str(getattr(e, "reason", None) or e), flags=re.I)
            raise Problem(f"Couldn't reach Salesforce: {why.rstrip('.')}. Check your connection and SF_INSTANCE_URL.", unsure=True) from None

    def whoami(self):
        """The org and the user this token belongs to. SOAP has one call for both."""
        body = ('<?xml version="1.0" encoding="UTF-8"?><env:Envelope xmlns:env="http://schemas.xmlsoap.org/soap/envelope/" '
                f'xmlns="urn:partner.soap.sforce.com"><env:Header><SessionHeader><sessionId>{escape(self._token)}</sessionId>'
                "</SessionHeader></env:Header><env:Body><getUserInfo/></env:Body></env:Envelope>")
        root = tree(self._send("POST", f"/services/Soap/u/{API}", body.encode(),
                               {"Content-Type": "text/xml; charset=UTF-8", "SOAPAction": "getUserInfo"}))
        r = root.find(".//getUserInfoResponse/result") if root is not None else None
        if r is None:
            raise not_an_answer()
        org, user = full_id(r.findtext("organizationId"), "Organization"), full_id(r.findtext("userId"), "User")
        if not org or not user:
            raise not_an_answer()
        return {"org": org, "org_name": r.findtext("organizationName") or "", "user": user}

    def query(self, soql, deleted=False):
        """Every row of a query, across all its pages. With `deleted`, also records in the recycle bin."""
        path = f"/services/data/v{API}/query{'All' if deleted else ''}?" + urllib.parse.urlencode({"q": soql})
        rows, page = [], {}
        while page.get("done") is not True:
            page = parsed(self._send("GET", path))
            part, total, path = page.get("records"), page.get("totalSize"), page.get("nextRecordsUrl")
            if (not isinstance(part, list) or not all(isinstance(r, dict) for r in part) or not isinstance(total, int)
                    or page.get("done") is not True and not str(path).startswith("/services/data/")):
                raise not_an_answer()
            rows += part
        if len(rows) != total:
            raise Problem(f"Salesforce sent {len(rows)} of {total} records, so the list would be short. Run it again.", stop=True)
        return rows

    def set_owner(self, kind, rid, owner):
        """Give one record to another user. Nothing else is sent."""
        answer = self._send("PATCH", f"/services/data/v{API}/sobjects/{kind}/{rid}", json.dumps({"OwnerId": owner}).encode(),
                            {"Content-Type": "application/json"})
        if answer.strip():  # a write that worked has nothing to say
            raise not_an_answer()

    def find(self, kind, fields, field, values, also=None, deleted=False):
        """Rows where a field is one of the values. Long lists take several queries."""
        values, rows = sorted(set(values)), {}
        for i in range(0, len(values), 100):
            where = f"{field} IN ({', '.join(map(quote, values[i:i + 100]))})" + (f" AND {also}" if also else "")
            rows.update((r["Id"], r) for r in self.select(kind, fields, where, deleted))
        return list(rows.values())

    def select(self, kind, fields, where=None, deleted=False):
        """Rows of one kind of record, each with an id and every field that was asked for."""
        rows = self.query(f"SELECT Id, {', '.join(fields)} FROM {kind}" + (f" WHERE {where}" if where else ""), deleted)
        if not all(r.get("Id") and set(fields) <= set(r) for r in rows):
            raise not_an_answer()
        return rows


def refusal(status, body):
    """The plain line for an error answer, marked unsure unless it proves nothing was written."""
    if 300 <= status < 400:
        return Problem("Salesforce sent this request to another address. Check SF_INSTANCE_URL.", stop=True)
    fault = tree(body)
    if fault is not None and fault.findtext(".//faultcode"):
        code = fault.findtext(".//faultcode").split(":")[-1]
        return explain(code, (fault.findtext(".//faultstring") or "").replace(f"{code}: ", "", 1))
    try:
        first = json.loads(body)[0]
        problem = explain(first["errorCode"], first.get("message") or "")
        problem.unsure = status >= 500 or status == 408
        return problem
    except (ValueError, LookupError, TypeError, AttributeError):
        return Problem(f"Salesforce couldn't answer (HTTP {status}). Try again later.", unsure=True)


def explain(code, message):
    """Turn a Salesforce error into one plain line, without the user ids it may hold."""
    message = re.sub(r"\b005[A-Za-z0-9]{12}(?:[A-Za-z0-9]{3})?\b", "a user", message)
    if code in ("INVALID_SESSION_ID", "INVALID_AUTH_HEADER"):
        return Problem("Your Salesforce access token has expired or isn't valid. Get a new one and set SF_ACCESS_TOKEN again.", stop=True)
    if code == "REQUEST_LIMIT_EXCEEDED":
        return Problem("Salesforce's request limit for your org is used up for now. Try again later.", stop=True)
    if code == "INACTIVE_OWNER_OR_USER":
        return Problem("Salesforce won't give a record to someone whose login is off, unless your org allows it and you have the "
                       "permission Update Records with Inactive Owners.")
    if code == "FIELD_CUSTOM_VALIDATION_EXCEPTION":
        return Problem(f"A validation rule in your org blocked this: {message}")
    if code in ("INVALID_FIELD", "INVALID_TYPE") or code.startswith(("INSUFFICIENT_ACCESS", "API_DISABLED")):
        return NoAccess(f"Your Salesforce user is missing a permission this needs. Salesforce said: {message}")
    return Problem(f"Salesforce refused this ({code}): {message}")


def parsed(body):
    """The JSON object in an answer."""
    try:
        answer = json.loads(body)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise not_an_answer()
    return answer


def tree(body):
    """Parsed XML without namespaces, or None if it isn't XML."""
    try:
        root = ET.fromstring(body)
    except (ET.ParseError, ValueError):
        return None
    for el in root.iter():
        el.tag = el.tag.split("}")[-1]
    return root


def not_an_answer():
    return Problem("Salesforce sent something that isn't an answer. Check SF_INSTANCE_URL.", unsure=True)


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
