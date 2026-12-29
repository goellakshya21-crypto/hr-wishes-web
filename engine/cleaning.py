"""Turns a messy Excel or CSV employee list into tidy rows, and flags whatever a person should look at.

Every row ends up as one of:
    ready      clean, or fixed in a way that cannot be wrong (spaces, capitals)
    check      we had to guess something, so a person must confirm it
    problem    something needed is missing or wrong
    duplicate  the same person again, left out
Nothing is saved here.
"""
import csv
import difflib
import io
import re
import statistics
import zipfile
from collections import Counter
from datetime import date, timedelta
from xml.etree import ElementTree

from employees import DataError, EMAIL, MIN_AGE

MAX_ROWS = 5000
FIELDS = ["employee_id", "name", "email", "department", "date_of_birth", "joining_date", "active"]
REQUIRED = {"name": "Name", "email": "Email"}
DATES = {"date_of_birth": "birthdays", "joining_date": "work anniversaries"}
TITLES = {
    "employee_id": ["employeeid", "empid", "id", "employeecode", "empcode", "code", "employeeno", "empno",
                    "employeenumber", "staffid", "staffno"],
    "name": ["name", "employeename", "fullname", "empname", "staffname", "nameofemployee", "nameoftheemployee"],
    "first_name": ["firstname", "givenname"],
    "last_name": ["lastname", "surname", "familyname"],
    "email": ["email", "emailid", "emailaddress", "mail", "mailid", "workemail", "officialemail",
              "officialemailid", "companyemail", "officeemail"],
    "department": ["department", "dept", "team", "departmentname", "function", "division"],
    "date_of_birth": ["dateofbirth", "dob", "birthday", "birthdate", "birthdt"],
    "joining_date": ["joiningdate", "dateofjoining", "doj", "joindate", "joined", "startdate", "hiredate", "dateofjoin",
                     "workanniversary", "workanniversarydate", "serviceanniversary"],
    "leaving_date": ["leavingdate", "dateofleaving", "dol", "exitdate", "dateofexit", "lastworkingday", "lastworkingdate",
                     "lwd", "relievingdate", "dateofrelieving", "resignationdate", "dateofresignation", "separationdate"],
    "active": ["active", "status", "employmentstatus", "employeestatus", "currentlyworking"],
}
EITHER = ("anniversary", "anniversarydate", "dateofanniversary")  # does not say which one
KNOWN = {title: field for field, titles in TITLES.items() for title in titles}
# Columns about someone else, or about a wedding: these must never be taken for the employee's email, birthday or joining date
OTHERS = re.compile("manager|supervisor|reporting|father|mother|parent|spouse|husband|wife|child|nominee|guardian|"
                    "emergency|reference|referred|employer|contractor|agency|vendor|wedd|wedi|marri|marra|mariage|^dom$")
NOT_BIRTHDAY = re.compile(OTHERS.pattern + "|anniversary")
NO_DATE = re.compile(r"[\W_]*|n\W?a\W?|nil|none|null|no|not? (applicable|available|given|known)", re.I)
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]


class ExcelDate(str):
    """A real date cell in Excel (as YYYY-MM-DD), not typed text."""


# ---------- reading files ----------

