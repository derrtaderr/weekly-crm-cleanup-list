#!/usr/bin/env python3
"""A small stand-in for Salesforce that runs on your own machine, for the demo and the tests.

It speaks the few parts of the real API that cleanup.py uses. Records live in memory and are gone when it stops.
Every company and person in it is made up.

Started as a copy of fake_salesforce.py in github.com/derrtaderr/funnel-leak-report.
"""
import argparse
import datetime as dt
import json
import re
import socket
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

API = "/services/data/v68.0"
SOAP = "/services/Soap/u/68.0"
NS = "urn:partner.soap.sforce.com"
PREFIX = {"Account": "001", "Contact": "003", "User": "005", "Opportunity": "006", "Lead": "00Q", "Task": "00T",
          "Organization": "00D"}
OWNED = {"OwnerId": None, "CreatedDate": None, "IsDeleted": False}
FIELDS = {
    "User": {"Name": None, "Username": None, "Email": None, "IsActive": True, "UserType": "Standard", "ManagerId": None},
    "UserLogin": {"UserId": None, "IsFrozen": False},
    "Account": {"Name": None, "Website": None, "ParentId": None, "LastActivityDate": None, **OWNED},
    "Opportunity": {"Name": None, "AccountId": None, "StageName": "Discovery", "IsClosed": False, "IsWon": False, "Amount": None,
                    "CloseDate": None, "LastActivityDate": None, **OWNED},
    "Contact": {"Name": None, "Email": None, "AccountId": None, **OWNED},
    "Lead": {"Name": None, "Company": None, "IsConverted": False, **OWNED},
    "Task": {"Subject": None, "WhatId": None, "IsClosed": False, **OWNED},
}


class ApiError(Exception):
    def __init__(self, status, code, message, fields=()):
        super().__init__(message)
        self.status, self.code, self.message, self.fields = status, code, message, list(fields)


def suffix(id15):
    """The three check characters Salesforce adds to a 15-character id."""
    out = ""
    for i in range(0, 15, 5):
        out += "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"[sum(1 << k for k, c in enumerate(id15[i:i + 5]) if c.isupper())]
    return out


class Org:
    """The records of one made-up company's Salesforce."""

    def __init__(self, token="demo-token", number=1):
        self.token = token
        self.tables = {t: {} for t in FIELDS}
        self.counter = number * 1000000
        self.id = self.new_id("Organization")
        self.name = "Demo Org"
        self.user_id = self.add("User", Name="Ops Admin")
        self.allow_inactive_owners = False  # the org setting plus the "Update Records with Inactive Owners" permission
        self.no_access = set()  # kinds of record this user may not read at all
        self.hidden = set()  # (user, record) pairs from hide()

    def new_id(self, kind):
        self.counter += 1
        id15 = f"{PREFIX[kind]}{self.counter:012d}"
        return id15 + suffix(id15)

    def add(self, kind, **values):
        unknown = set(values) - set(FIELDS[kind])
        if unknown:
            raise ValueError(f"{kind} has no {unknown}")
        rid = self.new_id(kind)
        row = {"Id": rid, **FIELDS[kind], **values}
        if "CreatedDate" in row:
            row["CreatedDate"] = row["CreatedDate"] or now()
            row["OwnerId"] = row["OwnerId"] or self.user_id
        self.tables[kind][rid] = row
        if kind == "User":
            login = "0Yw" + rid[3:]
            self.tables["UserLogin"][login] = {"Id": login, "UserId": rid, "IsFrozen": False}
        return rid

    def freeze(self, user):
        """Stop someone from logging in without turning the login off. The user still counts as active."""
        self.get("UserLogin", "0Yw" + user[3:])["IsFrozen"] = True

    def get(self, kind, rid):
        return self.tables[kind].get(rid)

    def all(self, kind):
        return list(self.tables[kind].values())

    def delete(self, kind, rid, purge=False):
        """Put a record in the recycle bin, or with `purge` remove it for good."""
        if purge:
            del self.tables[kind][rid]
        else:
            self.tables[kind][rid]["IsDeleted"] = True

    def hide(self, rid, user=None):
        """Keep one user from seeing one record. Without a name, the user the token belongs to."""
        self.hidden.add((user or self.user_id, rid))

    def sees(self, rid):
        return (self.user_id, rid) not in self.hidden


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000+0000")


# --- a small reader for the query language -------------------------------------------------------------------

TOKEN = re.compile(r"\s*(?:(?P<str>'(?:\\.|[^'\\])*')|(?P<op>[=(),])|(?P<word>[A-Za-z_]\w*))")
UNESCAPE = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "'": "'", '"': '"', "\\": "\\"}


