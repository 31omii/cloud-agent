import sqlite3
from functools import partial
from http.client import HTTPConnection
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from .inspection import SetupError, inspect_project


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def verify(item, log):
    recipe = inspect_project(item)
    if (
        item.install_commands
        or item.required_services
        or item.migration_commands != recipe["migrate"]
        or item.startup_commands != recipe["start"]
        or item.dev_server_port != recipe["port"]
    ):
        raise SetupError(
            "Practice settings differ from the built-in fixture. Apply the suggested settings."
        )
    with TemporaryDirectory() as directory:
        log("Created a clean temporary practice workspace.")
        if recipe["migrate"]:
            db = sqlite3.connect(Path(directory) / "shop.sqlite3")
            try:
                db.execute("CREATE TABLE cart (id INTEGER PRIMARY KEY)")
                if db.execute("SELECT COUNT(*) FROM cart").fetchone() != (0,):
                    raise SetupError("The practice database did not start with an empty cart.")
            finally:
                db.close()
            log("Applied the practice cart migration to a fresh SQLite database.")
        page = "<h1>" + recipe["kind"] + "</h1>"
        (Path(directory) / "index.html").write_text(page, encoding="utf-8")
        handler = partial(QuietHandler, directory=directory)
        with HTTPServer(("127.0.0.1", 0), handler) as server:
            server.timeout = 4
            thread = Thread(target=server.handle_request, daemon=True)
            thread.start()
            client = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
            try:
                client.request("GET", "/")
                result = client.getresponse()
                if result.status != 200 or result.read().decode() != page:
                    raise SetupError("Practice page did not return the expected content.")
            finally:
                client.close()
                thread.join(timeout=5)
        log("Local HTTP 200 and page content verified on a temporary loopback port.")
    log("Removed practice files and closed the temporary server.")
    return item.repository + ":v1"
