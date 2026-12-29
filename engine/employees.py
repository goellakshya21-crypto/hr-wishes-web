"""Adding, importing and changing the employee list. A backup is kept before every change."""
import csv
import io
import re
import shutil
import time
from datetime import date, datetime

FIELDS = ["employee_id", "name", "email", "department", "date_of_birth", "joining_date", "active"]
KEEP_BACKUPS = 30
MIN_AGE = 14
EMAIL = r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+"


class DataError(Exception):
    """A problem to show to the user."""


def read(path):
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", "replace")  # Excel's plain "CSV" format
    rows = csv.DictReader(io.StringIO(text, newline=""))
    rows = [{k: (v or "").strip() for k, v in row.items() if k} for row in rows]
    return [row for row in rows if any(row.values())]  # Excel can leave empty rows at the end


def replace(temp, path):
    """OneDrive and virus scanners can hold a file for a moment, so try a few times before giving up."""
    for wait in (0.1, 0.2, 0.4, 0.8, 0):
        try:
            temp.replace(path)
            return
        except PermissionError:
            time.sleep(wait)
    raise DataError(f"{path.name} is open in another program, such as Excel. Close it there and try again.")


def write(path, rows, backups):
    backups.mkdir(parents=True, exist_ok=True)
    extra = [k for k in dict.fromkeys(k for r in rows for k in r) if k not in FIELDS]
    temp = path.with_suffix(".tmp")
    with temp.open("w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig opens correctly in Excel
        writer = csv.DictWriter(f, FIELDS + extra, restval="")
        writer.writeheader()
        writer.writerows(rows)
    backup = backups / f"employees_{datetime.now():%Y%m%d_%H%M%S_%f}.csv"
    if path.exists():
        shutil.copyfile(path, backup)
    try:
        replace(temp, path)
    except DataError:
        backup.unlink(missing_ok=True)  # nothing changed, so there is nothing to undo
        raise
    for old in sorted(backups.glob("employees_*.csv"))[:-KEEP_BACKUPS]:
        old.unlink()


def undo(path, backups):
    saved = sorted(backups.glob("employees_*.csv"))
    if not saved:
        raise DataError("There is nothing to undo.")
    replace(saved[-1], path)


def read_date(text):
    try:
        found = date.fromisoformat(text)
    except ValueError:
        raise DataError(f"cannot read the date {text!r}") from None
    if not date(1920, 1, 1) <= found <= date.today():
        raise DataError(f"the date {text} is not possible")
    return found.isoformat()


def clean(row):
    """Check one person. Returns the tidy row, or raises DataError with everything that is wrong."""
    row = {k: " ".join(str(row.get(k) or "").split()) for k in FIELDS}
    wrong = []
    if not row["name"]:
        wrong.append("name is missing")
    if not re.fullmatch(EMAIL, row["email"]):
        wrong.append("email is missing or not valid")
    if row["employee_id"] and not re.fullmatch(r"[\w-]{1,30}", row["employee_id"]):
        wrong.append("employee ID may only have letters, numbers, - and _")
    for column, title in (("date_of_birth", "birthday"), ("joining_date", "joining date")):
        if row[column]:  # without a date, that wish is not sent
            try:
                row[column] = read_date(row[column])
                age = (date.today() - date.fromisoformat(row[column])).days / 365.25
                if column == "date_of_birth" and age < MIN_AGE:
                    wrong.append(f"birthday: this person would be {int(age)} years old")
            except DataError as error:
                wrong.append(f"{title}: {error}")
    row["active"] = "no" if row["active"].lower() in ("no", "n", "false", "0", "inactive", "left") else "yes"
    if wrong:
        raise DataError("; ".join(wrong))
    return row


def next_id(rows):
    used = {r["employee_id"].lower() for r in rows}
    return next(f"E{n:03d}" for n in range(1, 100000) if f"e{n:03d}" not in used)


def save_one(rows, person, index=None):
    """Add a person, or change the one at this position in the list. Returns the new list."""
    person = clean(person)
    others = [r for i, r in enumerate(rows) if i != index]
    person["employee_id"] = person["employee_id"] or next_id(others)
    for other in others:
        if other["employee_id"].lower() == person["employee_id"].lower():
            raise DataError(f"Employee ID {person['employee_id']} already belongs to {other['name']}.")
        if other["email"].lower() == person["email"].lower():
            raise DataError(f"{person['email']} already belongs to {other['name']}.")
    if index is None:
        return [*rows, person]
    return [r | person if i == index else r for i, r in enumerate(rows)]


def merge(rows, incoming, replace):
    """Add checked people to the list. Returns (new list, problems); matches existing people by ID, then by email."""
    result = [] if replace else [dict(r) for r in rows]
    problems, seen = [], set()
    # People with an ID go first, so an automatic ID never takes one that is in the file
    for item in sorted(incoming, key=lambda i: not i["person"].get("employee_id")):
        raw = item["person"]
        try:
            person = clean(raw)
            by_id = [r for r in result if person["employee_id"] and r["employee_id"].lower() == person["employee_id"].lower()]
            by_email = [r for r in result if r["email"].lower() == person["email"].lower()]
            match = (by_id or by_email or [None])[0]
            if by_email and by_email[0] is not match:
                raise DataError(f"{person['email']} already belongs to {by_email[0]['name']}")
            if match is not None and id(match) in seen:
                raise DataError("same employee ID or email as another row")
            if match is None:
                person["employee_id"] = person["employee_id"] or next_id(result)
                match = person
                result.append(match)
            else:
                # Blank cells keep what was there before
                match.update({k: v for k, v in person.items() if str(raw.get(k) or "").strip()})
            seen.add(id(match))
        except DataError as error:
            problems.append(f"Row {item['row']} ({raw.get('name') or 'no name'}): {error}")
    return result, problems
