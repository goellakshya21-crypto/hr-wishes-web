"""Talks to the database of the HR Wishes website, with the login of the program itself."""
import gzip
import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import quote

PEOPLE_FIELDS = ("employee_id", "name", "department")


class Stopped(BaseException):
    """Another run has taken over, so this one must not do anything more. Not an Exception, so that nothing catches it by accident."""


class Refused(Exception):
    """The website answered, but said no."""

    def __init__(self, status, message, code=""):
        super().__init__(message)
        self.status, self.code = status, code


def unpack(reply):
    text = reply.read()
    return gzip.decompress(text) if reply.headers.get("Content-Encoding") == "gzip" else text


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Website:
    def __init__(self, settings):
        self.url, self.key, self.name = settings["url"], settings["key"], "online"
        self.login = {"email": settings["email"], "password": settings["password"]}
        self.token, self.until = "", 0
        self.shared = {}  # {table: what is online there}

    def ask(self, path, method, body, prefer="return=minimal", token=""):
        headers = {"apikey": self.key, "Content-Type": "application/json", "Prefer": prefer, "User-Agent": "hr-wishes",
                   "Accept-Encoding": "gzip"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(self.url + path, None if body is None else json.dumps(body).encode(),
                                         headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=20 + len(request.data or b"") / 50_000) as reply:
                text = unpack(reply)
        except urllib.error.HTTPError as error:
            text, code = unpack(error).decode("utf-8", "replace"), ""
            try:
                found = json.loads(text)
                message, code = found.get("msg") or found.get("message") or text, found.get("code")
            except (ValueError, AttributeError):
                message = text
            raise Refused(error.code, str(message)[:300], code) from None
        return json.loads(text) if text else None

    def log_in(self):
        reply = self.ask("/auth/v1/token?grant_type=password", "POST", self.login)
        self.token, self.until = reply["access_token"], time.time() + reply["expires_in"] - 120

    def data(self, path, method="GET", body=None, prefer="return=minimal"):
        if time.time() > self.until:
            self.log_in()
        try:
            return self.ask("/rest/v1/" + path, method, body, prefer, self.token)
        except Refused as error:
            if error.status == 401:
                self.until = 0  # log in again next time
            raise

    def call(self, function, again=False, **body):
        """Runs a function of the database. again: it does no harm to do it twice, so try a few times if the connection is bad."""
        for wait in (0.5, 2, 5, None) if again else (None,):
            try:
                return self.data("rpc/" + function, "POST", body)
            except Refused as error:
                if error.code == "HR001":
                    raise Stopped from None
                if wait is None or error.status not in (401, 429) and error.status < 500:
                    raise
            except OSError:
                if wait is None:
                    raise
            time.sleep(wait)

    def start_run(self, run_id):
        return self.call("start_run", again=True, run_id=run_id)

    def save_files(self, run_id, changed, gone):
        self.call("save_files", again=True, run_id=run_id, changed=changed, gone=gone)

    def keep_history(self, run_id, old, changed):
        self.call("keep_history", run_id=run_id, old=old, changed=changed)

    def end_run(self, run_id, next_run, new_problem=None):
        self.call("end_run", again=True, run_id=run_id, next_run=next_run.isoformat(), new_problem=new_problem)

    def seen(self, is_test, auto_time, mailbox, problem):
        self.call("server_seen", is_test=is_test, auto_time=auto_time, new_mailbox=mailbox, new_problem=problem)

    def read_file(self, name):
        return self.call("read_file", again=True, file_name=name)

    def read_mailboxes(self):
        return self.call("read_mailboxes", again=True)

    def save_mailbox(self, who, mailbox, last_id):
        self.call("save_mailbox", again=True, for_user=who, new_mailbox=mailbox, last_id=last_id)

    def start_sign_in(self, state, verifier, who):
        self.call("start_sign_in", new_state=state, new_verifier=verifier, for_user=who)

    def end_sign_in(self, state):
        return self.call("end_sign_in", old_state=state)

    def share(self, table, key, rows):
        """Make a table online the same as these rows."""
        new = {r[key]: r for r in rows}
        old = self.shared.pop(table, None)  # if this fails half way, look again next time
        if old is None:
            found, fields = [], ",".join(rows[0]) if rows else key
            while page := self.data(f"{table}?select={fields}&order={key}&limit=1000&offset={len(found)}"):
                found += page  # Supabase returns long lists in parts
            old = {r[key]: r for r in found}
        changed = [r for r in new.values() if r != old.get(r[key])]
        for i in range(0, len(changed), 500):
            self.data(f"{table}?on_conflict={key}", "POST", changed[i:i + 500], "resolution=merge-duplicates,return=minimal")
        gone = sorted(old.keys() - new.keys())
        for i in range(0, len(gone), 50):
            ids = ",".join('"' + g.replace("\\", "\\\\").replace('"', '\\"') + '"' for g in gone[i:i + 50])
            self.data(f"{table}?{key}=in.({quote(ids, safe=',')})", "DELETE")
        self.shared[table] = new

    def requests(self):
        """What people asked for on the website's Today page."""
        return self.data("wishes?select=key,request_id,request&request=not.is.null")

    def finish(self, row):
        """Unless someone asked for something else in the meantime."""
        self.data(f"wishes?key=eq.{quote(row['key'], safe='')}&request_id=eq.{row['request_id']}", "PATCH", {"request": None})

    def next_request(self):
        """The next thing asked for on the People, Templates or Settings page. The database forgets the contents right away."""
        return self.data("rpc/next_request", "POST", {})

    def answer(self, request_id, answer):
        self.call("answer_request", again=True, request_id=request_id, new_answer=answer)

    def due(self):
        """Mails that are due, and those that were already taken but not finished."""
        return self.data(f"mails?select=id,kind,recipients,cc,subject,message,send_at,status,from_user&send_at=lte.{utc_now()}&order=send_at&or="
                         f"(status.eq.waiting,and(status.eq.sending,taken_by.eq.{self.name}))")

    def waiting(self):
        """Mails that are not due yet."""
        return self.data("mails?select=id,kind,subject,recipients,cc,send_at&status=eq.waiting&order=send_at")

    def take(self, mail_id):
        """The mail with any last changes. None if it was cancelled, or moved to later just before."""
        rows = self.data(f"mails?id=eq.{mail_id}&status=eq.waiting&send_at=lte.{utc_now()}", "PATCH",
                         {"status": "sending", "taken_by": self.name}, "return=representation")
        return rows[0] if rows else None

    def report(self, mail_id, result):
        self.data(f"mails?id=eq.{mail_id}", "PATCH", result)

    def cancelled(self, mail_ids):
        rows = self.data(f"mails?select=id&status=eq.cancelled&id=in.({','.join(mail_ids)})") if mail_ids else []
        return {r["id"] for r in rows}