def tokens(q):
    out, pos = [], 0
    q = q.rstrip()
    while pos < len(q):
        m = TOKEN.match(q, pos)
        if not m:
            raise ApiError(400, "MALFORMED_QUERY", f"unexpected token near: {q[pos:pos + 20]}")
        out.append((m.lastgroup, m.group(m.lastgroup)))
        pos = m.end()
    return out


def unescape(raw):
    def one(m):
        if m.group(1) not in UNESCAPE:
            raise ApiError(400, "MALFORMED_QUERY", f"invalid escape \\{m.group(1)}")
        return UNESCAPE[m.group(1)]
    return re.sub(r"\\(.)", one, raw[1:-1], flags=re.S)


class Query:
    """SELECT fields FROM one object WHERE conditions joined by AND. That is all cleanup.py asks."""

    def __init__(self, org, text, deleted=False):
        self.org, self.t, self.i, self.deleted = org, tokens(text), 0, deleted
        self.word("SELECT")
        self.fields = [self.next()[1]]
        while self.peek() == ",":
            self.next()
            self.fields.append(self.next()[1])
        self.word("FROM")
        self.kind = self.next()[1]
        if self.kind not in FIELDS or self.kind in org.no_access:
            raise ApiError(400, "INVALID_TYPE", f"sObject type '{self.kind}' is not supported.")
        for f in self.fields:
            self.check(f)
        self.tests = []
        if self.peek().upper() == "WHERE":
            self.next()
            self.tests.append(self.one())
            while self.peek().upper() == "AND":
                self.next()
                self.tests.append(self.one())
        if self.i != len(self.t):
            raise ApiError(400, "MALFORMED_QUERY", f"unexpected token: {self.peek()}")

    def peek(self):
        return self.t[self.i][1] if self.i < len(self.t) else ""

    def next(self):
        if self.i >= len(self.t):
            raise ApiError(400, "MALFORMED_QUERY", "unexpected end of query")
        self.i += 1
        return self.t[self.i - 1]

    def word(self, w):
        if self.next()[1].upper() != w:
            raise ApiError(400, "MALFORMED_QUERY", f"expecting {w}")

    def check(self, field):
        if field != "Id" and field not in FIELDS[self.kind]:
            raise ApiError(400, "INVALID_FIELD", f"No such column '{field}' on entity '{self.kind}'.")
        return field

    def literal(self):
        kind, raw = self.next()
        if kind == "str":
            return fold(unescape(raw))
        if raw.lower() in ("true", "false", "null"):
            return {"true": True, "false": False, "null": None}[raw.lower()]
        raise ApiError(400, "MALFORMED_QUERY", f"unexpected token: {raw}")

    def one(self):
        field = self.check(self.next()[1])
        op = self.next()[1].upper()
        if op == "IN":
            self.word("(")
            values = [self.literal()]
            while self.peek() == ",":
                self.next()
                values.append(self.literal())
            self.word(")")
            return lambda row: fold(row[field]) in values
        if op != "=":
            raise ApiError(400, "MALFORMED_QUERY", f"unexpected token: {op}")
        want = self.literal()
        return lambda row: fold(row[field]) == want

    def run(self):
        return [{"attributes": {"type": self.kind, "url": f"{API}/sobjects/{self.kind}/{r['Id']}"}, **{f: r[f] for f in self.fields}}
                for r in self.org.all(self.kind) if self.org.sees(r["Id"]) and (self.deleted or not r.get("IsDeleted"))
                and all(t(r) for t in self.tests)]


def fold(v):
    """Salesforce compares text without regard to case."""
    return v.lower() if isinstance(v, str) else v


def envelope(inner):
    return ('<?xml version="1.0" encoding="UTF-8"?><soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
            f'xmlns:sf="urn:fault.partner.soap.sforce.com" xmlns="{NS}"><soapenv:Body>{inner}</soapenv:Body></soapenv:Envelope>')


# --- the server ----------------------------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body, kind="application/json", headers=None, cut=False):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.close_connection = self.close_connection or cut
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data) + cut))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass  # the caller stopped waiting

    def handle_one(self):
        fake = self.server.fake
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        fake.hits += 1
        fake.last_headers = self.headers
        if fake.delay:
            time.sleep(fake.delay)
        kind = "SOAP" if self.path == SOAP else self.command
        for i, (want, status, out, headers) in enumerate(fake.canned):
            if want == kind:
                del fake.canned[i]
                return self.reply(status, out, headers=headers)
        if kind in fake.holds:
            fake.holds.remove(kind)
            fake.held.append((self.command, self.path, body))
            self.close_connection = True
            return None
        with fake.lock:
            status, out = self.work(body)
        if kind in fake.drops:
            fake.drops.remove(kind)
            self.close_connection = True
            return None
        cut = False
        if kind in fake.breaks:
            status, out, cut = fake.breaks.pop(kind)
        return self.reply(status, out, "text/xml; charset=UTF-8" if self.path == SOAP else "application/json", cut=cut)

    def work(self, body):
        fake = self.server.fake
        if self.path == SOAP:
            return fake.who(body)
        try:
            if self.headers.get("Authorization") != f"Bearer {fake.org.token}":
                raise ApiError(401, "INVALID_SESSION_ID", "Session expired or invalid")
            return fake.rest(self.command, self.path, body)
        except ApiError as e:
            return e.status, [{"message": e.message, "errorCode": e.code, "fields": e.fields}]

    do_GET = do_POST = do_DELETE = do_PATCH = handle_one


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):  # skip the slow host name lookup in HTTPServer
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address[:2]


