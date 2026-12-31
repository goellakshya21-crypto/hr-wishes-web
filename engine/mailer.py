"""Who gets a wish on which day, and what the mail looks like."""
import calendar
import html
import json
import re
import zlib
from datetime import date, timedelta
from pathlib import Path
from string import Template

import card
import cleaning
import employees

BASE = Path(__file__).resolve().parent
HOME = BASE  # the employee list and the festivals are in here; app.use_folder changes it
TEXTS = HOME / "app_data" / "texts.json"  # the texts that were changed on the Templates page
IMAGE_TYPES = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg"}


# ---------- reading the data ----------

def parse_date(text):
    """Refuses a date that could be read two ways, because guessing would send the wish on the wrong day."""
    day_first, month_first, short = cleaning.date_options(text, date.today().year)
    if day_first and month_first and day_first != month_first:
        raise ValueError(f"{text!r} could be {cleaning.show(day_first)} or {cleaning.show(month_first)}, "
                         "please write it as YYYY-MM-DD")
    if short or not (day_first or month_first):
        raise ValueError(f"unrecognised date {text!r}, please write it as YYYY-MM-DD")
    return day_first or month_first


def read_csv(path):
    return employees.read(HOME / path)


def load_festivals(config):
    """Return {file: usable festivals}, and a list of problems to fix. One bad row must not stop everything."""
    files, problems = {}, []
    for path in {o["everyone_file"]: 0 for o in config["occasions"].values() if "everyone_file" in o}:
        files[path] = []
        try:
            rows = cleaning.tidy_dates(read_csv(path), ["date"])
        except FileNotFoundError:
            problems.append("The list of festivals is empty, so no festival wishes will go out")
            continue
        for row in rows:
            label = f"Festival {row.get('name') or row.get('date') or 'without a name'}"
            missing = [k for k in ("date", "name", "greeting", "message") if not row.get(k)]
            try:
                if missing:
                    raise ValueError(f"{' and '.join(missing)} missing")
                files[path].append(row | {"day": parse_date(row["date"])})
            except ValueError as error:
                problems.append(f"{label}: {error}, skipped")
    return files, problems


def load_texts(config, festivals=None):
    """Return {occasion, or "festival: name": its texts, each with a subject and a message}, and a list of problems.
    [name] and [years] are filled in for each person. TEXTS holds the ones that were changed on the Templates page."""
    texts, problems, festivals = {}, [], festivals or load_festivals(config)[0]
    for name, occasion in config["occasions"].items():
        if occasion.get("messages"):
            lines = (BASE / occasion["messages"]).read_text(encoding="utf-8").splitlines()
            subject = occasion.get("subject") or f"{occasion['greeting']}, [name]!"
            texts[name] = [{"subject": subject, "message": x.strip()} for x in lines if x.strip()]
        for row in festivals.get(occasion.get("everyone_file"), []):
            texts[f"{name}: {row['name']}"] = [{"subject": f"{row['greeting']}, [name]!", "message": row["message"]}]
    try:
        if TEXTS.exists():
            texts |= json.loads(TEXTS.read_text(encoding="utf-8"))
    except ValueError:
        problems.append("The changed templates cannot be read, so the standard ones are used")
    return texts, problems


def load_people(config):
    """Return active people with their parsed dates, and a list of problems to fix in the data."""
    people, problems, seen = [], [], set()
    columns = [o["date_column"] for o in config["occasions"].values() if o.get("date_column")]
    rows = read_csv(config["data_file"]) if (HOME / config["data_file"]).exists() else []
    for row in cleaning.tidy_dates(rows, columns):
        if row["active"].lower() != "yes":
            continue
        label = f"{row['employee_id']} {row['name']}"
        if not row["employee_id"] or row["employee_id"].lower() in seen:
            problems.append(f"{label}: missing or repeated employee_id, skipped")
            continue
        seen.add(row["employee_id"].lower())
        if "@" not in row["email"]:
            problems.append(f"{label}: missing or invalid email address, skipped")
            continue
        dates = {}
        for name, occasion in config["occasions"].items():
            column = occasion.get("date_column")
            if column:
                if not row.get(column):
                    continue  # without a date, that wish is not sent
                try:
                    dates[name] = parse_date(row[column])
                except ValueError as error:
                    problems.append(f"{label}: {column}: {error}")
        people.append({"info": row, "dates": dates})
    return people, problems


