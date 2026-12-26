import contextlib
import http.client
import io
import json
import re
import socket
import threading
import unittest
from unittest import mock

from panel import limits, recorder, server
from panel.config import defaults, refresh, save
from panel.tests.logs import claude, write
from panel.tests.test_setup import NOW, Home


class Running(Home):
    def setUp(self):
        super().setUp()
        self.add_logs("website", "api")
        self.settings = {**defaults(self.paths), "title": "Mine"}
        self.record()
        self.panel = server.Panel(self.paths, self.settings, clock=lambda: NOW)
        self.http = server.serve(self.panel, 0)
        self.port = self.http.server_address[1]
        thread = threading.Thread(target=self.http.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.path = "/" + self.panel.key

    def record(self):
        refresh(self.paths, self.settings, NOW, claude=False)

    def request(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request(method, path, body, {name.replace("_", "-"): value for name, value in headers.items()})
        reply = connection.getresponse()
        return reply, reply.read().decode()

    def post(self, data, body=None, **headers):
        headers = {"Origin": f"http://127.0.0.1:{self.port}", "Content_Type": "application/json", **headers}
        reply, text = self.request("POST", self.path, body or json.dumps(data), **headers)
        return reply.status, json.loads(text)

    def view(self, name, **options):
        status, data = self.post({"op": "view", "name": name, **options})
        self.assertEqual(status, 200, data)
        return data


class Access(Running):
    def test_only_the_right_address(self):
        reply, first = self.request("GET", self.path)
        self.assertEqual(reply.status, 200)
        for path in ("/", "/wrong", self.path + "/x", self.path + "?a=1", self.path[:-1], "/%C3%A9"):
            self.assertEqual(self.request("GET", path)[0].status, 404, path)
        for host in ("evil.example", f"evil.example:{self.port}", "127.0.0.1", "127.0.0.1:1", ""):
            self.assertEqual(self.request("GET", self.path, Host=host)[0].status, 404, host)
        self.assertEqual(self.request("GET", self.path, Host=f"localhost:{self.port}")[0].status, 200)

    def test_headers(self):
        nonces = set()
        for _ in range(2):
            reply, page = self.request("GET", self.path)
            policy = reply.getheader("Content-Security-Policy")
            nonce, = set(re.findall(r"'nonce-([^']+)'", policy))
            self.assertIn(f'<script nonce="{nonce}">', page)
            nonces.add(nonce)
        self.assertEqual(len(nonces), 2)
        self.assertIn("default-src 'none'", policy)
        self.assertNotIn("http", policy)
        self.assertNotIn("unsafe", policy)
        self.assertEqual([reply.getheader(name) for name in ("Cache-Control", "Referrer-Policy", "X-Content-Type-Options")],
                         ["no-store", "no-referrer", "nosniff"])

    def test_posts_from_elsewhere(self):
        view = {"op": "view", "name": "overview"}
        for headers in ({"Origin": "http://evil.example"}, {"Origin": "null"}, {"Origin": f"http://localhost:{self.port}"},
                        {"Content_Type": "text/plain"}):
            self.assertEqual(self.post(view, **headers)[0], 403, headers)
        self.assertEqual(self.request("POST", self.path, "{}", Content_Type="application/json")[0].status, 403)
        self.assertEqual(self.request("POST", "/wrong", "{}")[0].status, 404)

    def test_wrong_requests(self):
        for body in ("no json", "[]", '{"op": "x"}', '{"op": "view"}', '{"op": "view", "name": "x"}', "[" * 5000,
                     '{"op": "view", "name": "time", "month": "2026-13"}', '{"op": "view", "name": "time", "month": 5}',
                     json.dumps({"op": "x" * 100_001}), '{"op": "export"}', '{"op": ["view"]}'):
            status, data = self.post(None, body)
            self.assertEqual((status, list(data)), (400, ["error"]), body[:60])

    def test_unexpected_error_tells_nothing(self):
        with mock.patch.object(self.panel, "overview", side_effect=RuntimeError("/secret/path")), \
                contextlib.redirect_stderr(io.StringIO()) as log:
            status, data = self.post({"op": "view", "name": "overview"})
        self.assertEqual(status, 500)
        self.assertNotIn("secret", json.dumps(data) + log.getvalue())
        self.assertIn("RuntimeError", log.getvalue())

    def test_bound_to_this_computer(self):
        self.assertEqual(self.http.server_address[0], "127.0.0.1")

    def test_key(self):
        self.assertGreaterEqual(len(self.panel.key), 22)
        self.assertEqual(self.paths.key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(server.Panel(self.paths, self.settings).key, self.panel.key)
        self.paths.key.write_text("")
        self.assertGreaterEqual(len(server.Panel(self.paths, self.settings).key), 22)


class Views(Running):
    def test_overview(self):
        db = recorder.connect(self.paths.database)
        limits.store(db, "claude", [(limits.WEEK, 62, NOW + 3 * 86400)], NOW)
        db.close()
        data = self.view("overview")
        self.assertEqual({k: data[k] for k in ("at", "title", "timezone", "demo", "agents")},
                         {"at": NOW, "title": "Mine", "timezone": "Europe/London", "demo": False, "agents": ["claude"]})
        self.assertEqual(data["recorder"], {"at": NOW, "late": False, "failed": False, "unreadable": 0})
        self.assertEqual([(r["agent"], r["left"]) for r in data["limits"]], [("claude", 62)])
        self.assertEqual([r["project"] for r in data["progress"]], ["api", "website"])
        self.assertEqual(data["time"][0], {"project": "api", "today": .01, "week": .01, "total": .01})

    def test_seven_days_with_today(self):
        write(self.home / ".claude/projects/p/old.jsonl", [
            claude(NOW - days * 86400 + second, session="old", folder=str(self.home / "website"))
            for days in (8, 7, 6) for second in range(0, 3601, 300)])
        self.record()
        row = next(r for r in self.view("overview")["time"] if r["project"] == "website")
        self.assertEqual((row["today"], row["week"], row["total"]), (.01, 1.01, 3.01))

    def test_time_page_and_export(self):
        data = self.view("time")
        self.assertEqual((data["month"], data["months"], data["open"]), ("2026-12", ["2026-12"], True))
        self.assertEqual(data["totals"], {"work": .02, "session": .04})
        chosen = {"op": "export", "month": "2026-12", "revision": data["revision"], "projects": None}
        status, file = self.post(chosen)
        self.assertEqual((status, file["name"], file["hours"]), (200, "agent-time-2026-12.csv", .02))
        self.assertIsNone(self.view("time")["changed"])
        write(self.home / ".claude/projects/p/website-home.jsonl", [claude(NOW - s, session="n", folder=str(self.home / "website"))
                                                                    for s in range(3600, 0, -300)])
        self.record()
        fresh = self.view("time")
        self.assertNotEqual(fresh["revision"], data["revision"])
        self.assertEqual(fresh["changed"]["exported"], .02)
        self.assertEqual(self.post(chosen)[1]["hours"], .02)  # exactly the hours that were shown
        for wrong in ({"revision": "x"}, {"revision": None}, {"month": "2026-11"}, {"projects": []}, {"projects": ["x"]}):
            self.assertEqual(self.post({**chosen, **wrong})[0], 400, wrong)

    def test_earlier_months(self):
        write(self.home / ".claude/projects/p/old.jsonl", [claude(NOW - 60 * 86400, session="old")])
        self.record()
        data = self.view("time", month="2026-11")
        self.assertEqual((data["months"], data["open"], data["projects"]), (["2026-12", "2026-11", "2026-10"], False, []))

    def test_broken_database(self):
        self.paths.database.write_bytes(b"not a database" * 100)
        self.assertEqual(self.request("GET", self.path)[0].status, 200)
        with contextlib.redirect_stderr(io.StringIO()):
            for name in ("overview", "time"):
                data = self.view(name)
                self.assertEqual((data["recorder"]["at"], data["recorder"]["failed"]), (None, True))
            self.assertEqual(data["projects"], [])
            self.assertEqual(self.post({"op": "refresh"})[0], 500)

    def test_refresh_asks_claude_once(self):
        answer = ("ok", [(limits.WEEK, 60, 0)])
        with mock.patch("panel.limits.ask_claude", return_value=answer) as question:
            for _ in range(2):
                status, data = self.post({"op": "refresh"})
                self.assertEqual((status, list(data)), (200, ["message"]))
            self.view("overview")
        self.assertEqual(question.call_count, 1)

    def test_view_never_waits_for_claude(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def slow(_):
            release.wait(10)
            return "no current reading", []
        with mock.patch("panel.limits.ask_claude", side_effect=slow) as question:
            thread = threading.Thread(target=self.panel.refresh)
            thread.start()
            while not question.call_count:
                pass
            self.assertEqual(self.view("overview")["agents"], ["claude"])
            self.assertTrue(thread.is_alive())
            release.set()
            thread.join()


class Start(Home):
    def test_port_in_use(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            port = taken.getsockname()[1]
            save(self.paths.config, {**defaults(self.paths), "port": port})
            self.assertEqual(self.run_panel(), 1)
        self.assertIn(f"Port {port} is in use", self.said[-1])
        self.assertIn(str(self.paths.config), self.said[-1])

    def test_start_and_end(self):
        self.add_logs("website")
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        save(self.paths.config, {**defaults(self.paths), "port": port, "claude_limits": False})
        with mock.patch("http.server.ThreadingHTTPServer.serve_forever", side_effect=KeyboardInterrupt), \
                mock.patch.object(server.Panel, "keep_recording"):
            self.assertEqual(self.run_panel(), 0)
        self.assertIn(f"Open http://127.0.0.1:{port}/{self.paths.key.read_text()}", self.text)

    def test_a_failing_refresh_does_not_end_the_panel(self):
        panel = server.Panel(self.paths, defaults(self.paths))
        waits = iter([False, False, True])
        with mock.patch.object(panel, "refresh", side_effect=OSError("/secret")) as refresh_, \
                contextlib.redirect_stderr(io.StringIO()) as log:
            panel.keep_recording(mock.Mock(wait=lambda _: next(waits)))
        self.assertEqual(refresh_.call_count, 3)
        self.assertNotIn("secret", log.getvalue())


if __name__ == "__main__":
    unittest.main()
