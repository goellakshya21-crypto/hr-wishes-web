"""Sends mails through Microsoft 365, from the mailbox someone connected on the Settings page.

The person signs in on Microsoft's own page. This app only gets a token that may send mail from that one mailbox. It is
kept in the database's vault, and Microsoft gives a new one each time it is used.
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
from urllib.parse import urlencode

LOGIN = os.environ.get("MICROSOFT_LOGIN", "https://login.microsoftonline.com")
GRAPH = os.environ.get("MICROSOFT_GRAPH", "https://graph.microsoft.com/v1.0")
SCOPES = "offline_access https://graph.microsoft.com/User.Read https://graph.microsoft.com/Mail.Send"
SECONDS_BETWEEN = 2.1  # Microsoft takes at most 30 mails a minute from one mailbox
TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}

MAILBOX = {}  # the connected mailbox: id, address, refresh (the token), at, checked, problem
KEEP = lambda mailbox, last_id: None  # saves it
TOKEN = {}  # the short-lived token of this moment: for (the mailbox id), value, until
LAST = [0.0]  # when the last mail went out
WAIT = [0.0]  # Microsoft asked to wait until then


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
        pause(60)
        raise Busy(f"Microsoft could not be reached ({error.reason}).") from None
    except (OSError, http.client.HTTPException) as error:
        raise NotCertain(str(error)) from None
    try:
        return json.loads(text) if text else {}
    except ValueError:
        return {}


# ---------- the sign-in ----------

def connected(config):
    return bool(MAILBOX.get("refresh")) and MAILBOX["address"].lower() == config["sender_email"].lower()


def problem(config):
    if not MAILBOX.get("refresh"):
        return MAILBOX.get("problem") or "No mailbox is connected yet, so mails wait. Connect it on Settings."
    if not connected(config):
        return "Another mailbox is connected than the one on Settings, so mails wait. Connect it again on Settings."
    return MAILBOX.get("problem", "")


def update(**changes):
    global MAILBOX
    last_id = MAILBOX["id"]
    MAILBOX = MAILBOX | changes
    KEEP(MAILBOX, last_id)


def token_request(**form):
    return ask(f"{LOGIN}/{os.environ['MICROSOFT_TENANT']}/oauth2/v2.0/token", form={
        "client_id": os.environ["MICROSOFT_CLIENT"], "client_secret": os.environ["MICROSOFT_SECRET"], "scope": SCOPES, **form})


def pause(seconds):
    WAIT[0] = max(WAIT[0], time.monotonic() + seconds)


def sign_in():
    """A token for the next hour."""
    if TOKEN.get("for") == MAILBOX.get("id") and time.monotonic() < TOKEN.get("until", 0):
        return TOKEN["value"]
    if not MAILBOX.get("refresh"):
        raise NotConnected("No mailbox is connected.")
    try:
        found = token_request(grant_type="refresh_token", refresh_token=MAILBOX["refresh"])
    except NotCertain:
        pause(60)
        raise Busy("Microsoft did not answer.") from None
    except Answer as error:
        if error.status == 429 or error.status >= 500:
            pause(error.wait or 60)
            raise Busy("Microsoft is busy.") from None
        if error.code == "invalid_grant":  # the password was changed, the access was taken away, or it was not used for 90 days
            update(refresh="", problem="Microsoft no longer accepts the sign-in of the mailbox, so mails wait. Connect it again on Settings.")
            raise NotConnected("The mailbox has to be connected again.") from None
        pause(600)
        if error.code == "invalid_client":
            text = "Microsoft does not accept the app's key. It is wrong or has expired, so mails wait. Ask IT for a new one."
        else:
            text = f"Microsoft does not let the app sign in ({error.code}), so mails wait."
        if MAILBOX.get("problem") != text:
            update(problem=text)
        raise NotConnected(text) from None
    TOKEN.clear()
    TOKEN.update({"for": MAILBOX["id"], "value": found["access_token"], "until": time.monotonic() + int(found["expires_in"]) - 300})
    update(refresh=found.get("refresh_token") or MAILBOX["refresh"], checked=str(date.today()), problem="")
    return found["access_token"]


def check_daily():
    """So a sign-in that stopped working is noticed before there is a mail to send."""
    if MAILBOX.get("refresh") and MAILBOX.get("checked") != str(date.today()) and time.monotonic() > WAIT[0]:
        TOKEN.clear()
        try:
            sign_in()
        except (NotConnected, Busy):
            pass


# ---------- connecting a mailbox ----------

def sign_in_address(state, verifier, back):
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return f"{LOGIN}/{os.environ['MICROSOFT_TENANT']}/oauth2/v2.0/authorize?" + urlencode({
        "client_id": os.environ["MICROSOFT_CLIENT"], "response_type": "code", "redirect_uri": back, "response_mode": "query",
        "scope": SCOPES, "state": state, "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account"})


def connect(code, verifier, back, wanted):
    """Exchange the code from Microsoft's page for a sign-in. Returns the mailbox, or None if it is not the wanted one."""
    found = token_request(grant_type="authorization_code", code=code, redirect_uri=back, code_verifier=verifier)
    me = ask(f"{GRAPH}/me?$select=mail,userPrincipalName", token=found["access_token"])
    if wanted.lower() not in {str(me.get(k) or "").lower() for k in ("mail", "userPrincipalName")} or not found.get("refresh_token"):
        return None
    return {"id": secrets.token_hex(8), "address": wanted, "refresh": found["refresh_token"], "at": datetime.now().isoformat(timespec="minutes"),
            "checked": str(date.today()), "problem": ""}


# ---------- sending ----------

def picture(cid, path):
    return {"@odata.type": "#microsoft.graph.fileAttachment", "name": path.name, "contentType": TYPES[path.suffix.lower()],
            "contentId": cid, "isInline": True, "contentBytes": base64.b64encode(path.read_bytes()).decode()}


def send(email, config):
    if not connected(config):
        raise NotConnected(problem(config))
    if time.monotonic() < WAIT[0]:
        raise Busy("Microsoft asked to wait.")
    token = sign_in()
    people = lambda addresses: [{"emailAddress": {"address": a}} for a in addresses]
    body = {"saveToSentItems": True, "message": {
        "subject": email["subject"], "body": {"contentType": "HTML", "content": email["html"]},
        "toRecipients": people([email["to"]]), "ccRecipients": people(email.get("cc") or []),
        "attachments": [picture(cid, path) for cid, path in email["inline"].items()]}}
    time.sleep(max(0, LAST[0] + SECONDS_BETWEEN - time.monotonic()))
    LAST[0] = time.monotonic()
    try:
        ask(f"{GRAPH}/me/sendMail", body, token=token)  # 202 means that Microsoft has it and delivers it
    except Answer as error:
        if error.status == 401:  # the token was taken back; the next try signs in again
            TOKEN.clear()
            pause(20)
            raise Busy("Microsoft wants a new sign-in first.") from None
        if error.status in (429, 503) or error.code in ("ErrorExceededMessageLimit", "ErrorMessageThrottled", "ApplicationThrottled"):
            pause(error.wait or 60)
            raise Busy("Microsoft is busy or the mailbox has reached its limit for now.") from None
        if error.status >= 500 or error.status == 408:
            raise NotCertain(str(error)) from None
        if error.status in (403, 404):  # about the mailbox, not about this mail
            text = f"Microsoft does not let this mailbox send ({error.code}), so mails wait. Ask IT."
            pause(600)
            if MAILBOX.get("problem") != text:
                update(problem=text)
            raise NotConnected(text) from None
        raise Refused(f"Microsoft did not take it: {error.text or error.code or error.status}"[:200]) from None
