"""What HR Wishes does: decide who gets which mail and when, send it, and answer the website.

It works on files in one folder. Online, cloud.py puts the files from the database in that folder before each run and saves
every change at once. In test mode every mail goes to the test address; see is_live.
"""
import base64
import csv
import hashlib
import json
import re
import time
import traceback
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import cleaning
import database
import employees
import mailer
import microsoft

DATA = mailer.HOME / "app_data"
PLACE = ""  # the address of the database: sending to the employees is switched on for one place only
SITE = None  # the database, for the mails that are waiting there
SAVED = lambda: None  # called after every change to a file
FETCH_BACKUP = lambda: None  # gets the last backup of the employee list
UNTIL = None  # when this run has to stop sending; the next one goes on
PAUSE = timedelta(minutes=5)  # before an automatic wish that is already due, and between two tries
TRIES = 5
MAX_CC = 490  # Microsoft 365 takes at most 500 addresses in one mail
MAX_CC_TO = 10  # people a mail with a CC can go to, because everyone in CC gets a copy of each one
KEEP = timedelta(days=60)  # what was done longer ago moves to the history
KEEP_SENT = timedelta(days=3)  # for mails from New mail that have gone out; the website has its own list of them
UNSURE = "It is not certain that this was sent. Check Sent Items of the mailbox before sending it again."


class UserError(employees.DataError):
    """A problem to show on the page."""


class Unsure(UserError):
    """It may or may not have been sent, so only a person can decide to send it again."""


class Hopeless(UserError):
    """Trying again later cannot help."""


class LeftOut(UserError):
    """This person cannot get this mail; the others still do."""


class Later(Exception):
    """Certainly not sent, and nothing is wrong with the mail. It stays scheduled for the next run."""


# ---------- saved state ----------

def use_folder(folder):
    global DATA
    mailer.HOME, DATA = folder, folder / "app_data"
    mailer.TEXTS = DATA / "texts.json"


def state_path(name):
    return DATA / f"{name}.json"


def load_state(name, default):
    path = state_path(name)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save_state(name, value):
    write_file(state_path(name), json.dumps(value, indent=1))


