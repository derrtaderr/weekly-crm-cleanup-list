"""Files on this machine: written whole or not at all, and safe to open in a spreadsheet.

Partly from fix_deals.py, github.com/derrtaderr/funnel-leak-report.
"""
import contextlib
import csv
import io
import os
import re

from salesforce import Problem


def safe_cell(value):
    """A CSV cell a spreadsheet will show as text, never run as a formula."""
    text = "" if value is None else str(value)
    if text.strip()[:1] in tuple("=+-@\uff1d\uff0b\uff0d\uff20") and not re.fullmatch(r"[+-]?\d+(\.\d+)?", text):
        return "'" + text
    return text


def save(path, text, encoding="utf-8"):
    """Write next to the target, then swap it in, so a failure never leaves half a file. Only you can read it."""
    tmp = path + ".part"
    try:
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", newline="", encoding=encoding) as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError as e:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise not_saved(path, e) from None


def not_saved(path, e):
    return Problem(f"Couldn't save {path}: {e.strerror or e}.", stop=True)


def save_csv(path, header, rows):
    """The mark utf-8-sig adds at the start is what makes Excel read accented names correctly."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(header)
    w.writerows([safe_cell(v) for v in row] for row in rows)
    save(path, out.getvalue(), "utf-8-sig")


def read_csv(path, needs, hint):
    """The rows of a CSV file as (line number, row)."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        return [(reader.line_num, row) for row in reader]