# ---------- who gets a wish on a given day ----------

def falls_on(original, day):
    month, dom = original.month, original.day
    if (month, dom) == (2, 29) and not calendar.isleap(day.year):
        dom = 28
    return (month, dom) == (day.month, day.day)


def nearest(original, day):
    """The birthday or anniversary closest to this day, so a wish that goes out early or late counts the right years."""
    around = (day + timedelta(days=n) for n in range(-183, 184))
    return min((d for d in around if falls_on(original, d)), key=lambda d: abs(d - day))


def title(name):
    """How an occasion is called on the pages."""
    return "Work anniversary" if name == "anniversary" else name[0].upper() + name[1:]


def make_wish(name, occasion, person, day, texts=(), **values):
    """Return None when it is the joining day itself (no completed year yet)."""
    if occasion.get("count_years"):
        years = day.year - person["dates"][name].year
        if years < 1:
            return None
        values["years_text"] = "1 year" if years == 1 else f"{years} years"
    values.setdefault("greeting", occasion.get("greeting", ""))
    return {"name": name, "occasion": occasion, "person": person, "day": day, "texts": texts, "values": values}


def load_occasions(config):
    festivals = load_festivals(config)[0]
    return festivals, load_texts(config, festivals)[0]


def wishes_on(day, people, config, loaded=None):
    """loaded: from load_occasions, to read the files only once when looking at many days."""
    wishes, (festivals, texts) = [], loaded or load_occasions(config)
    for name, occasion in config["occasions"].items():
        if "everyone_file" in occasion:
            for row in festivals[occasion["everyone_file"]]:
                if row["day"] == day:
                    festival = f"{name}: {row['name']}"
                    wishes += [
                        make_wish(festival, occasion, p, day, texts[festival], greeting=row["greeting"])
                        for p in people
                    ]
        else:
            wishes += [
                make_wish(name, occasion, p, day, texts.get(name, ()))
                for p in people
                if name in p["dates"] and falls_on(p["dates"][name], day)
            ]
    return [w for w in wishes if w]


# ---------- building emails ----------

def pick(options, seed, year):
    """Vary between people, and move on every year so nobody gets the same one twice in a row."""
    return options[(zlib.crc32(seed.encode()) + year) % len(options)]


def belated(subject):
    return subject if subject.lower().startswith("belated") else "Belated " + subject


def seed_and_year(wish):
    return f"{wish['person']['info']['employee_id']}{wish['name']}", wish["day"].year


def wish_text(wish):
    """The subject and message: those in the wish, or else the standard ones."""
    texts = {k: wish["values"][k] for k in ("subject", "message") if wish["values"].get(k)}
    if len(texts) < 2:
        seed, year = seed_and_year(wish)
        standard = pick(wish["texts"], f"message {seed}", year)
        texts = {k: fill_in(standard[k], wish) for k in ("subject", "message")} | texts
    return texts["subject"], texts["message"]


def fill_in(text, wish):
    return text.replace("[name]", wish["person"]["info"]["name"]).replace("[years]", wish["values"].get("years_text", "[years]"))


def build_email(wish, config):
    occasion, info = wish["occasion"], wish["person"]["info"]
    seed, year = seed_and_year(wish)
    subject, message = wish_text(wish)
    values = {**info, **wish["values"], "message": message, "sender_name": config["sender_name"]}

    inline = {}  # {its name in the mail: (file name, what is in it)}
    if occasion.get("card"):
        inline["banner"] = f"{occasion['greeting']}.jpg", card.with_name(occasion["card"], info["name"])
    elif occasion.get("image"):
        image = BASE / occasion["image"]
        if image.is_dir():
            image = pick(sorted(p for p in image.iterdir() if p.suffix.lower() in IMAGE_TYPES),
                         f"banner {seed}", year)
        inline["banner"] = image.name, image.read_bytes()

    safe = {k: html.escape(v) for k, v in values.items()}
    safe["message"] = safe["message"].replace("\n", "<br>")
    safe["banner"] = (
        f'<tr><td><img src="cid:banner" width="600" alt="{safe["greeting"]}" style="display:block;"></td></tr>'
        if "banner" in inline else ""
    )
    return {
        "to": info["email"],
        "subject": subject,
        "message": message,
        "html": Template((BASE / occasion["template"]).read_text(encoding="utf-8")).substitute(safe),
        "inline": inline,
    }
