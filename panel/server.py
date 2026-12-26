"""The panel's local server: the page, its data, and nothing for anybody without the key in the address."""

import contextlib
import datetime
import hashlib
import html
import http.server
import json
import os
import re
import secrets
import socketserver
import sqlite3
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from zoneinfo import ZoneInfo

from panel import config, export, hours, limits, recorder

WEB = Path(__file__).with_name("web")
SCRIPTS = ("core.js", "overview.js", "time.js")  # the last one starts the page
RECORD_EVERY = 300
KEEP = 60  # seconds for which hours of all time are not worked out again
BODY = 100_000


def _key(path):
    """The random part of the address, made once."""
    with contextlib.suppress(OSError, ValueError):
        key = path.read_text(encoding="ascii")
        if re.fullmatch(r"[\w-]{22,}", key):
            return key
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    key = secrets.token_urlsafe(24)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="ascii") as file:
        file.write(key)
    return key


class Panel:
    def __init__(self, paths, configuration, demo=False, clock=time.time):
        self.paths, self.configuration, self.demo, self.clock = paths, configuration, demo, clock
        self.timezone = ZoneInfo(configuration["timezone"])
        self.key = _key(paths.key)
        self.lock = threading.Lock()
        self.shown = OrderedDict()  # revision: (month, report, names) of the time pages that were shown
        self.totals = (None, None)  # when they were worked out, hours of all time

    def page(self, nonce):
        values = {"TITLE": html.escape(self.configuration["title"]), "ZONE": html.escape(self.configuration["timezone"]),
                  "NONCE": nonce, "DEMO": '<span class="badge">Demo data</span>' if self.demo else "",
                  "CSS": (WEB / "panel.css").read_text(encoding="utf-8"),
                  "JS": "".join((WEB / name).read_text(encoding="utf-8") for name in SCRIPTS)}
        page = (WEB / "index.html").read_text(encoding="utf-8")
        return re.sub(r"__([A-Z]+)__", lambda found: values[found[1]], page)

    # --- Recording ---
    def refresh(self):
        config.refresh(self.paths, self.configuration, self.clock())
        self.totals = (None, None)

    def keep_recording(self, stop):
        """Record at once and every five minutes. One failure never ends it; the pages tell when recording is late."""
        while True:
            try:
                self.refresh()
            except Exception as error:  # whatever it is, the next run may work
                print("Recording failed:", type(error).__name__, file=sys.stderr)
            if stop.wait(RECORD_EVERY):
                return

    # --- Data ---
    def answer(self, request):
        operation = request.get("op")
        if operation == "view" and request.get("name") in ("overview", "time"):
            return self.view(request)
        if operation == "export":
            return self.export(request)
        if operation == "refresh":
            if self.demo:
                return {"message": "Demo data does not change."}
            self.refresh()
            asks = any(self.configuration[f"{agent}_limits"] for agent in self.agents)
            return {"message": "Updated." + (" New limits are asked for every 10 minutes at most." if asks else "")}
        raise ValueError("Unknown request.")

    @property
    def agents(self):
        return [source.agent for source in self.paths.sources]

    def view(self, request):
        now = self.clock()
        answer = {"at": now, "title": self.configuration["title"], "timezone": self.configuration["timezone"],
                  "demo": self.demo, "agents": self.agents}
        make, empty = (self.overview, {"limits": [], "progress": [], "time": []}) if request["name"] == "overview" else (
            lambda connection, at: self.time(connection, at, request.get("month")), self.no_hours(now, request.get("month")))
        try:
            with contextlib.closing(recorder.connect(self.paths.database, readonly=True)) as connection:
                connection.execute("BEGIN")  # one state of the database for all questions
                return {**answer, "recorder": recorder.recorder_state(connection, now), **make(connection, now)}
        except sqlite3.Error as error:
            print("The database could not be read:", type(error).__name__, file=sys.stderr)
            broken = {"at": None, "late": True, "failed": True, "unreadable": 0}
            return {**answer, "recorder": broken, **empty}

    def overview(self, connection, now):
        chosen = self.configuration["projects"]
        return {"limits": limits.rows(connection, self.agents, now, self.configuration["claude_limits"]),
                "progress": hours.active(connection, now, chosen), "time": self.recent(connection, now)}

    def recent(self, connection, now):
        """Hours today, in seven days with today, and of all time, for the projects of the last seven days."""
        at, found = self.totals
        if at is None or not 0 <= now - at < KEEP:
            found = hours.report(connection, 0, now, self.timezone, self.configuration["projects"])["projects"]
            self.totals = now, found
        today = datetime.datetime.fromtimestamp(now, self.timezone).date()
        first = (today - datetime.timedelta(6)).isoformat()
        rows = [{"project": row["project"], "today": row["days"].get(today.isoformat(), 0), "total": row["work"],
                 "week": round(sum(h for day, h in row["days"].items() if day >= first), 2)} for row in found]
        return sorted((row for row in rows if row["week"]), key=lambda row: (-row["week"], row["project"]))

    def month_of(self, at):
        return datetime.datetime.fromtimestamp(at, self.timezone).strftime("%Y-%m")

    def no_hours(self, now, month):
        month = month or self.month_of(now)
        hours.month_bounds(month, self.timezone)
        return {"month": month, "months": [month], "open": month == self.month_of(now), "first": None, "projects": [],
                "totals": {"work": 0, "session": 0}, "unassigned": {"work": 0, "session": 0}, "changed": None, "revision": ""}

    def time(self, connection, now, month):
        """One month. The total is the sum of the projects, and so of the exported rows."""
        month = month or self.month_of(now)
        found = hours.report(connection, *hours.month_bounds(month, self.timezone), self.timezone, self.configuration["projects"])
        text = json.dumps([month, found["projects"], found["unassigned"]], sort_keys=True)
        revision = hashlib.sha256(text.encode()).hexdigest()[:20]
        names = hours.names(connection, self.configuration["projects"])
        with self.lock:
            self.shown[revision] = month, found, names
            self.shown.move_to_end(revision)
            while len(self.shown) > 60:
                self.shown.popitem(last=False)
        first, last = self.month_of(min(found["first"] or now, now)), self.month_of(now)
        months = [f"{year}-{number:02}" for year in range(int(last[:4]), int(first[:4]) - 1, -1) for number in range(12, 0, -1)]
        months = [m for m in months if first <= m <= last or m == month]
        return {"month": month, "months": months, "open": month == last, "first": found["first"],
                "projects": found["projects"], "unassigned": found["unassigned"],
                "totals": {key: round(sum(row[key] for row in found["projects"]), 2) for key in ("work", "session")},
                "changed": export.changed(connection, found, month, names), "revision": revision}

    def export(self, request):
        """The file with exactly the hours that were shown, kept in the database."""
        with self.lock:
            month, found, names = self.shown.get(str(request.get("revision")), (None, None, None))
        if month is None or month != request.get("month"):
            raise ValueError("These hours are no longer current. Open the export again.")
        projects = request.get("projects")
        result = export.build(found, month, projects)
        with contextlib.closing(recorder.connect(self.paths.database)) as connection:
            export.keep(connection, result, month, projects, self.clock(), names)
        return {key: result[key] for key in ("name", "csv", "hours")}


