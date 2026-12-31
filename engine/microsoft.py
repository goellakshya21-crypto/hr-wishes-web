"""Sends mails through Microsoft 365, each from the mailbox of the person who sends it.

Everyone signs in once on Microsoft's own page. This app only gets a token that may send mail from that one mailbox. It is
kept in the database's vault, and Microsoft gives a new one each time it is used. "who" is the id of a person's login.
"""
import base64
import hashlib
import http.client
import json
import os
import secrets
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlencode

LOGIN = os.environ.get("MICROSOFT_LOGIN", "https://login.microsoftonline.com")
GRAPH = os.environ.get("MICROSOFT_GRAPH", "https://graph.microsoft.com/v1.0")
SCOPES = "offline_access https://graph.microsoft.com/User.Read https://graph.microsoft.com/Mail.Send"
SECONDS_BETWEEN = 2.1  # Microsoft takes at most 30 mails a minute from one mailbox
TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}

PEOPLE = {}  # {who: {email, mailbox}}, everyone who may send. mailbox: id, address, refresh (the token), at, checked, problem
KEEP = lambda who, mailbox, last_id: None  # saves it
TOKENS = {}  # {mailbox id: (the short-lived token of this moment, until)}
LAST = {}  # {who: when their last mail went out}
WAIT = {}  # {who: Microsoft asked to wait until then}


class NotConnected(Exception):
    """There is no working sign-in. Nothing was sent."""


class Busy(Exception):
    """Microsoft cannot take it right now. Nothing was sent."""


class Refused(Exception):
    """Microsoft does not take this mail. Nothing was sent."""


class NotCertain(Exception):
    """The answer never came, so it may have been sent."""


class Answer(Exception):
    def __init__(self, status, found, wait):
        self.status, self.wait = status, wait
        error = found.get("error") if isinstance(found, dict) else None
        self.code = error.get("code", "") if isinstance(error, dict) else str(error or "")
        self.text = str(error.get("message", "") if isinstance(error, dict) else (found or {}).get("error_description", ""))
        super().__init__(f"{status} {self.code} {self.text}"[:300])


def ask(address, body=None, form=None, token=""):
    """Raises Answer when Microsoft says no, Busy when it was never reached, and NotCertain when the answer got lost."""
    headers = {"User-Agent": "hr-wishes", "Accept": "application/json"}
    data = None
    if form is not None:
        data, headers["Content-Type"] = urlencode(form).encode(), "application/x-www-form-urlencoded"
    elif body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        with urllib.request.urlopen(urllib.request.Request(address, data, headers), timeout=60) as reply:
            text = reply.read()
    except urllib.error.HTTPError as error:
        try:
            found = json.loads(error.read())
        except (ValueError, OSError, http.client.HTTPException):
            found = {}
        wait = error.headers.get("Retry-After") or ""
        raise Answer(error.code, found, int(wait) if wait.isdigit() else 0) from None
    except urllib.error.URLError as error:  # raised before everything was handed over
        raise Busy(f"Microsoft could not be reached ({error.reason}).") from None
    except (OSError, http.client.HTTPException) as error:
        raise NotCertain(str(error)) from None
    try:
        return json.loads(text) if text else {}
    except ValueError:
        return {}


# ---------- the sign-in ----------

def mailbox(who):
    return PEOPLE.get(who, {}).get("mailbox") or {}


def connected(who):
    return bool(mailbox(who).get("refresh"))


def ready(who):
    """Whether a mail from this mailbox can go out right now."""
    return connected(who) and WAIT.get(who, 0) <= time.monotonic()


def problem(who):
    return mailbox(who).get("problem") or ("" if connected(who) else "No mailbox is connected.")


def update(who, **changes):
    last_id = mailbox(who)["id"]
    PEOPLE[who]["mailbox"] = mailbox(who) | changes
    KEEP(who, mailbox(who), last_id)


def token_request(**form):
    return ask(f"{LOGIN}/{os.environ['MICROSOFT_TENANT']}/oauth2/v2.0/token", form={
        "client_id": os.environ["MICROSOFT_CLIENT"], "client_secret": os.environ["MICROSOFT_SECRET"], "scope": SCOPES, **form})


def pause(who, seconds):
    WAIT[who] = max(WAIT.get(who, 0), time.monotonic() + seconds)


