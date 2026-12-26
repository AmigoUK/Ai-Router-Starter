import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from panel import config, limits
from panel.__main__ import main
from panel.config import ConfigError, Paths, defaults, load, local_timezone, refresh, save
from panel.recorder import connect
from panel.tests.logs import claude, codex, codex_start, utc, write

NOW = utc(2026, 12, 25, 12)


class Home(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.paths = Paths(self.home, {"TZ": "Europe/London", "PATH": "/nowhere"})
        self.said = []
        for program in ("ask_claude", "ask_codex"):
            answer = (limits.NOT_FOUND, []) if program == "ask_claude" else []
            patcher = mock.patch(f"panel.limits.{program}", return_value=answer)
            patcher.start()
            self.addCleanup(patcher.stop)

    def add_logs(self, *names):
        for name in names:
            path = self.home / name
            path.mkdir(parents=True, exist_ok=True)
            write(self.home / f".claude/projects/p/{path.name}-{path.parent.name}.jsonl",
                  [claude(NOW - 60, session=name, folder=str(path)), claude(NOW, session=name, folder=str(path))])

    def run_panel(self, *arguments, answers=(), paths=None):
        answers = iter(answers)

        def read(prompt):
            self.said.append(prompt)
            answer = next(answers, EOFError)
            if isinstance(answer, type):
                raise answer
            return answer
        return main(list(arguments), paths or self.paths, read, lambda *text: self.said.append(" ".join(map(str, text))))

    @property
    def text(self):
        return "\n".join(self.said)

    def configuration(self):
        return json.loads(self.paths.config.read_text())


class Configuration(Home):
    def test_defaults(self):
        self.assertEqual(defaults(self.paths), {"title": "AI panel", "timezone": "Europe/London", "port": 8765,
                                                "claude_limits": True, "codex_limits": True, "projects": {}})

    def test_save_and_load(self):
        data = {**defaults(self.paths), "title": "Łódź", "projects": {"/w/a": "Shop"}}
        save(self.paths.config, data)
        self.assertEqual(load(self.paths.config), data)
        self.assertEqual(self.paths.config.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.paths.config.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual([p.name for p in self.paths.config.parent.iterdir()], ["config.json"])

    def test_wrong_values_name_their_field(self):
        good = defaults(self.paths)
        cases = [("port", 0), ("port", 70000), ("port", "8765"), ("port", True), ("title", ""), ("title", 5),
                 ("timezone", "Europe/Nowhere"), ("timezone", "Europe"), ("timezone", "../x"), ("timezone", ""),
                 ("claude_limits", "yes"), ("codex_limits", 1), ("projects", []), ("projects", {"/w/a": ""}), ("projects", {"a": "x"}),
                 ("projects", {"/w/a": "/w/b"}),
                 ("colour", "red")]
        for field, value in cases:
            text = json.dumps({**good, field: value})
            save(self.paths.config, good)
            self.paths.config.write_text(text)
            with self.assertRaisesRegex(ConfigError, field, msg=repr(value)):
                load(self.paths.config)
            self.assertEqual(self.run_panel("setup", "--yes"), 2)
            self.assertIn(field, self.said[-1])
            self.assertEqual(self.paths.config.read_text(), text)
        for text in ('{"port": 1, "port": 2}', "{", "[]"):
            self.paths.config.write_text(text)
            with self.assertRaises(ConfigError):
                load(self.paths.config)

    def test_missing_fields_get_their_defaults(self):
        save(self.paths.config, {"title": "Mine", "timezone": "UTC"})
        self.assertEqual(load(self.paths.config), {"title": "Mine", "timezone": "UTC", "port": 8765,
                                                   "claude_limits": True, "codex_limits": True, "projects": {}})

    def test_codex_follows_an_earlier_no(self):
        """Who switched the question to Anthropic off before 1.2.1 is not made to ask OpenAI."""
        save(self.paths.config, {"claude_limits": False})
        self.assertFalse(load(self.paths.config)["codex_limits"])
        save(self.paths.config, {"claude_limits": False, "codex_limits": True})
        self.assertTrue(load(self.paths.config)["codex_limits"])

    def test_time_zone_of_the_computer(self):
        link, plain = self.home / "localtime", self.home / "plain"
        link.symlink_to("/var/db/timezone/zoneinfo/America/New_York")
        plain.write_bytes(b"TZif")
        self.assertEqual(local_timezone({}, link), "America/New_York")
        self.assertEqual(local_timezone({"TZ": ":Europe/Paris"}, link), "Europe/Paris")
        self.assertIsNone(local_timezone({"TZ": "GMT0BST"}, plain))
        self.assertIsNone(local_timezone({}, plain))
        self.assertIsNone(local_timezone({}, self.home / "missing"))

    def test_places_of_the_logs(self):
        for name in (".claude/projects", ".codex/sessions", "c/projects", "x/sessions"):
            (self.home / name).mkdir(parents=True)
        self.assertEqual([tuple(s) for s in self.paths.sources], [
            ("claude", self.home / ".claude/projects"), ("codex", self.home / ".codex/sessions")])
        moved = Paths(self.home, {"CLAUDE_CONFIG_DIR": f"{self.home}/c", "CODEX_HOME": f"{self.home}/x"})
        self.assertEqual([s.root for s in moved.sources], [self.home / "c/projects", self.home / "x/sessions"])


class Setup(Home):
    def test_all_defaults(self):
        self.add_logs("website", "api")
        self.assertEqual(self.run_panel("setup", "--yes"), 0)
        self.assertEqual(self.configuration(), defaults(self.paths))
        self.assertIn("Found: Claude Code", self.text)
        self.assertIn("website", self.text)
        before = self.paths.config.read_text()
        self.assertEqual(self.run_panel("setup", "--yes"), 0)
        self.assertEqual(self.paths.config.read_text(), before)

    def test_answers_are_kept_for_the_next_time(self):
        self.add_logs("website")
        answers = ["My panel", "UTC", "9000", "n", "n", "1=Shop", ""]
        self.assertEqual(self.run_panel("setup", answers=answers), 0)
        expected = {"title": "My panel", "timezone": "UTC", "port": 9000, "claude_limits": False, "codex_limits": False,
                    "projects": {str(self.home / "website"): "Shop"}}
        self.assertEqual(self.configuration(), expected)
        self.assertEqual(self.run_panel("setup", answers=[""] * 6), 0)
        self.assertEqual(self.configuration(), expected)

    def test_wrong_answers_are_asked_again(self):
        self.add_logs("website")
        answers = ["", "Mars", "UTC", "70000", "x", "9000", "maybe", "y", "", "9=x", "x", "0=y", "1=/w/x", ""]
        self.assertEqual(self.run_panel("setup", answers=answers), 0)
        self.assertEqual((self.configuration()["port"], self.configuration()["projects"]), (9000, {}))

    def test_merge_and_undo(self):
        self.add_logs("a/site", "b/site", "c/shop")
        a, b, c = (str(self.home / name) for name in ("a/site", "b/site", "c/shop"))
        self.run_panel("setup", answers=["", "", "", "", "", "1=Shop", "2=Shop", ""])
        self.assertEqual(self.configuration()["projects"], {a: "Shop", b: "Shop"})
        self.run_panel("setup", answers=["", "", "", "", "", "1=", "2=", ""])
        self.assertEqual(self.configuration()["projects"], {})
        self.run_panel("setup", answers=["", "", "", "", "", "1=shop", ""])  # the name another project has already
        self.assertEqual(self.configuration()["projects"], {a: "shop", c: "shop"})

    def test_interrupted(self):
        self.add_logs("website")
        for end in (EOFError, KeyboardInterrupt):
            self.assertEqual(self.run_panel("setup", answers=["Mine", end]), 1)
            self.assertFalse(self.paths.config.exists())

    def test_no_logs_at_all(self):
        self.assertEqual(self.run_panel("setup", "--yes"), 0)
        self.assertIn("No Claude Code or Codex logs found", self.text)
        self.assertIn(str(self.home / ".claude/projects"), self.text)
        self.assertIn(str(self.home / ".codex/sessions"), self.text)
        self.assertTrue(self.paths.config.exists())

    def test_time_zone_without_a_name(self):
        with mock.patch("panel.config.local_timezone", return_value=None):
            self.run_panel("setup", "--yes")
        self.assertEqual(self.configuration()["timezone"], "UTC")
        self.assertIn("could not be read", self.text)

    def test_another_time_zone_moves_hours(self):
        self.run_panel("setup", "--yes")
        self.assertNotIn("move between days", self.text)
        self.run_panel("setup", answers=["", "UTC", "", "", ""])
        self.assertIn("move between days", self.text)


class Commands(Home):
    def test_without_a_configuration(self):
        self.assertEqual(self.run_panel(), 2)
        self.assertIn("setup", self.text)
        self.assertIn("--demo", self.text)

    def test_record(self):
        self.add_logs("website")
        self.assertEqual(self.run_panel("record"), 0)
        self.assertEqual(self.said, ["2 events recorded"])
        self.assertEqual(self.run_panel("record"), 0)
        self.assertEqual(self.said[-1], "0 events recorded")

    def test_record_with_a_broken_database(self):
        self.add_logs("website")
        self.paths.state.mkdir(parents=True)
        self.paths.database.write_bytes(b"not a database" * 100)
        self.assertEqual(self.run_panel("record"), 1)
        self.assertIn("panel.db", self.said[-1])


class Refresh(Home):
    def ask(self, now, ask=("claude", "codex"), codex=(), **configuration):
        with mock.patch("panel.limits.ask_claude", return_value=("ok", [(limits.WEEK, 60, 0)])) as question, \
                mock.patch("panel.limits.ask_codex", return_value=list(codex)) as self.codex:
            refresh(self.paths, {**defaults(self.paths), **configuration}, now, ask)
        return question.call_count

    def latest(self):
        db = connect(self.paths.database)
        self.addCleanup(db.close)
        return limits.latest(db)

    def test_claude_is_asked_every_ten_minutes_at_most(self):
        self.add_logs("website")
        self.assertEqual(self.ask(NOW, ask=()), 0)
        self.assertEqual(self.ask(NOW, claude_limits=False), 0)
        self.assertEqual([self.ask(NOW), self.ask(NOW + 599), self.ask(NOW + 600)], [1, 0, 1])
        self.assertEqual(self.latest()["claude"], [(limits.WEEK, 60, 0, NOW + 600)])

    def test_clock_set_back(self):
        self.add_logs("website")
        self.assertEqual([self.ask(NOW + 86400), self.ask(NOW)], [1, 1])

    def test_claude_is_not_asked_without_its_logs(self):
        self.assertEqual(self.ask(NOW), 0)

    def test_codex_is_asked_and_its_logs_stand_in(self):
        old = {"limit_id": "codex", "primary": {"used_percent": 54.0, "window_minutes": 10080, "resets_at": 0}}
        write(self.home / ".codex/sessions/a.jsonl", [codex_start(NOW - 900), codex(NOW - 800, rate_limits=old)])
        self.ask(NOW, ask=("claude",))
        self.ask(NOW, codex_limits=False)
        self.assertEqual(self.codex.call_count, 0)
        self.ask(NOW)  # no answer
        self.assertEqual(self.codex.call_count, 1)
        self.assertEqual(self.latest(), {"codex": [(limits.WEEK, 46, 0, NOW - 800)]})
        self.ask(NOW + 599, codex=[(limits.WEEK, 100, 0)])
        self.assertEqual(self.codex.call_count, 0)
        self.ask(NOW + 600, codex=[(limits.WEEK, 100, 0)])
        self.assertEqual(self.latest(), {"codex": [(limits.WEEK, 100, 0, NOW + 600)]})

    def test_another_profile_never_shows_the_limits_of_the_first(self):
        for name in ("a", "b"):
            (self.home / name / "sessions").mkdir(parents=True)
            (self.home / name / "projects").mkdir()
        self.paths = Paths(self.home, {"CODEX_HOME": f"{self.home}/a", "CLAUDE_CONFIG_DIR": f"{self.home}/a"})
        self.ask(NOW, codex=[(limits.WEEK, 90, 0)])
        self.assertEqual(set(self.latest()), {"claude", "codex"})
        self.paths = Paths(self.home, {"CODEX_HOME": f"{self.home}/b", "CLAUDE_CONFIG_DIR": f"{self.home}/a"})
        self.assertEqual(self.ask(NOW + 60), 0)  # the profile of claude is the same
        self.assertEqual(self.codex.call_count, 1)
        self.assertEqual(set(self.latest()), {"claude"})

    def test_two_at_once_ask_only_once(self):
        self.add_logs("website")
        self.ask(NOW, ask=())
        barrier, due = threading.Barrier(4), []

        def claim():
            db = connect(self.paths.database)
            barrier.wait()
            due.append(config._is_due(db, "codex", NOW))
            db.close()
        threads = [threading.Thread(target=claim) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(due), [False, False, False, True])

    def test_newest_codex_reading_is_kept_with_its_time(self):
        def window(used):
            return {"limit_id": "codex", "primary": {"used_percent": used, "window_minutes": 10080, "resets_at": 0}}
        write(self.home / ".codex/sessions/a.jsonl", [
            codex_start(NOW - 900), codex(NOW - 800, rate_limits=window(10)), codex(NOW - 700, rate_limits=window(20)),
            codex(NOW - 600, rate_limits=None), codex(NOW - 500)])
        write(self.home / ".codex/sessions/b.jsonl", [codex_start(NOW - 950, "b"), codex(NOW - 750, rate_limits=window(15))])
        with mock.patch("panel.recorder._find_projects", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):  # interrupted after the logs were read
            self.ask(NOW)
        self.ask(NOW)
        self.assertEqual(self.latest(), {"codex": [(limits.WEEK, 80, 0, NOW - 700)]})


if __name__ == "__main__":
    unittest.main()