class Handler(http.server.BaseHTTPRequestHandler):
    server_version, sys_version = "panel", ""

    def log_message(self, *_):  # the address holds the key
        pass

    def origin(self):
        host = self.headers.get("Host", "")
        port = self.server.server_address[1]
        return "http://" + host if host in (f"127.0.0.1:{port}", f"localhost:{port}") else None

    def allowed(self):
        path = self.path.encode("utf-8", "replace")
        return bool(self.origin()) and secrets.compare_digest(path, b"/" + self.server.panel.key.encode())

    def respond(self, status, body, kind="application/json", nonce=""):
        body = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        policy = "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        if nonce:
            policy += f"; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; img-src data:; connect-src 'self'"
        self.send_response(status)
        for name, value in {"Content-Type": kind + "; charset=utf-8", "Content-Length": str(len(body)),
                            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                            "X-Content-Type-Options": "nosniff", "Content-Security-Policy": policy}.items():
            self.send_header(name, value)
        self.end_headers()
        with contextlib.suppress(ConnectionError):  # the browser closed the page meanwhile
            self.wfile.write(body)

    def do_GET(self):
        if not self.allowed():
            return self.respond(404, {"error": "Not found"})
        nonce = secrets.token_hex(16)
        self.respond(200, self.server.panel.page(nonce), "text/html", nonce)

    def do_POST(self):
        if not self.allowed():
            return self.respond(404, {"error": "Not found"})
        if self.headers.get("Origin") != self.origin() or self.headers.get_content_type() != "application/json":
            return self.respond(403, {"error": "Not allowed"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= BODY:
                raise ValueError("The request is too long.")
            try:
                request = json.loads(self.rfile.read(length))
            except (ValueError, RecursionError):
                raise ValueError("The request is not valid.") from None
            if not isinstance(request, dict):
                raise ValueError("The request is not valid.")
            self.respond(200, self.server.panel.answer(request))
        except ValueError as error:
            self.respond(400, {"error": str(error)})
        except Exception as error:  # no paths or details for the page
            print("A request failed:", type(error).__name__, file=sys.stderr)
            self.respond(500, {"error": "The panel could not do this."})


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):  # without the name look-up of HTTPServer, which can take long
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def serve(panel, port):
    """The server of a panel, bound to this computer only. Call serve_forever() to start it."""
    server = Server(("127.0.0.1", port), Handler)
    server.panel = panel
    return server
