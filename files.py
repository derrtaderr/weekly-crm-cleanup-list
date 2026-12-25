"""Files on this machine: written whole or not at all, and safe to open in a spreadsheet.

Partly from fix_deals.py, github.com/derrtaderr/funnel-leak-report.
"""
import contextlib
import csv
import hashlib
import json
import os
import re

from salesforce import Problem


class WrongFile(Problem):
    """A file that wasn't made by this tool."""


FORMULA = "=+@\uff1d\uff0b\uff0d\uff20-"  # what a formula can start with


def safe_cell(value):
    """A CSV cell a spreadsheet will show as text, never run as a formula.

    One that splits on ; or a tab takes no notice of our quotes, so what comes after those is made safe too. Doing it twice changes nothing.
    """
    text = re.sub(rf'([;\t\r\n])(?=[\s"]*[{FORMULA}])', r"\1'", "" if value is None else str(value))
    if text.strip()[:1] in tuple(FORMULA) and not re.fullmatch(r"[+-]?\d+(\.\d+)?", text):
        return "'" + text
    return text


def without_marks(text):
    """The text of a cell without the apostrophes that safe_cell put before a formula."""
    return re.sub(rf"'(?=[\s\"']*[{FORMULA}])", "", text)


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
    """Returns a digest of what was written. The mark utf-8-sig adds at the start is what makes Excel read accented names correctly."""
    rows = [[safe_cell(v) for v in row] for row in rows]
    save(path, "".join(",".join(map(quoted, row)) + "\r\n" for row in (header, *rows)), "utf-8-sig")
    return digest((None, dict(zip(header, row))) for row in rows)


def quoted(cell):
    """A cell in quotes if it holds anything a spreadsheet may split on."""
    return '"' + cell.replace('"', '""') + '"' if re.search('[",;\t\r\n]', cell) else cell


def read_csv(path, needs, hint):
    """The rows of a CSV file as (line number, row), checked for the columns we need."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        try:
            header = f.readline()
            if "\0" in header:  # UTF-16 without a mark at the start
                raise other_format(path)
            f.seek(0)
            reader = csv.DictReader(f, delimiter=max(",;\t", key=header.count))  # Excel uses ; in much of Europe
            missing = [c for c in needs if c not in (reader.fieldnames or [])]
            if missing:
                raise WrongFile(f"{path} has no {missing[0]} column. {hint}")
            return [(reader.line_num, row) for row in reader
                    if any((v if isinstance(v, str) else "".join(v or ())).strip() for v in row.values())]
        except csv.Error as e:
            raise Problem(f"{path} line {reader.line_num + 1} can't be read: {e}.") from None
        except UnicodeDecodeError:
            raise other_format(path) from None


def other_format(path):
    return Problem(f"{path} was saved in another text format. Save it again as CSV UTF-8.")


def digest(rows):
    """What is in the rows of a CSV file, however a spreadsheet wrote it. Columns with nothing in them don't count."""
    seen = [sorted([k or "", v if isinstance(v, str) else ",".join(v)] for k, v in row.items() if v) for _, row in rows]
    return hashlib.sha256(json.dumps(seen).encode()).hexdigest()


def ours(path, start):
    """Whether a text file isn't there yet, or starts the way this tool starts it, so it may be replaced."""
    if not os.path.exists(path):
        return True
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        return f.readline().startswith(start)