def read_file(name, data):
    """Returns [(sheet name, rows of text)]."""
    if data[:4] == b"PK\x03\x04":
        try:
            return read_xlsx(data)
        except (KeyError, zipfile.BadZipFile, ElementTree.ParseError, ValueError, IndexError):
            raise DataError(f"Could not read {name}. Open it in Excel, save it as .xlsx and try again.") from None
    if data[:4] == b"\xd0\xcf\x11\xe0":
        raise DataError("This is an old .xls file or has a password. In Excel, use Save As, choose .xlsx, and try again.")
    for encoding in ("utf-8-sig", "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "cp1252"):
        try:
            return [("", read_text(data.decode(encoding)))]
        except UnicodeDecodeError:
            continue
    raise DataError(f"Could not read {name}. Please use an Excel (.xlsx) or CSV file.")


def read_text(text):
    text = text.lstrip("\ufeff").strip("\r\n")
    if "\0" in text:
        raise DataError("Please use an Excel (.xlsx) or CSV file.")
    lines = text.splitlines()[:20]
    delimiter = max("\t,;", key=lambda d: sum(line.count(d) for line in lines))
    return list(csv.reader(io.StringIO(text), delimiter=delimiter))


def read_xlsx(data):
    def local(element):
        return element.tag.rsplit("}", 1)[-1]

    def children(element, name):
        return [e for e in element.iter() if local(e) == name]

    def text_of(element):  # skips the phonetic hints some files carry
        return "".join(t.text or "" for part in element if local(part) in ("t", "r")
                       for t in ([part] if local(part) == "t" else children(part, "t")))

    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > 100 * 1024 * 1024:
            raise DataError("This Excel file is too large.")
        names = set(z.namelist())
        load = lambda n: ElementTree.fromstring(z.read(n))
        shared = [text_of(si) for si in children(load("xl/sharedStrings.xml"), "si")] if "xl/sharedStrings.xml" in names else []

        date_styles = set()
        if "xl/styles.xml" in names:
            styles = load("xl/styles.xml")
            custom = {f.get("numFmtId"): f.get("formatCode", "") for f in children(styles, "numFmt")}
            for block in children(styles, "cellXfs"):
                for i, xf in enumerate(e for e in block if local(e) == "xf"):
                    number = xf.get("numFmtId", "0")
                    code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", custom.get(number, "")).lower()
                    if int(number) in (*range(14, 18), 22, *range(27, 37), *range(50, 59)) or re.search("[dy]", code):
                        date_styles.add(i)

        book = load("xl/workbook.xml")
        old_mac = any(p.get("date1904") in ("1", "true") for p in children(book, "workbookPr"))
        start = date(1904, 1, 1) if old_mac else date(1899, 12, 30)
        links = {r.get("Id"): r.get("Target") for r in children(load("xl/_rels/workbook.xml.rels"), "Relationship")}

        sheets = []
        for sheet in children(book, "sheet"):
            if sheet.get("state", "visible") != "visible":
                continue
            target = links[next(v for k, v in sheet.attrib.items() if k.endswith("}id"))]
            path = target.lstrip("/") if target.startswith("/") else "xl/" + target
            if path not in names:
                continue
            table = []
            for row in children(load(path), "row"):
                cells = []
                for cell in (c for c in row if local(c) == "c"):
                    letters = re.match(r"[A-Z]*", cell.get("r", "")).group()
                    column = 0
                    for letter in letters:
                        column = column * 26 + ord(letter) - 64
                    column = column - 1 if letters else len(cells)
                    if column > 200:
                        continue
                    cells += [""] * (column + 1 - len(cells))
                    kind = cell.get("t", "n")
                    value = next((v.text or "" for v in cell if local(v) == "v"), "")
                    if kind == "s" and value:
                        value = shared[int(value)]
                    elif kind == "inlineStr":
                        value = "".join(text_of(i) for i in cell if local(i) == "is")
                    elif kind == "e":
                        value = ""
                    elif kind == "d":
                        value = ExcelDate(value[:10])
                    elif kind == "n" and value:
                        number = float(value)
                        if int(cell.get("s", 0)) in date_styles and 1 <= number < 100000:
                            value = ExcelDate(start + timedelta(days=int(number)))
                        elif number.is_integer():
                            value = str(int(number))
                    cells[column] = value
                # Excel leaves out empty rows, so keep the numbering the user sees
                number = int(row.get("r", len(table) + 1))
                if number > 50000:
                    break
                table += [[] for _ in range(number - 1 - len(table))]
                table.append(cells)
            sheets.append((sheet.get("name", ""), table))
    return sheets


# ---------- understanding dates ----------

def make_date(year, month, day):
    try:
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def date_options(text, newest_year):
    """Returns (as day-first, as month-first, whether the year had only two digits). They are equal if there is no doubt."""
    text = text.strip()
    if isinstance(text, ExcelDate) or re.fullmatch(r"\d{4}-\d\d-\d\d", text):
        found = make_date(*text.split("-"))
        return found, found, False
    text = re.sub(r"[ T]\d{1,2}:\d\d(:\d\d)?(\.\d+)?( ?[AaPp][Mm])?$", "", text)
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text, flags=re.I)
    text = re.sub(r"^(mon|tues?|wed(nes)?|thu(rs)?|fri|sat(ur)?|sun)(day)?[ ,]+", "", text, flags=re.I)
    if re.fullmatch(r"\d{5}", text) and 7000 <= int(text) <= 60000:  # Excel's own day number
        found = date(1899, 12, 30) + timedelta(days=int(text))
        return found, found, False
    if re.fullmatch(r"\d{8}", text):
        if text[:2] in ("19", "20") and make_date(text[:4], text[4:6], text[6:]):
            found = make_date(text[:4], text[4:6], text[6:])
            return found, found, False
        return make_date(text[4:], text[2:4], text[:2]), make_date(text[4:], text[:2], text[2:4]), False
    parts = re.findall(r"\d+|[A-Za-z]+", text)
    if len(parts) != 3 or not re.fullmatch(r"[\w\s\-/.,']+", text):
        return None, None, False
    words = [p for p in parts if p.isalpha()]
    if len(words) == 1:
        word = words[0].lower()
        month = next((i for i, m in enumerate(MONTHS, 1) if len(word) >= 3 and (m.startswith(word) or word == "sept" and i == 9)), None)
        numbers = [p for p in parts if p.isdigit()]
        if not month or parts[2].isalpha():
            return None, None, False
        if len(numbers[0]) == 4:
            numbers.reverse()
        year, short = full_year(numbers[1], newest_year)
        found = make_date(year, month, numbers[0]) if year else None
        return found, found, short
    if words:
        return None, None, False
    if len(parts[0]) == 4:
        found = make_date(*parts)
        return found, found, False
    year, short = full_year(parts[2], newest_year)
    if not year or len(parts[0]) > 2 or len(parts[1]) > 2:
        return None, None, False
    return make_date(year, parts[1], parts[0]), make_date(year, parts[0], parts[1]), short