class FakeSalesforce:
    """Serve an Org on this machine. `url` is the address to use as SF_INSTANCE_URL."""

    def __init__(self, org, port=0):
        self.org, self.lock, self.page_size, self.cursors = org, threading.Lock(), 2000, {}
        self.writes = []
        self.hits, self.delay, self.canned, self.drops = 0, 0, [], []
        self.holds, self.held, self.breaks = [], [], {}
        self.on_write = lambda: None  # called just before each write
        self.server = Server(("127.0.0.1", port), Handler)
        self.server.fake = self
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()

    # `kind` below is GET, PATCH or SOAP.

    def answer_next(self, kind, status, body, headers=None):
        """Give this answer to the next call of this kind instead of doing the work."""
        self.canned.append((kind, status, body, headers))

    def drop_next(self, kind):
        """Do the next call of this kind, then hang up without answering."""
        self.drops.append(kind)

    def hold_next(self, kind):
        """Hang up on the next call of this kind without doing it yet. land() does it."""
        self.holds.append(kind)

    def land(self):
        """Do the writes that were held, the way Salesforce can finish one after the caller gave up."""
        while self.held:
            with self.lock:
                self.rest(*self.held.pop(0))

    def break_after(self, kind, status, body, cut=False):
        """Do the next call of this kind, then answer with this as if it had failed, or with only part of it."""
        self.breaks[kind] = (status, body, cut)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def rest(self, method, path, body):
        url = urllib.parse.urlsplit(path)
        if method == "GET" and url.path in (f"{API}/query", f"{API}/queryAll"):
            rows = Query(self.org, urllib.parse.parse_qs(url.query)["q"][0], deleted=url.path.endswith("All")).run()
            key = f"01g{len(self.cursors):015d}"
            self.cursors[key] = rows
            return 200, self.page(key, 0)
        m = re.fullmatch(f"{API}/query/(01g\\d+)-(\\d+)", url.path)
        if method == "GET" and m and m.group(1) in self.cursors:
            return 200, self.page(m.group(1), int(m.group(2)))
        m = re.fullmatch(f"{API}/sobjects/(Account|Opportunity)/(\\w+)", url.path)
        if method == "PATCH" and m:
            self.change(*m.groups(), json.loads(body))
            return 204, ""
        raise ApiError(404, "NOT_FOUND", "The requested resource does not exist")

    def change(self, kind, rid, values):
        """Change fields on one record. A new owner moves that record and nothing that hangs off it."""
        self.on_write()
        self.writes.append((kind, rid, values))
        row = self.org.get(kind, rid)
        if not row:
            raise ApiError(404, "NOT_FOUND", "Provided external ID field does not exist or is not accessible")
        if row["IsDeleted"]:
            raise ApiError(404, "ENTITY_IS_DELETED", "entity is deleted")
        for field in values:
            if field not in FIELDS[kind]:
                raise ApiError(400, "INVALID_FIELD", f"No such column '{field}' on sobject of type {kind}")
        if "OwnerId" in values:
            owner = self.org.get("User", values["OwnerId"])
            if not owner:
                raise ApiError(400, "INVALID_CROSS_REFERENCE_KEY", "invalid cross reference id", ["OwnerId"])
            if not owner["IsActive"] and not self.org.allow_inactive_owners:
                raise ApiError(400, "INACTIVE_OWNER_OR_USER", f"operation performed with inactive user [{owner['Id']}] as owner of {kind.lower()}")
        row.update(values)

    def who(self, body):
        """The one SOAP call the tool makes, getUserInfo."""
        if ET.fromstring(body).findtext(f".//{{{NS}}}sessionId") != self.org.token:
            return 500, envelope("<soapenv:Fault><faultcode>sf:INVALID_SESSION_ID</faultcode><faultstring>INVALID_SESSION_ID: Invalid "
                                 "Session ID found in SessionHeader</faultstring></soapenv:Fault>")
        return 200, envelope(f"<getUserInfoResponse><result><organizationId>{self.org.id}</organizationId><organizationName>"
                             f"{escape(self.org.name)}</organizationName><userId>{self.org.user_id}</userId></result></getUserInfoResponse>")

    def page(self, key, start):
        rows, end = self.cursors[key], start + self.page_size
        out = {"totalSize": len(rows), "done": end >= len(rows), "records": rows[start:end]}
        if not out["done"]:
            out["nextRecordsUrl"] = f"{API}/query/{key}-{end}"
        return out


