"""Wakes up the program: it sends what is due and answers the website."""
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
import web


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        web.reply(self, web.run)

    do_GET = do_POST

    def log_message(self, *_):  # the address can hold a sign-in code
        pass