def full_year(text, newest_year):
    if len(text) == 4:
        return int(text), False
    if len(text) == 2:
        year = 2000 + int(text)
        return (year if year <= newest_year else year - 100), True
    return None, False


def tidy_dates(rows, columns=DATES):
    """Write dates as YYYY-MM-DD. Saving in Excel turns them into 5/6/1994, which can be read two ways:
    the other dates in the file decide, and if they do not settle it the text is left as it was."""
    read = {v: date_options(v, date.today().year) for r in rows for c in columns for v in [r.get(c, "")] if v}
    orders = {"day" if d else "month" for d, m, _ in read.values() if bool(d) != bool(m)}
    order = orders.pop() if len(orders) == 1 else None

    def tidy(text):
        day_first, month_first, short = read[text]
        if short or (day_first and month_first and day_first != month_first and not order):
            return text
        found = (month_first if order == "month" else day_first) or day_first or month_first
        return found.isoformat() if found else text

    return [r | {c: tidy(r[c]) for c in columns if r.get(c)} for r in rows]


def newest(field):
    return date.today().year - (15 if field == "date_of_birth" else 0)


def is_date(text):
    return not text.isdigit() and any(date_options(text, date.today().year)[:2])


def is_email(text):
    return bool(re.fullmatch(EMAIL, tidy_email(text)))


# ---------- finding the title row and the columns ----------

def normal(title):
    return re.sub(r"[^a-z]", "", str(title).lower())


def plain(title):
    """Without a note in brackets, as in "DOB (DD/MM/YYYY)"."""
    return normal(re.sub(r"[(\[].*?[)\]]", "", str(title))) or normal(title)


def field_for(title):
    if OTHERS.search(normal(title)):
        return None
    title = plain(title)
    if title in KNOWN:
        return KNOWN[title]
    close = difflib.get_close_matches(title, KNOWN, 1, 0.86) if len(title) >= 5 else []
    return KNOWN[close[0]] if close else None


def title_row(table):
    """Index of the row with the column titles, and how many titles were recognised."""
    scores = [(len({field_for(c) for c in row} - {None}), -i) for i, row in enumerate(table[:20])]
    score, index = max(scores, default=(0, 0))
    return -index, score


def share(values, test):
    values = [v for v in values if v]
    return sum(map(test, values)) / len(values) if values else 0


def middle_year(values, field):
    years = [d.year for v in values for d in [next(filter(None, date_options(v, newest(field))[:2]), None)] if d]
    return statistics.median(years) if years else None