# --- a made-up company --------------------------------------------------------------------------------------

def demo_org():
    """A small company on Monday 2026-12-21. Sam Reed left, and so did Sam's manager. test_demo.py has the answers."""
    org = Org()

    def user(name, manager=None, **kw):
        return org.add("User", Name=name, ManagerId=manager, Username=f"{name.lower().replace(' ', '.')}@demo.example",
                       Email=f"{name.lower().replace(' ', '.')}@demo.example", **kw)

    def account(name, owner, website=None, created="2024-03-04", active=None, parent=None):
        return org.add("Account", Name=name, OwnerId=owner, Website=website, CreatedDate=f"{created}T09:00:00.000+0000",
                       LastActivityDate=active, ParentId=parent)

    def deal(name, at, owner, closes, active=None, **kw):
        return org.add("Opportunity", Name=name, AccountId=at, OwnerId=owner, CloseDate=closes, LastActivityDate=active,
                       CreatedDate="2026-06-01T09:00:00.000+0000", **kw)

    priya = user("Priya Nair")
    bo, lena = user("Bo Diaz", priya), user("Lena Fox", priya)
    sam = user("Sam Reed", user("Kim Lowe", priya, IsActive=False), IsActive=False)
    bot = user("Import Bot", UserType="AutomatedProcess", IsActive=False)

    harbor = account("Harbor Dental", bo, "https://www.harbordental.example", active="2026-12-10")
    deal("Harbor renewal", harbor, sam, "2027-01-29", "2026-11-20", Amount=24000)
    deal("Harbor add-on", harbor, bo, "2026-12-21", "2026-12-17", Amount=6000)
    deal("Harbor first year", harbor, sam, "2026-01-30", StageName="Closed Won", IsClosed=True, IsWon=True, Amount=22000)
    old_mill = account("Old Mill Paper", lena, "oldmill.example")
    deal("Old Mill pilot", old_mill, sam, "2026-11-30", Amount=9000)
    copper = account("Copper Kettle Foods", sam, "copperkettle.example", active="2026-10-02")
    deal("Copper expansion", copper, lena, "2026-12-23", "2026-12-18", Amount=31000)
    tidewater = account("Tidewater Labs", sam, "tidewaterlabs.example")
    deal("Tidewater seats", tidewater, bo, "2027-02-12", "2026-12-15", Amount=12000)
    deal("Tidewater support", tidewater, lena, "2027-03-05", "2026-12-16", Amount=4000)

    deal("Ridgeway pilot", account("Ridgeway Clinics", bo, "ridgeway.example"), bo, "2026-11-27", "2026-12-15", Amount=15000)
    deal("Quarry seats", account("Quarry Stone", lena, "quarrystone.example"), lena, "2026-10-30", "2026-08-14", Amount=8000)

    account("Brightwater Inc.", bo, "https://brightwater.example", "2023-02-06", "2026-12-01")
    account("Brightwater", lena, "www.brightwater.example/about", "2026-09-14")
    account("Fern Florists", bot, None, "2025-05-12")
    account("Fern Florists LLC", lena, "fernflorists.example", "2026-10-05", "2026-11-03")
    account("Lakeside Partners", bo, "lakesidepartners.example")
    account("Lakeside Partners", lena, "lakeside-legal.example")
    account("Alder Group Canada", lena, "aldergroup.example/ca", parent=account("Alder Group", bo, "aldergroup.example"))

    org.add("Contact", Name="Dee Moss", AccountId=copper, OwnerId=sam)
    org.add("Contact", Name="Raj Bell", AccountId=tidewater, OwnerId=sam)
    org.add("Lead", Name="Ira Voss", Company="Voss Tiles", OwnerId=sam)
    org.add("Task", Subject="Send the new price", WhatId=copper, OwnerId=sam)
    return org


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8765)
    fake = FakeSalesforce(demo_org(), p.parse_args().port)
    try:
        print(f"export SF_INSTANCE_URL={fake.url}")
        print(f"export SF_ACCESS_TOKEN={fake.org.token}")
        print("Running until you press Ctrl-C.")
        fake.thread.join()
    except KeyboardInterrupt:
        fake.close()


if __name__ == "__main__":
    main()
