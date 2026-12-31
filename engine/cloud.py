"""One run of the online program: get the files from the database, answer the website, send what is due, and stop within a minute.

Only one run works at a time. It holds the run in the database, and every save checks that it still does. A mail is written
down as "sending" before it goes to Microsoft, so a run that stops half way can never cause a second mail.
"""
import os
import secrets
import tempfile
import threading
import time
import traceback
import uuid
from datetime import date, datetime, timedelta
from functools import cache
from pathlib import Path

if hasattr(time, "tzset"):  # not on Windows, where the PC's own time is used
    os.environ["TZ"] = os.environ.get("TIME_ZONE", "IST-5:30")  # India; written like this it needs no list of time zones
    time.tzset()

import app
import card
import database
import microsoft

RUN = 50  # seconds in which mails may be started
TURN = 12  # after so many seconds of sending, look whether someone is waiting for an answer
LOCK = threading.Lock()  # several requests can share this process
SITE = None


def site():
    global SITE
    SITE = SITE or database.Website({"url": os.environ["SUPABASE_URL"], "key": os.environ["SUPABASE_KEY"], "email": os.environ["SERVER_EMAIL"],
                                     "password": os.environ["SERVER_PASSWORD"]})
    return SITE


class Files:
    """The database's files in a folder of their own. Every save sends what has changed since the last one."""

    def __init__(self, online, run_id, folder, start):
        self.online, self.run_id, self.folder = online, run_id, folder
        self.known = start["files"] | dict.fromkeys(start["backups"], "")  # a backup is only fetched when someone wants it back
        for name, content in self.known.items():
            self.put(name, content)

    def put(self, name, content):
        path = (self.folder / name).resolve()
        if self.folder.resolve() not in path.parents:
            raise ValueError(f"wrong file name {name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode())

    def now(self):
        return {p.relative_to(self.folder).as_posix(): p.read_bytes().decode() for p in self.folder.rglob("*") if p.is_file() and p.suffix != ".tmp"}

    def save(self):
        now = self.now()
        changed = {n: c for n, c in now.items() if self.known.get(n) != c}
        gone = sorted(self.known.keys() - now.keys())
        if changed or gone:
            self.online.save_files(self.run_id, changed, gone)
            self.known = now

    def fetch_backup(self):
        saved = sorted(n for n in self.known if "/backups/" in n)
        if saved:
            self.known[saved[-1]] = self.online.read_file(saved[-1]) or ""
            self.put(saved[-1], self.known[saved[-1]])


def run(wait=0):
    """wait: how many seconds to wait for another run to finish. Returns what was done, as one word."""
    end = time.monotonic() + wait
    if not LOCK.acquire(timeout=wait or 0.01):
        return "busy"
    try:
        run_id = str(uuid.uuid4())
        while (start := site().start_run(run_id))["state"] == "busy" and time.monotonic() < end:
            time.sleep(1)
        if start["state"] == "run":
            work(run_id, start)
        return start["state"]
    finally:
        LOCK.release()


def work(run_id, start):
    online = site()
    online.shared = {}
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            files = Files(online, run_id, Path(folder), start)
            app.use_folder(Path(folder))
            app.SITE, app.SAVED, app.FETCH_BACKUP, app.PLACE = online, files.save, files.fetch_backup, online.url
            microsoft.PEOPLE = {p["user"]: {"email": p["email"], "mailbox": p["mailbox"] or {}} for p in online.read_mailboxes()}
            microsoft.KEEP = online.save_mailbox
            card.READ = cache(online.read_file)  # once in each run, and only if a card goes out
            do_everything(online, run_id, files)
            next_run = next_time()
        online.end_run(run_id, next_run)
    except database.Stopped:
        print("this run was replaced by another one")  # which goes on where this one was
    except Exception:
        traceback.print_exc()
        try:
            online.end_run(run_id, datetime.now().astimezone() + timedelta(minutes=2),
                           "Something went wrong in HR Wishes, so mails may wait. It tries again every few minutes.")
        except OSError:
            pass  # after 3 minutes the database lets another run start


def do_everything(online, run_id, files):
    stop = time.monotonic() + RUN
    microsoft.check_daily()
    while True:
        answer_all(online)
        app.schedule_wishes()
        app.exchange(online)
        if app.schedule_wishes():  # someone took back a skip
            app.exchange(online)
        if not (app.due_now() and time.monotonic() < stop):
            break
        app.UNTIL = min(stop, time.monotonic() + TURN)
        app.send_due_wishes()
        app.send_due_mails()
    old, changed = app.tidy()
    if old:
        online.keep_history(run_id, old, changed)
        files.known |= changed
        for name, content in changed.items():
            files.put(name, content)


def answer_all(online):
    while request := online.next_request():
        online.answer(request["id"], app.answer(request))


def next_time():
    """When there is something to do again, if nobody asks for anything before that."""
    now, tomorrow = datetime.now(), datetime.combine(date.today() + timedelta(days=1), datetime.min.time()) + timedelta(minutes=1)
    times = [tomorrow]
    for at, who in app.scheduled():
        if at <= now and not microsoft.connected(who):
            at = now + timedelta(minutes=30)  # connecting the mailbox starts a run right away
        elif at <= now and (wait := microsoft.WAIT.get(who, 0) - time.monotonic()) > 0:
            at = now + timedelta(seconds=wait)
        times.append(at)
    return min(times).astimezone()


# ---------- connecting a mailbox ----------

def back():
    return os.environ["SITE_URL"].rstrip("/") + "/api/callback"


def start_connecting(who):
    """Returns Microsoft's sign-in page, and the state that this browser has to bring back."""
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    site().start_sign_in(state, verifier, who)
    return microsoft.sign_in_address(state, verifier, back()), state


def finish_connecting(given, cookie):
    """given: what Microsoft's page sent back. Returns one word for the website."""
    state = given.get("state", "")
    if not state or not secrets.compare_digest(state.encode(), cookie.encode()):
        return "again"
    started = site().end_sign_in(state)
    if not started:
        return "again"
    if not given.get("code"):
        print("sign-in:", given.get("error"), given.get("error_description", "")[:300])
        return "approval" if given.get("error") == "consent_required" or "AADSTS65001" in given.get("error_description", "") or \
            "AADSTS90094" in given.get("error_description", "") else "stopped"
    try:
        mailbox = microsoft.connect(given["code"], started["verifier"], back())
    except (microsoft.Answer, microsoft.Busy, microsoft.NotCertain) as error:
        print("connecting:", error)
        return "key" if getattr(error, "code", "") == "invalid_client" else "failed"
    if not mailbox:
        return "failed"
    site().save_mailbox(started["user"], mailbox, None)
    return "connected"
