"""The three addresses of the online program. Each function gets a request and gives back (status, headers, value)."""
import json
import os
import traceback
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qsl, urlsplit

import cloud
import database

COOKIE = "hr_wishes_sign_in"


def bearer(headers):
    return (headers.get("Authorization") or "").removeprefix("Bearer ").strip()


def ask(function, body, token=""):
    """A question to the database with the visitor's own rights."""
    try:
        return cloud.site().ask("/rest/v1/rpc/" + function, "POST", body, token=token)
    except database.Refused:
        return None


def run(method, _path, headers):
    """Called by the timer in the database, and by the website right after someone asked for something."""
    if method != "POST":
        return 405, {}, {"error": "Use POST."}
    key, token = headers.get("X-Run-Key"), bearer(headers)
    person = bool(token) and ask("my_role", {}, token) == "sender"
    if not person and not (key and ask("may_run", {"given": key}) is True):
        return 401, {}, {"error": "Please log in again."}
    return 200, {}, {"did": cloud.run(25 if person else 0)}


def connect(method, _path, headers):
    if method != "POST":
        return 405, {}, {"error": "Use POST."}
    token = bearer(headers)
    if not token or ask("is_owner", {}, token) is not True:
        return 403, {}, {"error": "Only someone who may open Settings can connect the mailbox."}
    if not all(os.environ.get(k) for k in ("MICROSOFT_TENANT", "MICROSOFT_CLIENT", "MICROSOFT_SECRET")):
        return 409, {}, {"error": "The app's IDs and key for Microsoft are not filled in yet."}
    address, state = cloud.start_connecting()
    return 200, {"Set-Cookie": cookie(state, 600)}, {"address": address}


def callback(method, path, headers):
    """Microsoft sends the person back to here after signing in."""
    if method != "GET":
        return 405, {}, {"error": "Use GET."}
    try:
        saved = SimpleCookie(headers.get("Cookie") or "").get(COOKIE)
    except CookieError:
        saved = None
    word = cloud.finish_connecting(dict(parse_qsl(urlsplit(path).query)), saved.value if saved else "")
    return 303, {"Set-Cookie": cookie("", 0), "Location": "/?mailbox=" + word}, None


def cookie(value, seconds):
    secure = "; Secure" if os.environ["SITE_URL"].startswith("https:") else ""
    return f"{COOKIE}={value}; Path=/api/callback; Max-Age={seconds}; HttpOnly; SameSite=Lax{secure}"


def reply(handler, function):
    """Runs one of these for an http.server handler."""
    length = int(handler.headers.get("Content-Length") or 0)
    if length:
        handler.rfile.read(min(length, 100_000))  # nothing in it is used
    try:
        status, headers, value = function(handler.command, handler.path, handler.headers)
    except Exception:
        traceback.print_exc()
        status, headers, value = 503, {}, {"error": "HR Wishes could not do this right now. Try again in a minute."}
    data = b"" if value is None else json.dumps(value).encode()
    handler.send_response(status)
    for name, text in {"Content-Type": "application/json", "Content-Length": str(len(data)), "Cache-Control": "no-store", **headers}.items():
        handler.send_header(name, text)
    handler.end_headers()
    handler.wfile.write(data)
