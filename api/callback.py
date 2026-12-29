"""Microsoft sends people back to here after signing in."""
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
import web


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        web.reply(self, web.callback)

    do_POST = do_GET

    def log_message(self, *_):  # the address can hold a sign-in code
        pass