def find_columns(titles, body):
    """Returns ({field: column}, fields we guessed, {field: columns it could also be}).
    Uses the titles, then checks them against the contents."""
    width = max([len(titles), *map(len, body)], default=0)
    columns = [[r[i].strip() if i < len(r) else "" for r in body] for i in range(width)]
    found, guessed, unsure, same = {}, set(), {}, {}
    for i, title in enumerate(titles):
        if field := field_for(title):
            same.setdefault(field, []).append(i)
    for field, options in same.items():
        options = [i for i in options if plain(titles[i]) in KNOWN] or options  # an exact title before one that is close
        # If a title is there twice, the column that repeats itself is about someone else
        found[field] = max(options, key=lambda i: len(set(columns[i]))) if field in ("name", "email") else options[0]
    for i, title in enumerate(titles):
        if plain(title) in EITHER and "joining_date" not in found:
            found["joining_date"] = i
            guessed.add("joining_date")
    others = {i for i, title in enumerate(titles) if NOT_BIRTHDAY.search(normal(title))}

    def use(field, column):
        """Give a column to a field; a field that had it gets the old column in exchange."""
        other = next((f for f, c in found.items() if c == column), None)
        before = found.get(field)
        found[field] = column
        guessed.add(field)
        if other:
            guessed.add(other)
            if before is None:
                del found[other]
            else:
                found[other] = before

    for field, test in (("email", is_email), ("date_of_birth", is_date)):
        if field in found and share(columns[found[field]], test) >= 0.3:
            continue
        taken = {found[f] for f in (*DATES, "leaving_date") if f in found} if field == "date_of_birth" else set()
        options = [i for i in range(width) if i not in taken | others and share(columns[i], test) >= 0.6]
        if field == "date_of_birth":
            options = [i for i in options if (middle_year(columns[i], field) or 9999) <= newest(field)]
            options.sort(key=lambda i: middle_year(columns[i], field))
        if options:
            use(field, options[0])
            unsure[field] = options[1:]
    if not any(titles):
        options = [i for i in range(width) if i not in found.values() and share(columns[i], is_date) >= 0.6]
        if options:
            use("joining_date", options[0])
    if "name" not in found and not {"first_name", "last_name"} & found.keys():
        options = [
            i for i in range(width) if i not in {*found.values(), *others}
            and share(columns[i], lambda v: bool(re.fullmatch(r"[^\W\d_]+([ .'-]+[^\W\d_]*)+", v))) >= 0.6
        ]
        if options:
            use("name", max(options, key=lambda i: len(set(columns[i]))))
    if "date_of_birth" in found and "joining_date" in found:
        born, joined = (middle_year(columns[found[f]], f) for f in ("date_of_birth", "joining_date"))
        if born and joined and born > joined:
            use("date_of_birth", found["joining_date"])
    return found, guessed, {f: [i for i in options if i not in found.values()] for f, options in unsure.items()}


# ---------- tidying single values ----------

def spaces(text):
    return " ".join(re.sub(r"[\u200b-\u200f\ufeff]", "", str(text)).split())


def typed_in_capitals(word):
    """RAVI and RAM are names in capitals; KR and APJ are initials and stay as they are."""
    letters = re.sub(r"[\W\d_]", "", word)
    return word.isupper() and (len(letters) > 3 or letters in ("OM", "JO", "ED", "AL", "DR", "MD")
                               or bool(re.fullmatch(r"[A-Z]([AEIOUY][A-Z]|[A-Z][AEIOUY])", letters)))


def tidy_name(text):
    text = re.sub(r"^(mr|mrs|ms|miss|shri|smt)\b\.? *", "", spaces(text), flags=re.I).strip(" ,.;")
    if re.fullmatch(r"[^,]+, *[^,]+", text):
        last, first = text.split(",")
        text = f"{first.strip()} {last.strip()}"
    words = text.split()
    proper = any(w[:1].isupper() and not w.isupper() for w in words)  # then small words like "de" are left alone
    capital = lambda w: re.sub(r"[^\W\d_]+", lambda m: m[0][0].upper() + m[0][1:].lower(), w)
    text = " ".join(capital(w) if typed_in_capitals(w) or w.islower() and not proper else w for w in words)
    return text