def write_file(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(text, encoding="utf-8")
    employees.replace(temp, path)
    SAVED()


def load_config():
    """config.json, with what was filled in on the Settings page."""
    return json.loads((mailer.BASE / "config.json").read_text(encoding="utf-8")) | load_state("settings", {})


def load():
    config = load_config()
    people, problems = mailer.load_people(config)
    return config, people, problems


def now():
    return datetime.now().isoformat(timespec="minutes")


def soon():
    return (datetime.now() + PAUSE).isoformat(timespec="minutes")


# ---------- test mode or the real employees ----------

MADE_UP = re.compile(r"(^|\.)(example(\.(com|net|org))?|test|invalid|localhost)$", re.I)  # these can never be real


def made_up(address):
    return bool(MADE_UP.search(address.strip().rpartition("@")[2]))


def is_live():
    """Whether emails go to the employees themselves. A copy of the data somewhere else is in test mode."""
    try:
        live = load_state("live", {})
        return live.get("on") is True and live.get("where") == PLACE
    except (ValueError, AttributeError):
        raise UserError("It is not clear whether mails go to the test address or to the employees, so nothing is sent.") from None


def main_mailbox():
    """Whose mailbox the automatic wishes go out from: the first one that was connected, until someone chooses another on Settings."""
    auto = auto_settings()
    if not auto.get("from"):
        first = next((who for who in microsoft.PEOPLE if microsoft.connected(who)), "")
        if first:
            save_state("auto", auto | {"from": first})
        return first
    return auto["from"]


def sender(saved):
    """Whose mailbox this goes out from: of the person who sent or scheduled it. Automatic wishes, and mails of someone whose login
    is gone, use the main one."""
    return saved["from"] if saved.get("from") in microsoft.PEOPLE else main_mailbox()


def sent_now():
    return {"status": "sent", "at": now(), "live": is_live()}


def first_day(at):
    """Switching something on never sends anything straight away."""
    return str(date.today() + timedelta(days=1 if now()[11:] >= at else 0))


def already_scheduled(people):
    """Everything a person has scheduled."""
    rows, wishes = [], {}
    in_list = {p["info"]["employee_id"]: p["info"] for p in people}
    for key, saved in load_state("days", {}).items():
        day, occasion, employee_id = key.split("|")
        if saved["status"] == "scheduled" and not saved.get("auto") and employee_id in in_list and same_person(saved, in_list[employee_id]):
            wishes.setdefault((day, occasion, saved["send_at"], tuple(saved.get("cc") or ())), []).append((saved.get("name", ""), employee_id))

    def copies(cc, ids):
        n = sum(not made_up(i["email"]) for i in cc_people(cc or [], people, in_list.get(ids[0]) if len(ids) == 1 else None))
        return f", with {n} {'person' if n == 1 else 'people'} in CC" if n else ""

    for (_, occasion, send_at, cc), who in wishes.items():
        what = mailer.title(occasion.removeprefix("festival: "))
        rows.append({"what": f"{what} wish for {who[0][0] if len(who) == 1 else f'{len(who)} people'}{copies(cc, [i for _, i in who])}",
                     "send_at": send_at})
    here = [m for m in load_mails() if m["status"] == "scheduled"]
    mails = [(m, m["send_at"], sum(r["status"] == "waiting" for r in m["recipients"])) for m in here]
    for m in SITE.waiting() if SITE else ():
        if m["id"] not in {x["id"] for x in here}:
            mails.append((m, datetime.fromisoformat(m["send_at"]).astimezone().strftime("%Y-%m-%dT%H:%M"), len(m["recipients"])))
    for m, at, n in mails:
        ids = [r["employee_id"] if isinstance(r, dict) else r for r in m["recipients"]]
        rows.append({"what": f'"{mail_title(m)}" for {n} {"person" if n == 1 else "people"}{copies(m.get("cc"), ids)}', "send_at": at})
    return sorted(rows, key=lambda r: (r["send_at"], r["what"]))


def get_live(_query):
    """What someone should know before emails go to the employees."""
    config, people, _ = load()
    real = Counter(p["info"]["email"].rpartition("@")[2].lower() for p in people if not made_up(p["info"]["email"]))
    auto = auto_settings()
    blocked = ""
    if not real:
        blocked = "Everyone in the list has a made-up address. Put the real employees in the list first, on People."
    elif not microsoft.connected(main_mailbox()):
        blocked = "Connect a mailbox first."
    return {"live": is_live(), "receiver_email": config["receiver_email"],
            "domains": real.most_common(), "made_up": len(people) - sum(real.values()), "scheduled": already_scheduled(people),
            "auto": {"time": auto["time"], "first": first_day(auto["time"])} if auto["on"] else None, "blocked": blocked}


def set_live(body):
    if body["on"] is True and not is_live():
        shown = get_live({})
        if shown["blocked"]:
            raise UserError(shown["blocked"])
        if shown["scheduled"] != body["scheduled"]:
            raise UserError("What is scheduled has changed in the meantime. Close this and look at the new list first.")
        # What was only a test does not count as sent, and automatic wishes start again from the next time they are due
        old = lambda s: s["status"] in ("sent", "sending", "failed") and not s.get("live")
        auto = auto_settings()
        save_state("days", {k: s for k, s in load_state("days", {}).items()
                            if not (old(s) or (s["status"] == "scheduled" and s.get("auto")))})
        save_state("auto", auto | {"since": first_day(auto["time"])})
        save_state("live", {"on": True, "where": PLACE, "since": now(), "by": body.get("by", "")})
        schedule_wishes()
    elif body["on"] is False:
        save_state("live", {"on": False, "since": now(), "by": body.get("by", "")})
    return {}


# ---------- sending ----------

def time_left():
    return not UNTIL or time.monotonic() < UNTIL


def send(email, config, who):
    """The only way a mail leaves, from the mailbox of who. In test mode it always goes to the test address, and to nobody else."""
    live = is_live()
    if not live and "@" not in config["receiver_email"]:
        raise UserError("Fill in the test address on the Settings page first.")
    cc = email.get("cc") or []
    if len(cc) > MAX_CC:
        raise Hopeless(f"{len(cc)} people in CC is too many for one mail. Choose at most {MAX_CC}, for example a few departments.")
    if not live:
        email |= {"to": config["receiver_email"], "cc": []}  # test mode never emails employees, also not in CC
    elif made_up(email["to"]) or not re.fullmatch(employees.EMAIL, email["to"]):
        raise LeftOut(f"{email['to']} is not a real email address")
    else:
        email["cc"] = [i["email"] for i in cc if not made_up(i["email"]) and re.fullmatch(employees.EMAIL, i["email"])]
    try:
        microsoft.send(email, who)
    except (microsoft.Busy, microsoft.NotConnected) as error:
        raise Later(str(error)) from None
    except microsoft.NotCertain:
        raise Unsure(UNSURE) from None
    except microsoft.Refused as error:
        raise LeftOut(str(error)) from None


# ---------- CC ----------

def clean_cc(body):
    """Who gets a copy: "all", "dept:Sales" or "id:E001". Kept like this, so it is the employee list of the day it goes out."""
    cc = body.get("cc") or []
    if not (isinstance(cc, list) and all(isinstance(c, str) and (c == "all" or c.startswith(("dept:", "id:"))) for c in cc)):
        raise UserError("Choose again who is in CC.")
    return ["all"] if "all" in cc else list(dict.fromkeys(cc))


def saved_cc(cc):
    return {"cc": cc} if cc else {}


def cc_people(cc, people, info=None):
    """The people in CC, without the one who gets the mail itself (info)."""
    found = {}
    for p in people:
        i = p["info"]
        if "all" in cc or f"dept:{i['department']}" in cc or f"id:{i['employee_id']}" in cc:
            found[i["email"].lower()] = i
    if info:
        found.pop(info["email"].lower(), None)
    return list(found.values())


# ---------- wishes ----------

def day_wishes(day, config, people):
    return {f"{day}|{w['name']}|{w['person']['info']['employee_id']}": w for w in mailer.wishes_on(day, people, config)}


def same_person(saved, info):
    """An ID can be given to someone new, so the email or the name must still match. Either one may be corrected."""
    return saved.get("email") in (None, info["email"]) or saved.get("name") == info["name"]


def saved_status(state, key, info):
    """What was done with this wish. Ignored if the ID now belongs to someone else."""
    saved = state.get(key, {})
    if not same_person(saved, info):
        return {}
    # There is only one run at a time, so a wish that still says "sending" here was interrupted
    return saved | {"status": "failed", "error": UNSURE} if saved.get("status") == "sending" else saved


def not_sent():
    """Things that went wrong in the last days."""
    found = Counter()
    for key, saved in load_state("days", {}).items():
        day, rest = key.split("|", 1)
        if saved["status"] in ("failed", "sending") and date.today() - date.fromisoformat(day) <= timedelta(days=7):
            found[day, rest.rpartition("|")[0]] += 1
    lines = [f"Not sent: {n} x {mailer.title(occasion.removeprefix('festival: '))} on {cleaning.show(date.fromisoformat(day))}. Choose that day on Today to see why."
             for (day, occasion), n in found.items()]
    return lines + [f'The mail "{mail_title(m)}" did not go to everyone. See New mail.' for m in load_mails()
                    if m["status"] in ("missed", "failed", "sending") and m.get("at", "")[:10] >= str(date.today() - timedelta(days=7))]


def edited_email(body):
    key = body["key"]
    config, people, _ = load()
    wish = day_wishes(date.fromisoformat(key.split("|")[0]), config, people).get(key)
    if not wish:
        raise UserError("This wish is no longer in the list. Refresh the page.")
    cc, info = clean_cc(body), wish["person"]["info"]
    if cc and "everyone_file" in wish["occasion"]:
        raise UserError("A festival mail goes to everyone already, so it has no CC.")
    wish["values"] |= clean_text(body)
    return mailer.build_email(wish, config) | {"cc": cc_people(cc, people, info)}, config, info


def clean_text(body, needed=True):
    subject = " ".join(str(body["subject"]).split())
    message = str(body["message"]).replace("\r\n", "\n").strip()
    if needed and not (subject and message):
        raise UserError("Please fill in both the subject and the message.")
    return {"subject": subject, "message": message}


# ---------- automatic wishes ----------

def auto_settings():
    return load_state("auto", {"on": False, "time": "09:00", "since": ""})


def set_auto(body):
    try:
        at = datetime.strptime(str(body["time"]), "%H:%M").strftime("%H:%M")
    except ValueError:
        raise UserError("Choose a time.") from None
    auto = auto_settings()
    if body["on"] and not auto["on"]:
        auto["since"] = first_day(at)
    if body.get("from") and body["from"] != auto.get("from"):
        if not microsoft.connected(body["from"]):
            raise UserError("That mailbox is not connected any more. Choose another one.")
        auto["from"] = body["from"]
    auto |= {"on": bool(body["on"]), "time": at}
    state = load_state("days", {})
    save_state("days", {k: s for k, s in state.items() if not (s["status"] == "scheduled" and s.get("auto"))})
    save_state("auto", auto)
    schedule_wishes()
    return auto


def schedule_wishes():
    """Schedule today's wishes, and those of the last days if they were missed, without anyone clicking. Returns whether there were any."""
    auto = auto_settings()
    if not auto["on"]:
        return False
    config, people, _ = load()
    state = load_state("days", {})
    known = len(state)
    for back in range(config["catch_up_days"], -1, -1):
        day = date.today() - timedelta(days=back)
        if str(day) < auto["since"]:
            continue
        for key, wish in day_wishes(day, config, people).items():
            info = wish["person"]["info"]
            if saved_status(state, key, info):
                continue  # already sent, scheduled, skipped or cancelled
            try:
                email = mailer.build_email(wish, config)
            except Exception:
                continue  # a file is missing; the log shows it
            state.pop(key, None)
            state[key] = {
                "status": "scheduled", "auto": True, "send_at": max(f"{date.today()}T{auto['time']}", soon()),
                "email": info["email"], "name": info["name"], "subject": email["subject"], "message": email["message"],
            }
            known = -1
    if known < 0:
        save_state("days", state)
    return known < 0


# ---------- People screen ----------

def staff_file():
    return mailer.HOME / load_config()["data_file"]


def backups():
    return DATA / "backups"


def read_staff():
    if not staff_file().exists():
        return []
    return cleaning.tidy_dates(employees.read(staff_file()))


def get_staff(_query):
    rows = read_staff()
    return {
        "rows": [{k: r.get(k, "") for k in employees.FIELDS} | {"row": i} for i, r in enumerate(rows)],
        "problems": load()[2],
        "can_undo": any(backups().glob("employees_*.csv")),
    }


def write_staff(rows):
    staff_file().parent.mkdir(parents=True, exist_ok=True)
    employees.write(staff_file(), rows, backups())
    SAVED()


def find_row(rows, shown):
    """The row the page was showing. IDs can be blank or repeated in a file changed by hand, so an ID is not enough."""
    index = shown["row"]
    if not 0 <= index < len(rows) or any(rows[index][k] != shown[k] for k in ("employee_id", "name", "email")):
        raise UserError("The list has changed in the meantime. Refresh the page.")
    return index


def save_staff(body):
    rows = read_staff()
    index = find_row(rows, body["original"]) if body.get("original") else None
    changed = employees.save_one(rows, body["person"], index)
    write_staff(changed)
    if index is not None:
        keep_wishes(rows[index], changed[index])
    return {}


def keep_wishes(old, new):
    """What was sent, scheduled or skipped stays with the person when their ID, name or email is corrected."""
    if all(old[k] == new[k] for k in ("employee_id", "name", "email")):
        return
    before, after = f"id:{old['employee_id']}", f"id:{new['employee_id']}"
    in_cc = lambda s: s | saved_cc([after if c == before else c for c in s.get("cc") or []])
    state = {}
    for key, saved in load_state("days", {}).items():
        saved = in_cc(saved)
        start, _, employee_id = key.rpartition("|")
        if employee_id == old["employee_id"] and same_person(saved, old):
            key, saved = f"{start}|{new['employee_id']}", saved | {"email": new["email"], "name": new["name"]}
        state[key] = saved
    save_state("days", state)
    mails = load_mails()
    if any(before in (m.get("cc") or []) for m in mails):
        save_state("mails", [in_cc(m) for m in mails])


def remove_staff(body):
    rows = read_staff()
    del rows[find_row(rows, body)]
    write_staff(rows)
    return {}


def clean_staff(body):
    """Clean an uploaded or pasted list and return it for review. Saves nothing."""
    if body.get("file"):
        sheets = cleaning.read_file(str(body["file"]["name"]), base64.b64decode(body["file"]["data"]))
    else:
        sheets = [("", cleaning.read_text(str(body.get("text") or "")))]
    company = microsoft.mailbox(main_mailbox()).get("address", "").rpartition("@")[2].lower()
    return cleaning.review(sheets, read_staff(), body.get("order", "auto"),
                           bool(body.get("replace")), body.get("columns"), [company] if company else [])


def import_staff(body):
    """Save the reviewed rows, all or none."""
    if not body["rows"]:
        raise UserError("There is nobody to import.")
    before = read_staff()
    rows, problems = employees.merge(before, body["rows"], bool(body.get("replace")))
    if not problems:
        write_staff(rows)
        auto = auto_settings()
        # No belated wishes for people who were only just added, and after the very first import there is time to check the list
        since = str(date.today()) if before else first_day(auto["time"])
        if auto["on"] and auto["since"] < since:
            save_state("auto", auto | {"since": since})
    return {"problems": problems, "saved": 0 if problems else len(body["rows"])}


def undo_staff(_body):
    FETCH_BACKUP()
    employees.undo(staff_file(), backups())
    SAVED()
    return {}


# ---------- Templates screen ----------

def get_texts(_query):
    """The automatic texts, in the order of config.json: birthdays, anniversaries and then each festival."""
    config = load_config()
    texts, problems = mailer.load_texts(config)
    changed = {} if problems else load_state("texts", {})
    occasions = config["occasions"]
    return {"problems": problems, "occasions": [{
        "key": key, "title": mailer.title(key.removeprefix("festival: ")), "texts": found, "changed": key in changed,
        "years": bool(occasions.get(key, {}).get("count_years")),
    } for key, found in texts.items() if key in occasions or key.partition(":")[0] in occasions]}


def save_texts(body):
    shown = next((o for o in get_texts({})["occasions"] if o["key"] == body["key"]), None)
    if not shown or shown["texts"] != body["before"]:
        raise UserError("These texts have changed in the meantime. Open Templates again to see the new version.")
    texts = [clean_text(t) for t in body["texts"]]
    if not 1 <= len(texts) <= 20:
        raise UserError("Keep between 1 and 20 texts.")
    if any(len(t["subject"]) > 200 or len(t["message"]) > 10000 for t in texts):
        raise UserError("A subject can have 200 letters and a message 10,000.")
    if not shown["years"] and any("[years]" in t["subject"] + t["message"] for t in texts):
        raise UserError("[years] only works for work anniversaries.")
    save_state("texts", load_state("texts", {}) | {body["key"]: texts})
    return {}


def restore_texts(body):
    save_state("texts", {k: t for k, t in load_state("texts", {}).items() if k != body["key"]})
    return {}


# ---------- New mail ----------

def load_mails():
    return load_state("mails", [])


def save_mail(mail):
    """Add this mail to the saved ones, or update it there."""
    mails = load_mails()
    index = next((i for i, m in enumerate(mails) if m["id"] == mail["id"]), len(mails))
    mails[index:index + 1] = [mail]
    save_state("mails", mails)


def mail_title(mail):
    """A birthday or anniversary wish from the website may have no subject of its own."""
    return mail["subject"] or f"{mailer.title(mail['kind'])} wish"


def mail_view(mail):
    """What the page shows. Each recipient is waiting, sending, sent, gone (no longer in the list) or left out."""
    names = {s: [r["name"] for r in mail["recipients"] if r["status"] == s] for s in ("waiting", "sending", "sent", "gone")}
    view = {k: mail.get(k, "") for k in ("id", "send_at", "status", "at", "error")} | {"subject": mail_title(mail), "cc": mail.get("cc") or []}
    if view["status"] == "sending":  # there is only one run at a time, so this one was interrupted
        view |= {"status": "failed", "error": "It stopped while sending."}
    return view | {"sent": len(names["sent"]), "total": len(mail["recipients"]), "waiting": len(names["waiting"]),
                   "unsure": names["sending"], "gone": names["gone"],
                   "left_out": [f"{r['name']} ({r['why']})" for r in mail["recipients"] if r["status"] == "left out"]}


def wish_email(mail, config, person):
    """A birthday, anniversary or festival mail from the website, with the same picture and text as the automatic one.
    Also returns the wish it stands for if that is today's, so that nobody gets it twice."""
    kind, info, today = mail["kind"], person["info"], date.today()
    occasion, original = config["occasions"][kind], person["dates"].get(kind)
    if occasion.get("date_column") and not original:
        raise LeftOut("the date is missing in the employee list")
    day = mailer.nearest(original, today) if original else today
    values = {k: mail[k] for k in ("subject", "message") if mail[k]}
    if not occasion.get("greeting"):  # a festival has none of its own
        values["greeting"] = mail["subject"]
    wish = mailer.make_wish(kind, occasion, person, day, mailer.load_texts(config)[0].get(kind, ()), **values)
    if not wish:
        raise LeftOut("less than a year here")
    wish["values"] = {k: mailer.fill_in(v, wish) for k, v in wish["values"].items()}
    return mailer.build_email(wish, config), f"{day}|{kind}|{info['employee_id']}" if original and day == today else None


def mail_email(mail, config, person):
    occasion = {"template": "templates/wish.html"}
    wish = mailer.make_wish("mail", occasion, person, date.today(), subject=mail["subject"], message=mail["message"])
    wish["values"] = {k: mailer.fill_in(v, wish) for k, v in wish["values"].items()}
    return mailer.build_email(wish, config)


def send_mail(mail):
    """Send to everyone still waiting. Saved before each one, so stopping half way can never send to anybody twice."""
    mail |= {"status": "sending", "error": "", "hopeless": False}
    try:
        config, people, _ = load()
        cc = mail.get("cc") or []
        check_cc_to(cc, mail["recipients"])
        for recipient in mail["recipients"]:
            if recipient["status"] != "waiting":
                continue
            if not time_left():
                raise Later
            person = next((p for p in people if p["info"]["email"] == recipient["email"] or
                           (p["info"]["employee_id"], p["info"]["name"]) == (recipient["employee_id"], recipient["name"])), None)
            if not person:
                recipient["status"] = "gone"
                continue
            info, key = person["info"], None
            days = load_state("days", {})
            try:
                if is_live() and made_up(info["email"]):
                    raise LeftOut("made-up email address")
                if mail.get("kind", "message") == "message":
                    email = mail_email(mail, config, person)
                else:
                    email, key = wish_email(mail, config, person)
                    if key and saved_status(days, key, info).get("status") == "sent":
                        raise LeftOut("already had this wish today")
                email["cc"] = cc_people(cc, people, info)
                recipient["status"] = "sending"
                save_mail(mail)
                if key:  # so the automatic wish does not go out as well
                    save_state("days", days | {key: {"status": "sending", "at": now(), "email": info["email"], "name": info["name"],
                                                     "subject": email["subject"], "message": email["message"], **saved_cc(cc)}})
                send(email, config, sender(mail))
            except LeftOut as reason:
                if key and recipient["status"] == "sending":
                    save_state("days", days)  # it did not go out after all
                recipient |= {"status": "left out", "why": str(reason)}
                continue
            except Unsure:
                raise  # this person stays "sending", which is shown as not certain
            except Exception:
                recipient["status"] = "waiting"
                if key:
                    save_state("days", days)
                raise
            recipient["status"] = "sent"
            if key:
                days = load_state("days", {})
                days[key] |= sent_now()
                save_state("days", days)
        if not any(r["status"] == "sent" for r in mail["recipients"]):
            raise UserError("None of the chosen people could get this mail.")
        mail["status"] = "sent"
    except Later:
        mail |= {"status": "scheduled"}
    except Exception as error:
        mail |= {"status": "failed", "error": str(error), "hopeless": isinstance(error, Hopeless)}
    mail["at"] = now()
    save_mail(mail)
    return mail_view(mail)


def check_cc_to(cc, recipients):
    if cc and len(recipients) > MAX_CC_TO:
        raise Hopeless(f"Everyone in CC gets a copy of each person's mail, so CC only works for up to {MAX_CC_TO} people in Send to.")


def send_due_wishes():
    tried = set()
    while send_next_wish(tried):
        pass


def send_next_wish(tried):
    """Send one wish that is due and whose mailbox can send now. Returns whether there was one."""
    state = load_state("days", {})
    key = next((k for k, s in state.items() if k not in tried and s["status"] == "scheduled"
                and datetime.fromisoformat(s["send_at"]) <= datetime.now() and microsoft.ready(sender(s))), None)
    if not key or not time_left():
        return False
    tried.add(key)
    saved = state[key]
    saved["status"] = "sending"  # saved first, so a crash can never cause a second send
    save_state("days", state)
    try:
        email, config, info = edited_email({"key": key, "subject": saved["subject"], "message": saved["message"], "cc": saved.get("cc")})
        if not same_person(saved, info):
            raise UserError("This employee ID now belongs to someone else.")
        day = date.fromisoformat(key.split("|")[0])
        planned = day if saved.get("auto") else max(day, datetime.fromisoformat(saved["send_at"]).date())  # or the later day a person chose
        late = (date.today() - planned).days
        if late > config["catch_up_days"]:
            raise UserError(f"It could not be sent in time, and the day was {late} days ago. Send it now or skip it.")
        if date.today() > day:
            email["subject"] = mailer.belated(email["subject"])
        send(email, config, sender(saved))
        saved |= sent_now()
    except Later:
        saved["status"] = "scheduled"
    except Exception as error:
        saved["error"] = str(error)
        saved["tries"] = saved.get("tries", 0) + 1
        if isinstance(error, employees.DataError) or saved["tries"] >= TRIES:
            saved["status"] = "failed"
        else:  # it may be a passing problem
            saved |= {"status": "scheduled", "send_at": soon()}
        saved["at"] = now()
    save_state("days", state)
    return True


def too_late(mail):
    """It may be out of date by now, so a person decides."""
    return datetime.now() - datetime.fromisoformat(mail["send_at"]) > timedelta(days=load_config()["catch_up_days"])


def send_due_mails():
    for mail in load_mails():
        if not time_left():
            return
        if mail["status"] != "scheduled" or datetime.fromisoformat(mail["send_at"]) > datetime.now():
            continue
        if too_late(mail):
            mail |= {"status": "missed", "at": now()}
            save_mail(mail)
            continue
        if not microsoft.ready(sender(mail)):
            continue
        view = send_mail(mail)
        if view["status"] == "scheduled":
            continue  # no time left, or Microsoft wants us to wait with this mailbox
        mail["tries"] = mail.get("tries", 0) + 1
        if view["status"] == "failed" and view["waiting"] and mail["tries"] < TRIES and not mail["hopeless"]:
            mail |= {"status": "scheduled", "send_at": soon()}  # it may be a passing problem
            save_mail(mail)


def tidy():
    """What was finished long ago, for the history, and the files without it. So every run stays quick."""
    last, last_sent, old = str(date.today() - KEEP), str(date.today() - KEEP_SENT), {}
    days, mails = load_state("days", {}), load_mails()
    for key, saved in days.items():
        if key[:10] < last and saved["status"] != "scheduled" and saved.get("at", "") < last:
            old[f"wish {key}"] = saved
    for mail in mails:
        if mail.get("at", "") < {"sent": last_sent, "cancelled": last_sent, "failed": last, "missed": last}.get(mail["status"], ""):
            old[f"mail {mail['id']}"] = mail
    kept = {"days": {k: s for k, s in days.items() if f"wish {k}" not in old}, "mails": [m for m in mails if f"mail {m['id']}" not in old]}
    return old, {f"app_data/{name}.json": json.dumps(value, indent=1) for name, value in kept.items()}


# ---------- the website ----------

def take_in(row, new):
    """Put a mail that is due with the ones to send. mail["online"] is what the website was last told."""
    mail = next((m for m in load_mails() if m["id"] == row["id"]), None)
    if not mail:
        people = {p["info"]["employee_id"]: p["info"] for p in load()[1]}
        mail = {
            "id": row["id"], "kind": row["kind"], **clean_text(row, row["kind"] not in ("birthday", "anniversary")),
            **saved_cc(row.get("cc")),
            "recipients": [{k: people[i][k] for k in ("employee_id", "name", "email")} | {"status": "waiting"} if i in people
                           else {"employee_id": i, "name": i, "email": "", "status": "gone"}
                           for i in dict.fromkeys(row["recipients"])],
        }
    elif not new and mail["online"].get("status") not in ("failed", "missed"):
        return  # already here
    send_at = datetime.now() if "online" in mail else datetime.fromisoformat(row["send_at"]).astimezone()
    mail |= {"send_at": send_at.strftime("%Y-%m-%dT%H:%M"), "status": "scheduled", "error": "", "tries": 0, "online": {}, "from": row.get("from_user")}
    if not any(r["status"] == "waiting" for r in mail["recipients"]):
        mail |= {"status": "failed", "error": "Nobody is waiting for this mail."}
    save_mail(mail)


def waits_for(saved):
    who = sender(saved)
    return "" if microsoft.connected(who) else f"It waits until {microsoft.PEOPLE.get(who, {}).get('email') or 'someone'} connects a mailbox."


def online_result(mail):
    view = mail_view(mail)
    notes = []
    if view["status"] == "failed" and (view["waiting"] or not view["gone"] + view["left_out"]):
        notes.append(mail["error"])
    elif view["status"] == "scheduled" and waits_for(mail):
        notes.append(waits_for(mail))
    elif view["status"] == "scheduled" and mail.get("tries"):
        notes.append("Microsoft did not take it yet, so it is tried again in a few minutes.")
    if view["unsure"]:
        notes.append(f"Unsure about {', '.join(view['unsure'])}, so check Sent Items of the mailbox.")
    if view["gone"]:
        notes.append(f"No longer in the list: {', '.join(view['gone'])}.")
    if view["left_out"]:
        notes.append(f"Left out: {', '.join(view['left_out'])}.")
    return {"status": "sending" if view["status"] == "scheduled" else view["status"],
            "sent": view["sent"], "total": view["total"], "note": " ".join(notes)[:500]}


def wish_groups(config, people, state=()):
    """The website's Today and Upcoming: {key there: {key here: wish}}. A festival is one line for everyone."""
    groups, first = {}, date.today() - timedelta(days=config["catch_up_days"])
    days = {first + timedelta(days=n) for n in range(config["catch_up_days"] + 90)}
    for key in state:  # older ones that were moved to a later day
        if state[key]["status"] == "scheduled" or state[key].get("at", "") >= str(first):
            days |= {d for d in [date.fromisoformat(key.split("|")[0])] if d < first}
    loaded = mailer.load_occasions(config)
    for day in sorted(days):
        for wish in mailer.wishes_on(day, people, config, loaded):
            start = f"{wish['day']}|{wish['name']}|"
            key = start + wish["person"]["info"]["employee_id"]
            groups.setdefault(start + "*" if "everyone_file" in wish["occasion"] else key, {})[key] = wish
    return groups


def website_row(key, wishes, state, config):
    """One line for the website. The text has [years] instead of the years at the company, and [name] if it is for everyone."""
    everyone = key.endswith("|*")
    saved = {k: saved_status(state, k, w["person"]["info"]) for k, w in wishes.items()}
    # "ready" is only written down when a person cancelled the wish, and then it does not go out by itself
    statuses = {k: "cancelled" if s.get("status") == "ready" else s.get("status", "ready") for k, s in saved.items()}
    status = next(s for s in ("failed", "scheduled", "ready", "cancelled", "skipped", "sent") if s in statuses.values())
    same = [k for k, s in statuses.items() if s == status]
    first, wish = saved[same[0]], wishes[same[0]]
    info, years = wish["person"]["info"], wish["values"].get("years_text")
    if everyone and "web" in first:
        subject, message = first["web"]
    elif first.get("message") and not everyone:
        subject, message = (t.replace(years, "[years]") if years else t for t in (first["subject"], first["message"]))
    else:
        marks = {"info": info | {"name": "[name]"}} if everyone else {}
        subject, message = mailer.wish_text(wish | {"person": wish["person"] | marks,
                                                    "values": wish["values"] | ({"years_text": "[years]"} if years else {})})
    if wish["day"] < date.today() and status in ("ready", "cancelled", "failed"):
        subject = mailer.belated(subject)
    notes, sent = [], sum(s == "sent" for s in statuses.values())
    if status == "failed":
        notes.append(first["error"])
    elif status == "scheduled" and not first.get("auto") and waits_for(first):
        notes.append(waits_for(first))
    if 0 < sent < len(wishes):
        notes.append(f"Sent to {sent} of {len(wishes)}.")
    times = [saved[k]["at" if status == "sent" else "send_at"] for k in same] if status in ("sent", "scheduled") else []
    return {
        "key": key, "day": str(wish["day"]), "occasion": wish["name"], "department": "" if everyone else info["department"],
        "name": f"Everyone ({len(wishes)} {'person' if len(wishes) == 1 else 'people'})" if everyone else info["name"],
        "subject": subject, "message": message, "cc": [] if everyone else first.get("cc") or [], "status": status, "note": " ".join(notes),
        "send_at": datetime.fromisoformat(min(times)).astimezone(timezone.utc).isoformat() if times else None,
    }


def do_request(row, wishes, state):
    """What someone asked for on the website. Doing it twice, or too late, changes nothing."""
    asked = row["request"]
    for key, wish in wishes.items():
        info = wish["person"]["info"]
        saved = saved_status(state, key, info)
        if saved.get("status") == "sent" or saved.get("request") == row["request_id"]:
            continue
        entry = {"email": info["email"], "name": info["name"], "request": row["request_id"]}
        if asked["action"] in ("schedule", "send"):
            web = [asked["subject"], asked["message"]]
            subject, message = (mailer.fill_in(t, wish) for t in web)
            send_at = datetime.fromisoformat(asked["send_at"]).astimezone().strftime("%Y-%m-%dT%H:%M")
            state[key] = {"status": "scheduled", "send_at": send_at, "subject": subject, "message": message, "web": web, "from": asked.get("by"), **entry,
                          **saved_cc("everyone_file" not in wish["occasion"] and asked.get("cc"))}
        elif asked["action"] == "skip":
            state[key] = {"status": "skipped", "at": now(), **entry}
        elif asked["action"] == "cancel":  # the text is kept, and it does not go out by itself any more
            state[key] = {"status": "ready", **{k: saved[k] for k in ("subject", "message", "web", "cc") if k in saved}, **entry}
        elif saved.get("status") == "skipped":  # undo skip
            del state[key]


def due_now():
    """Whether something is due that can go out right now."""
    return any(at <= datetime.now() and microsoft.ready(who) for at, who in scheduled())


def scheduled():
    """When each mail and wish goes out, and from whose mailbox."""
    return [(datetime.fromisoformat(s["send_at"]), sender(s)) for s in [*load_state("days", {}).values(), *load_mails()] if s["status"] == "scheduled"]


def fingerprint(paths):
    """Changes when one of these files changes, when a mailbox is connected or lost, or when a new day starts."""
    found = hashlib.sha256(json.dumps([str(date.today()), {who: microsoft.connected(who) for who in microsoft.PEOPLE}]).encode())
    for path in paths:
        found.update(path.read_bytes() if path.exists() else b"-")
    return found.hexdigest()


def changed(what, files):
    return load_state("shared", {}).get(what) != fingerprint(files)


def now_shared(what, files):
    save_state("shared", load_state("shared", {}) | {what: fingerprint(files)})


def share_wishes(site):
    """Do what was asked for on the website's Today page, then show there how things are now."""
    asked = site.requests()
    config, people, _ = load()
    used = [o[k] for o in config["occasions"].values() for k in ("everyone_file", "messages") if o.get(k)]
    files = [state_path("days"), mailer.TEXTS, staff_file(), mailer.BASE / "config.json", *(root / f for f in used for root in (mailer.BASE, mailer.HOME))]
    if not asked and not changed("wishes", files):
        return
    state = load_state("days", {})
    groups = wish_groups(config, people, state)
    for row in asked:
        do_request(row, groups.get(row["key"], {}), state)
    if asked:
        save_state("days", state)
    site.share("wishes", "key", [website_row(key, wishes, state, config) for key, wishes in groups.items()])
    for row in asked:
        site.finish(row)
    now_shared("wishes", files)


def problems():
    """What someone should know when they open the website."""
    config = load_config()
    main = main_mailbox()
    found = [microsoft.problem(main)] if main in microsoft.PEOPLE and microsoft.problem(main) else []  # if nobody has connected one, the page asks for it
    if main and main not in microsoft.PEOPLE:
        found = ["The mailbox for the automatic wishes is gone, so they wait. Choose another one on Settings."]
    if config["key_expires"]:
        left = (date.fromisoformat(config["key_expires"]) - date.today()).days
        if left <= 30:
            found.append(f"The app's key for Microsoft {'expires in ' + str(left) + ' days' if left > 0 else 'has expired'}. Ask IT for a new one.")
    return found + not_sent()


def tell_website(site):
    auto, main = auto_settings(), main_mailbox()
    site.seen(not is_live(), auto["time"] if auto["on"] else "", microsoft.mailbox(main)["address"] if microsoft.connected(main) else "", " ".join(problems())[:600])


def exchange(site):
    """Collect what is due on the website and report what was sent."""
    if changed("people", [staff_file()]):
        site.share("people", "employee_id", [{k: p["info"][k] for k in database.PEOPLE_FIELDS} for p in load()[1]])
        now_shared("people", [staff_file()])
    for row in site.due():
        new = row["status"] == "waiting"
        if new:
            row = site.take(row["id"])
        if row:
            take_in(row, new)
    mails = {m["id"]: m for m in load_mails()}
    cancelled = site.cancelled([i for i, m in mails.items() if mail_view(m)["status"] in ("failed", "missed")])
    for mail_id, mail in mails.items():
        changes = {"status": "cancelled", "at": now()} if mail_id in cancelled else {}
        result = online_result(mail | changes)
        if result != mail["online"]:
            site.report(mail_id, result)
            save_mail(mail | changes | {"online": result})
    share_wishes(site)
    tell_website(site)


# ---------- Settings ----------

FESTIVAL_FIELDS = ("date", "name", "greeting", "message")


def festivals_file():
    return mailer.HOME / load_config()["occasions"]["festival"]["everyone_file"]


def read_festivals():
    rows = cleaning.tidy_dates(employees.read(festivals_file()), ["date"]) if festivals_file().exists() else []
    return [{k: r.get(k, "") for k in FESTIVAL_FIELDS} for r in rows]


def get_settings(_query):
    config = load_config()
    return {**{k: config[k] for k in ("receiver_email", "sender_name", "key_expires")}, "auto": auto_settings() | {"from": main_mailbox()}, "live": is_live(),
            "mailboxes": [{"id": who, "address": microsoft.mailbox(who)["address"]} for who in microsoft.PEOPLE if microsoft.connected(who)],
            "festivals": read_festivals()}


def save_settings(body):
    new = {k: " ".join(str(body[k]).split()) for k in ("receiver_email", "sender_name", "key_expires")}
    if not re.fullmatch(employees.EMAIL, new["receiver_email"]):
        raise UserError("The test address is not a valid email address.")
    if not 1 <= len(new["sender_name"]) <= 100:
        raise UserError("Fill in the name under each mail, for example HR Team.")
    if new["key_expires"]:
        try:
            new["key_expires"] = str(date.fromisoformat(new["key_expires"]))
        except ValueError:
            raise UserError("Choose the day the key expires, or leave it empty.") from None
    save_state("settings", load_state("settings", {}) | new)
    return {}


def save_festivals(body):
    """The whole list. A mail that was scheduled for a festival that is gone, or on another day now, is taken back."""
    before = read_festivals()
    if body["before"] != before:
        raise UserError("The festivals have changed in the meantime. Open Settings again to see the new list.")
    rows = []
    for row in body["festivals"]:
        row = {k: str(row[k]).strip() if k == "message" else " ".join(str(row[k]).split()) for k in FESTIVAL_FIELDS}
        try:
            row["date"] = str(date.fromisoformat(row["date"]))
        except ValueError:
            raise UserError(f"Choose the date of {row['name'] or 'each festival'}.") from None
        if not (row["name"] and row["greeting"] and row["message"]):
            raise UserError("Fill in the name, the greeting and the message of each festival.")
        if "|" in row["name"] or len(row["name"]) > 60 or len(row["greeting"]) > 150 or len(row["message"]) > 10000:
            raise UserError(f"{row['name'][:60]}: this name, greeting or message is too long, or has a | in it.")
        rows.append(row)
    if len({(r["date"], r["name"].lower()) for r in rows}) < len(rows):
        raise UserError("One festival is in the list twice on the same day.")
    path = festivals_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    with temp.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, FESTIVAL_FIELDS)
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: (r["date"], r["name"])))
    employees.replace(temp, path)
    text = lambda rows: {r["name"]: (r["greeting"], r["message"]) for r in rows}
    old, new, there = text(before), text(rows), {f"{r['date']}|festival: {r['name']}" for r in rows}
    save_state("texts", {k: v for k, v in load_state("texts", {}).items()
                         if not k.startswith("festival: ") or old.get(k[10:]) == new.get(k[10:])})  # else the new text would not be used
    save_state("days", {k: s for k, s in load_state("days", {}).items()
                        if not (s["status"] == "scheduled" and "|festival: " in k and k.rpartition("|")[0] not in there)})
    return {}


# ---------- answering the website ----------

def answer(request):
    """Does what someone asked for on the People, Templates or Settings page. The database checks who may ask for it."""
    if request["action"] not in ACTIONS:
        return {"error": "This action is not known. Refresh the page."}
    try:
        return {"data": ACTIONS[request["action"]](request["body"] | {"by": request.get("by", "")})}
    except employees.DataError as error:
        return {"error": str(error)}
    except Exception:
        traceback.print_exc()
        return {"error": "Something went wrong. It may not have been saved, so look at the page again first."}


ACTIONS = {
    "staff": get_staff, "staff/save": save_staff, "staff/remove": remove_staff, "staff/clean": clean_staff, "staff/import": import_staff,
    "staff/undo": undo_staff, "texts": get_texts, "texts/save": save_texts, "texts/restore": restore_texts,
    # only for owners
    "settings": get_settings, "settings/save": save_settings, "settings/auto": set_auto, "settings/festivals": save_festivals,
    "settings/live": get_live, "settings/live/set": set_live,
}