def sign_in(who):
    """A token for the next hour."""
    box = mailbox(who)
    value, until = TOKENS.get(box.get("id"), ("", 0))
    if time.monotonic() < until:
        return value
    if not box.get("refresh"):
        raise NotConnected("No mailbox is connected.")
    try:
        found = token_request(grant_type="refresh_token", refresh_token=box["refresh"])
    except (Busy, NotCertain):
        pause(who, 60)
        raise Busy("Microsoft did not answer.") from None
    except Answer as error:
        if error.status == 429 or error.status >= 500:
            pause(who, error.wait or 60)
            raise Busy("Microsoft is busy.") from None
        if error.code == "invalid_grant":  # the password was changed, the access was taken away, or it was not used for 90 days
            update(who, refresh="", problem=f"Microsoft no longer accepts the sign-in of {box['address']}, so its mails wait. Connect that mailbox again.")
            raise NotConnected("The mailbox has to be connected again.") from None
        pause(who, 600)
        if error.code == "invalid_client":
            text = "Microsoft does not accept the app's key. It is wrong or has expired, so mails wait. Ask IT for a new one."
        else:
            text = f"Microsoft does not let the app sign in ({error.code}), so mails wait."
        if box.get("problem") != text:
            update(who, problem=text)
        raise NotConnected(text) from None
    TOKENS[box["id"]] = found["access_token"], time.monotonic() + int(found["expires_in"]) - 300
    update(who, refresh=found.get("refresh_token") or box["refresh"], checked=str(date.today()), problem="")
    return found["access_token"]


def check_daily():
    """So a sign-in that stopped working is noticed before there is a mail to send."""
    for who in PEOPLE:
        if ready(who) and mailbox(who).get("checked") != str(date.today()):
            TOKENS.pop(mailbox(who)["id"], None)
            try:
                sign_in(who)
            except NotConnected:
                pass
            except Busy:
                return  # the others are looked at in the next run


# ---------- connecting a mailbox ----------

def sign_in_address(state, verifier, back):
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return f"{LOGIN}/{os.environ['MICROSOFT_TENANT']}/oauth2/v2.0/authorize?" + urlencode({
        "client_id": os.environ["MICROSOFT_CLIENT"], "response_type": "code", "redirect_uri": back, "response_mode": "query",
        "scope": SCOPES, "state": state, "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account"})


def connect(code, verifier, back):
    """Exchange the code from Microsoft's page for a sign-in. Returns the mailbox, or None if Microsoft did not give one."""
    found = token_request(grant_type="authorization_code", code=code, redirect_uri=back, code_verifier=verifier)
    me = ask(f"{GRAPH}/me?$select=mail,userPrincipalName", token=found["access_token"])
    address = me.get("mail") or me.get("userPrincipalName")
    if not address or not found.get("refresh_token"):
        return None
    return {"id": secrets.token_hex(8), "address": address, "refresh": found["refresh_token"], "at": datetime.now().isoformat(timespec="minutes"),
            "checked": str(date.today()), "problem": ""}


# ---------- sending ----------

def picture(cid, name, content):
    return {"@odata.type": "#microsoft.graph.fileAttachment", "name": name, "contentType": TYPES[Path(name).suffix.lower()],
            "contentId": cid, "isInline": True, "contentBytes": base64.b64encode(content).decode()}


def send(email, who):
    if not connected(who):
        raise NotConnected(problem(who))
    if not ready(who):
        raise Busy("Microsoft asked to wait.")
    token = sign_in(who)
    people = lambda addresses: [{"emailAddress": {"address": a}} for a in addresses]
    body = {"saveToSentItems": True, "message": {
        "subject": email["subject"], "body": {"contentType": "HTML", "content": email["html"]},
        "toRecipients": people([email["to"]]), "ccRecipients": people(email.get("cc") or []),
        "attachments": [picture(cid, *file) for cid, file in email["inline"].items()]}}
    time.sleep(max(0, LAST.get(who, 0) + SECONDS_BETWEEN - time.monotonic()))
    LAST[who] = time.monotonic()
    try:
        ask(f"{GRAPH}/me/sendMail", body, token=token)  # 202 means that Microsoft has it and delivers it
    except Busy:
        pause(who, 60)
        raise
    except Answer as error:
        if error.status == 401:  # the token was taken back; the next try signs in again
            TOKENS.pop(mailbox(who)["id"], None)
            pause(who, 20)
            raise Busy("Microsoft wants a new sign-in first.") from None
        if error.status in (429, 503) or error.code in ("ErrorExceededMessageLimit", "ErrorMessageThrottled", "ApplicationThrottled"):
            pause(who, error.wait or 60)
            raise Busy("Microsoft is busy or the mailbox has reached its limit for now.") from None
        if error.status >= 500 or error.status == 408:
            raise NotCertain(str(error)) from None
        if error.status in (403, 404):  # about the mailbox, not about this mail
            text = f"Microsoft does not let {mailbox(who)['address']} send ({error.code}), so its mails wait. Ask IT."
            pause(who, 600)
            if mailbox(who).get("problem") != text:
                update(who, problem=text)
            raise NotConnected(text) from None
        raise Refused(f"Microsoft did not take it: {error.text or error.code or error.status}"[:200]) from None