def tidy_email(text):
    text = spaces(text).lower()
    text = re.sub(r"^mailto:", "", text)
    inside = re.search(r"<([^<>]+@[^<>]+)>", text)
    text = inside[1] if inside else text
    text = re.sub(r"\s*[\[(]\s*at\s*[\])]\s*", "@", text)
    text = re.sub(r"\s*[\[(]\s*dot\s*[\])]\s*", ".", text)
    return re.sub(r"\s", "", text).strip(".,;:'\"<>").replace(",com", ".com")


def tidy_active(text):
    """Returns yes, no, blank, or None if we do not understand it."""
    typed = text.strip()
    if typed in ("1", "0"):
        return "yes" if typed == "1" else "no"
    text = normal(text)
    if not text:
        return None if any(c.isalnum() for c in typed) else ""
    if text in ("yes", "y", "true", "active", "working", "current", "confirmed", "probation", "onroll", "permanent"):
        return "yes"
    if text in ("no", "n", "false", "inactive", "left", "resigned", "terminated", "retired", "exited", "notactive", "notworking"):
        return "no"
    return None


def alike(one, two):
    """Could be the same person: a typing mistake, the words in another order, or an initial instead of a name."""
    one, two = sorted((sorted(re.findall(r"[^\W\d_]+", n.lower())) for n in (one, two)), key=len)
    if not one:
        return False
    if difflib.SequenceMatcher(None, " ".join(one), " ".join(two)).ratio() >= 0.85:
        return True
    fits = lambda short, long: short == long or len(short) == 1 and long.startswith(short)
    return bool(set(one) & set(two)) and all(any(fits(a, b) or fits(b, a) for b in two) for a in one)


def misspelled(departments, old):
    """{department: the one it was probably meant to be}, for a rare spelling that is close to a common one."""
    counts = {d: sum(versions.values()) for d, versions in departments.items()}
    known = {d.lower() for d in old if d}
    found = {}
    for name in counts if len(counts) <= 300 else ():
        if name in known or len(name) < 5 or re.search(r"\d", name):
            continue
        better = [d for d in known | {d for d in counts if counts[d] > counts[name]} if len(d.split()) == len(name.split())
                  and all(a == b or min(len(a), len(b)) >= 4 for a, b in zip(d.split(), name.split()))]
        close = difflib.get_close_matches(name, sorted(better), 1, 0.85)
        if close:
            found[name] = close[0]
    return found


