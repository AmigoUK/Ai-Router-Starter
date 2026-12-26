import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from panel import server
from panel.__main__ import main
from panel.demo import demo
from panel.tests.logs import utc

NOW = utc(2026, 12, 25, 14)


class Demo(unittest.TestCase):
    def panel(self, now=NOW):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        paths, configuration = demo(Path(folder.name), now)
        return server.Panel(paths, configuration, demo=True, clock=lambda: now)

    def view(self, panel, name, **options):
        return panel.answer({"op": "view", "name": name, **options})

    def test_everything_has_something_to_show(self):
        panel = self.panel()
        data = self.view(panel, "overview")
        self.assertTrue(data["demo"])
        self.assertIn(">Demo data<", panel.page("x"))
        self.assertEqual({r["agent"]: r["status"] for r in data["limits"]}, {"claude": "ok", "codex": "too fast"})
        self.assertEqual({r["project"] for r in data["time"]}, {"website", "api", "mobile-app"})
        self.assertEqual(len(data["progress"]), 1)
        self.assertEqual(data["recorder"], {"at": NOW, "late": False, "failed": False, "unreadable": 0})
        self.assertGreater(sum(r["today"] for r in data["time"]), 0)
        for month in ("2026-12", "2026-11"):
            time = self.view(panel, "time", month=month)
            self.assertEqual(len(time["projects"]), 3)
            self.assertGreater(time["totals"]["session"], time["totals"]["work"])
        self.assertTrue(time["demo"])

    def test_same_time_same_figures(self):
        first, second = (self.view(self.panel(), "time") for _ in range(2))
        self.assertEqual(first, second)

    def test_just_after_midnight_on_the_first(self):
        data = self.view(self.panel(utc(2027, 1, 1, 0, 5)), "time")
        self.assertEqual(data["month"], "2027-01")
        self.assertTrue(data["projects"])

    def test_refresh_and_export(self):
        panel = self.panel()
        with mock.patch("subprocess.run") as run:
            self.assertIn("Demo", panel.answer({"op": "refresh"})["message"])
        run.assert_not_called()
        data = self.view(panel, "time")
        file = panel.answer({"op": "export", "month": data["month"], "revision": data["revision"], "projects": None})
        self.assertEqual(file["hours"], data["totals"]["work"])

    def test_command_touches_nothing_of_the_user(self):
        said, folders = [], []

        def look(running):
            folders.append(running.panel.paths.home)
            self.assertTrue(folders[0].is_dir())
            raise KeyboardInterrupt
        with mock.patch.dict(os.environ, {"HOME": "/nonexistent", "TZ": "UTC"}), mock.patch("subprocess.run") as run, \
                mock.patch.object(server.Server, "serve_forever", look):
            self.assertEqual(main(["--demo"], write=said.append), 0)
        run.assert_not_called()
        self.assertFalse(folders[0].exists())
        self.assertIn("http://127.0.0.1:", " ".join(said))
        self.assertIn("invented", " ".join(said))


if __name__ == "__main__":
    unittest.main()