def letter(column):
    """The name Excel gives this column: 0 is A, 26 is AA."""
    return (letter(column // 26 - 1) if column > 25 else "") + chr(65 + column % 26)


def show(day):
    return f"{day.day} {day:%b %Y}"


# ---------- the whole cleaning step ----------

def review(sheets, existing, order="auto", replace=False, chosen=None, domains=()):
    """domains: the company's own email domains, so that typing mistakes in them are noticed."""
    sheets = [(n, [[spaces(c) if not isinstance(c, ExcelDate) else c for c in r] for r in t]) for n, t in sheets]
    sheets = [(n, t) for n, t in sheets if any(any(r) for r in t)]
    if not sheets:
        raise DataError("There is no data in this file.")
    name, table = max(sheets, key=lambda s: (title_row(s[1])[1], len(s[1])))
    notes = []
    if len(sheets) > 1:
        notes.append(f'Used the sheet "{name}". Not read: ' + ", ".join(n for n, _ in sheets if n != name) + ".")

    head, score = title_row(table)
    if score < 2:
        head = next(i for i, r in enumerate(table) if any(r))
        if any(is_email(c) or is_date(c) for c in table[head]):  # no titles at all
            head -= 1
            notes.append("There is no row with column titles, so the columns were guessed.")
    titles = table[head] if head >= 0 else []
    rows = [(i + 1, r) for i, r in enumerate(table) if i > head and any(r)]
    rows = [(n, r) for n, r in rows if len({field_for(c) for c in r} - {None}) < 3]  # titles repeated on each page
    if len(rows) > MAX_ROWS:
        raise DataError(f"This file has {len(rows)} rows. The most that can be imported at once is {MAX_ROWS}.")

    body = [r for _, r in rows]
    if chosen is None:
        columns, guessed, unsure = find_columns(titles, body)
    else:
        columns, guessed, unsure = {f: int(c) for f, c in chosen.items() if f in TITLES}, set(), {}
    width = max([len(titles), *map(len, body)], default=0)
    by_column = {c: f for f, c in columns.items()}
    repeated = {t for t, n in Counter(titles).items() if n > 1}

    def title_of(i):
        title = titles[i] if i < len(titles) else ""
        return f"{title} (column {letter(i)})" if title in repeated and title else title or f"Column {letter(i)}"

    result = {
        "notes": notes,
        "columns": [{
            "index": i, "title": title_of(i),
            "sample": next((r[i] for r in body if i < len(r) and r[i]), ""),
            "field": by_column.get(i, ""), "guessed": by_column.get(i) in guessed,
        } for i in range(width) if (i < len(titles) and titles[i]) or any(i < len(r) and r[i] for r in body)],
        "rows": [], "missing": [], "ask_order": False,
    }
    for i, title in enumerate(titles):
        field = field_for(title)
        if chosen is None and field in columns and i not in by_column and columns[field] < len(titles):
            notes.append(f'"{title_of(i)}" was not used, because "{title_of(columns[field])}" is already used as '
                         f"{FIELD_NAMES[field]}. You can change this under \"Which column is which\".")
    for field, options in unsure.items():
        if options:
            notes.append(f'More than one column could be the {FIELD_NAMES[field].lower()}. "{title_of(columns[field])}" was used, '
                         f'not {", ".join(chr(34) + title_of(i) + chr(34) for i in options)}. Please check this under "Which column is which".')
    has_name = "name" in columns or "first_name" in columns
    result["missing"] = [t for f, t in REQUIRED.items() if f not in columns and not (f == "name" and has_name)]
    if result["missing"]:
        return result
    if "joining_date" in guessed and columns["joining_date"] < len(titles) and plain(titles[columns["joining_date"]]) in EITHER:
        notes.append(f'"{title_of(columns["joining_date"])}" was taken as the joining date, for work anniversaries. '
                     'If that is wrong, change it under "Which column is which".')
    if absent := [what for f, what in DATES.items() if f not in columns]:
        notes.append(f"There is no column for {' or '.join(absent)}. People without such a date do not get that mail.")

    cell = lambda r, f: r[columns[f]] if f in columns and columns[f] < len(r) else ""

    # Work out from the whole file whether 05/06 is 5 June or 6 May
    evidence, risky = Counter(), set()
    for f in DATES:
        typed_day_first = False
        for r in body:
            value = cell(r, f)
            day_first, month_first, _ = date_options(value, newest(f))
            if not isinstance(value, ExcelDate) and bool(day_first) != bool(month_first):
                evidence["day" if day_first else "month"] += 1
                typed_day_first |= bool(day_first)
        # Excel set to month-first turns 05/06 into a wrong real date, but leaves 22/12 as text
        if typed_day_first and any(isinstance(cell(r, f), ExcelDate) for r in body):
            risky.add(f)
    known_order = order if order in ("day", "month") else next(iter(evidence)) if len(evidence) == 1 else None
    if order == "auto" and known_order:
        notes.append(f"Dates are written {known_order} first (worked out from the other dates in the file).")

    existing = [] if replace else existing
    old_ids = {p["employee_id"].lower(): p for p in existing}
    old_emails = {p["email"].lower(): p for p in existing}
    old_departments = Counter(p.get("department", "") for p in existing)
    departments = {}
    for r in body:
        value = cell(r, "department")
        if value and not is_email(value) and not is_date(value):
            departments.setdefault(value.lower(), Counter())[value] += 1
    meant = misspelled(departments, old_departments)
    seen_email, seen_id, seen_born, old_born = {}, {}, {}, {}
    for p in existing:
        old_born.setdefault(p["date_of_birth"], []).append(p)

    for number, r in rows:
        raw = {f: cell(r, f) for f in FIELDS}
        raw |= {f: "" for f in DATES if NO_DATE.fullmatch(raw[f])}  # such as "-" or "NA"
        if not raw["name"]:
            raw["name"] = spaces(f"{cell(r, 'first_name')} {cell(r, 'last_name')}")
        filled = [v for v in raw.values() if v]
        if len(filled) <= 1 and not any(is_email(v) for v in filled) or re.match(r"(grand )?total\b", " ".join(filled), re.I):
            if filled:
                notes.append(f'Row {number} was ignored because it is not a person: "{" ".join(filled)[:60]}"')
            continue
        fixed, check, wrong = [], [], []

        # Values sitting in the wrong column: swap them back
        for field, test in (("email", is_email), ("date_of_birth", is_date), ("joining_date", is_date)):
            if test(raw[field]) or (field == "joining_date" and not raw[field]):
                continue
            for other in ("name", "email", "department", "employee_id", "active"):
                if other != field and test(raw[other]) and not (other == "email" and is_email(raw[other])):
                    raw[field], raw[other] = raw[other], raw[field]
                    check.append(f"{FIELD_NAMES[field]} was in the {FIELD_NAMES[other].lower()} column")
                    break

        person = {"employee_id": re.sub(r"\s", "", raw["employee_id"])}
        person["name"], person["email"] = tidy_name(raw["name"]), tidy_email(raw["email"])
        if not person["name"]:
            wrong.append("Name is missing")
        elif re.search(r"[\d@]", person["name"]):
            check.append("The name has numbers or symbols in it")
        elif person["name"] != raw["name"]:
            fixed.append(f'name was "{raw["name"]}"')
        if not person["email"]:
            wrong.append("Email is missing")
        elif not re.fullmatch(EMAIL, person["email"]):
            wrong.append("Email is not valid")
        elif person["email"] != raw["email"].lower():
            fixed.append(f'email was "{raw["email"]}"')
        domain = person["email"].rsplit("@", 1)[-1]
        known = [*domains, *COMMON_DOMAINS]
        likely = difflib.get_close_matches(domain, known, 1, 0.8)
        if likely and domain not in known:
            check.append(f'Email ends in "{domain}". Should it be "{likely[0]}"?')

        department = raw["department"]
        if department:
            versions = departments.get(department.lower(), Counter([department]))
            same = [d for d in old_departments if d.lower() == department.lower()]
            best = same[0] if same else max(versions, key=lambda v: (versions[v], not v.islower(), not v.isupper()))
            if best.islower():
                best = best.upper() if len(best) <= 3 else best.title()
            if best != department:
                fixed.append(f'department was "{department}"')
            department = best
            if other := meant.get(raw["department"].lower()):
                other = next((d for d in old_departments if d.lower() == other), None) or departments[other].most_common(1)[0][0]
                check.append(f'Department "{best}" looks like "{other}". Is it the same one?')
        person["department"] = department

        days = {}
        for field in DATES:
            title = FIELD_NAMES[field]
            person[field], value = "", raw[field]
            if not value:
                continue  # that wish is not sent
            day_first, month_first, short = date_options(value, newest(field))
            day = (month_first if known_order == "month" else day_first) or day_first or month_first
            if not day:
                check.append(f'{title}: cannot understand "{value}". Fill it in, or leave it empty for no mail')
                continue
            if day_first and month_first and day_first != month_first and not known_order:
                result["ask_order"] = True
                check.append(f'{title} "{value}" could be {show(day_first)} or {show(month_first)}')
            elif isinstance(value, ExcelDate) and field in risky and day.day <= 12 and day.day != day.month:
                check.append(f"{title}: Excel may have swapped day and month. Is {show(day)} right, "
                             f"or {show(date(day.year, day.day, day.month))}?")
            elif short:
                check.append(f'{title} "{value}" has a short year. Is it {show(day)}?')
            elif not isinstance(value, ExcelDate) and value != day.isoformat():
                fixed.append(f'{title.lower()} was "{value}"')
            days[field] = day
        if "date_of_birth" in days and "joining_date" in days and \
                (days["date_of_birth"] - days["joining_date"]).days > 14 * 365:
            days |= {"date_of_birth": days["joining_date"], "joining_date": days["date_of_birth"]}
            check.append("Birthday and joining date looked swapped, so they were switched")
        for field, day in days.items():
            person[field] = day.isoformat()
        born, today = days.get("date_of_birth"), date.today()
        if born:
            age = (today - born).days / 365.25
            if born > today or born.year < 1920:
                wrong.append(f"Birthday {show(born)} is not possible")
            elif age < MIN_AGE:
                wrong.append(f"Birthday {show(born)} makes this person {int(age)} years old")
            elif not 16 <= age <= 80:
                check.append(f"Birthday {show(born)} makes this person {int(age)} years old")
        joined = days.get("joining_date")
        if joined and joined > today:
            wrong.append(f"Joining date {show(joined)} is in the future")
        elif joined and born and born < today and (joined - born).days < 14 * 365.25:
            check.append("Joined before the age of 14")

        status = person["active"] = tidy_active(raw["active"])
        if status is None:
            person["active"] = "yes"
            check.append(f'Status "{raw["active"]}" is not clear. Is this person still working here?')
        left = cell(r, "leaving_date")
        if re.search(r"\d", left):  # not "-" or "NA"
            day_first, month_first, _ = date_options(left, today.year + 1)
            last = (month_first if known_order == "month" else day_first) or day_first or month_first
            if not last:
                check.append(f'Leaving date: cannot understand "{left}"')
            elif last >= today:
                check.append(f"Leaves on {show(last)}. Remember to mark this person as left after that")
            else:
                person["active"] = "no"
                if status == "yes":
                    check.append(f"Left on {show(last)}, but the status says still working here")
                else:
                    fixed.append(f"left on {show(last)}")
        if person["employee_id"] and not re.fullmatch(r"[\w-]{1,30}", person["employee_id"]):
            wrong.append("Employee ID may only have letters, numbers, - and _")

        # The same person twice in the file
        email, code = person["email"], person["employee_id"].lower()
        twin = seen_email.get(email) if email else None
        duplicate = bool(twin) and twin[1]["name"].lower() == person["name"].lower() and \
            person["date_of_birth"] in ("", twin[1]["date_of_birth"]) and code in ("", twin[1]["employee_id"].lower())
        if not duplicate:
            if twin:
                wrong.append(f"Same email as row {twin[0]} ({twin[1]['name']})")
            if code and code in seen_id:
                wrong.append(f"Same employee ID as row {seen_id[code][0]} ({seen_id[code][1]['name']})")
            if person["date_of_birth"]:
                same_day = seen_born.setdefault(person["date_of_birth"], [])
                other = next(((n, name) for n, name in same_day if alike(name, person["name"])), None)
                if other and not twin:
                    check.append(f"Same birthday and nearly the same name as row {other[0]} ({other[1]}). Is it the same person?"
                                 if other[1].lower() != person["name"].lower() else f"Same name and birthday as row {other[0]}")
                same_day.append((number, person["name"]))
            if email:
                seen_email.setdefault(email, (number, person))
            if code:
                seen_id.setdefault(code, (number, person))

        # People already in the list
        by_id, by_email = old_ids.get(code) if code else None, old_emails.get(email)
        if by_id and by_id["name"].lower() != person["name"].lower():
            check.append(f"ID {person['employee_id']} is {by_id['name']} in the current list and would be overwritten")
        if by_email and by_id is not by_email and (by_id or code):
            wrong.append(f"This email belongs to {by_email['name']} ({by_email['employee_id']}) in the current list")
        if not by_id and not by_email and not duplicate:
            other = next((p for p in old_born.get(person["date_of_birth"], []) if alike(p["name"], person["name"])), None)
            if other:
                check.append(f"{other['name']} ({other['employee_id']}) in the current list has the same birthday but another email. "
                             f"If this is the same person, fill in {other['employee_id']} as the employee ID, or they will be in the list twice")

        status = "duplicate" if duplicate else "problem" if wrong else "check" if check else "ready"
        result["rows"].append({
            "row": number, "status": status, "action": "Update" if by_id or by_email else "New",
            "person": person, "issues": [f"Same person as row {twin[0]}, left out"] if duplicate else wrong + check,
            "fixed": fixed,
        })
    if not result["rows"]:
        raise DataError("No employees were found in this file.")
    return result


FIELD_NAMES = {
    "employee_id": "Employee ID", "name": "Name", "email": "Email", "department": "Department",
    "date_of_birth": "Birthday", "joining_date": "Joining date", "active": "Status",
    "first_name": "First name", "last_name": "Last name", "leaving_date": "Leaving date",
}
COMMON_DOMAINS = ["gmail.com", "yahoo.com", "yahoo.co.in", "ymail.com", "outlook.com", "hotmail.com", "rediffmail.com",
                  "icloud.com"]
