import contextlib
import fcntl
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from panel import recorder
from panel.recorder import Source, backup, collect, connect, record, recorder_state
from panel.tests.logs import claude, codex, codex_start, iso, utc, write

NOW = utc(2026, 12, 25, 12)
BASE = NOW - 5000


class Events(unittest.TestCase):
    def test_gap(self):
        self.assertEqual(recorder.advance(None, 100, False), (100, 100))
        self.assertEqual(recorder.advance((100, 100), 400, False), (100, 400))
        self.assertEqual(recorder.advance((100, 400), 701, False), (701, 701))
        self.assertEqual(recorder.advance((100, 400), 450, True), (450, 450))
        self.assertEqual(recorder.advance((100, 400), 250, True), (100, 400))

    def claude(self, kind, content=None, **fields):
        return recorder.claude_event(json.loads(claude(NOW, kind, content=content, **fields)))

    def test_claude_wait_for_user_is_not_work(self):
        for kind in ("assistant", "api-request", "call-started"):
            self.assertEqual(self.claude(kind), (NOW, False))
        self.assertEqual(self.claude("user", [{"type": "tool_result"}]), (NOW, False))
        for content in ("hello", [{"type": "text", "text": "x"}]):
            self.assertEqual(self.claude("user", content), (NOW, True))
            self.assertEqual(self.claude("user", content, origin={"kind": "human"}), (NOW, True))
            self.assertEqual(self.claude("user", content, origin={"kind": "peer"}), (NOW, False))
            self.assertEqual(self.claude("user", content, isMeta=True), (NOW, False))
            self.assertEqual(self.claude("user", content, isSidechain=True), (NOW, False))
        for entry in ({"type": "system", "timestamp": iso(NOW)}, {"type": "assistant"}, [], None,
                      {"type": "assistant", "timestamp": "soon"}, {"type": ["x"], "timestamp": iso(NOW)},
                      {"type": "user", "timestamp": iso(NOW), "message": "text"}):
            self.assertIsNone(recorder.claude_event(entry))

    def test_codex_wait_for_user_is_not_work(self):
        def event(kind, **payload):
            return recorder.codex_event(json.loads(codex(NOW, kind, **payload)))
        self.assertEqual(event("task_started"), (NOW, True))
        for kind in ("token_count", "item_completed", "task_complete"):
            self.assertEqual(event(kind), (NOW, False))
        self.assertIsNone(event("thread_settings_applied"))
        self.assertIsNone(event(["x"]))
        self.assertEqual(recorder.codex_event({"type": "response_item", "timestamp": iso(NOW), "payload": {}}),
                         (NOW, False))
        self.assertIsNone(recorder.codex_event({"type": "response_item", "timestamp": iso(NOW), "payload": "x"}))

    def test_wrong_times(self):
        self.assertFalse(recorder.usable(recorder.EARLIEST - 1, 0, NOW))
        self.assertFalse(recorder.usable(NOW + 61, 0, NOW))
        self.assertFalse(recorder.usable(NOW - 100, NOW - 50, NOW))
        self.assertTrue(recorder.usable(NOW - 10, NOW - 50, NOW))
        self.assertTrue(recorder.usable(NOW + 60, 0, NOW))

    def test_time_with_z(self):
        self.assertEqual(recorder.moment("2026-12-01T10:00:00.123Z"), utc(2026, 12, 1, 10, 0, 0, 123000))
        self.assertEqual(recorder.moment("2026-12-01T10:00:00"), utc(2026, 12, 1, 10))
        for text in ("soon", None, 5):
            self.assertIsNone(recorder.moment(text), text)


class Logs(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.logs = self.root / "claude"
        self.home = self.root / "home"
        self.sources = [Source("claude", self.logs), Source("codex", self.root / "codex")]
        self.db = connect(self.root / "state/panel.db")
        self.addCleanup(self.db.close)

    def collect(self, now=NOW, **options):
        return collect(self.db, self.sources, self.home, now, **options)

    def periods(self, agent="claude"):
        return self.db.execute("SELECT start, end FROM periods WHERE agent=? ORDER BY start, end",
                               (agent,)).fetchall()

    def test_reading_what_was_added(self):
        log = self.logs / "p/s1.jsonl"
        write(log, [claude(BASE), claude(BASE + 100), "{broken", "[1]", '"text"',
                    claude(BASE + 200), claude(BASE + 1000)])
        self.assertEqual(self.collect(), {"events": 4, "complete": True, "failed": 0, "waiting": 0})
        two = [(BASE, BASE + 200), (BASE + 1000, BASE + 1000)]
        self.assertEqual(self.periods(), two)
        self.assertEqual(self.collect()["events"], 0)
        self.assertEqual(self.periods(), two)

    def test_unfinished_line(self):
        log = self.logs / "p/s1.jsonl"
        write(log, [claude(BASE)])
        raw = (claude(BASE + 100) + "\n").encode()
        cut = raw.index("ż".encode()) + 1
        with open(log, "ab") as file:
            file.write(raw[:cut])
        self.collect()
        self.assertEqual(self.periods(), [(BASE, BASE)])
        with open(log, "ab") as file:
            file.write(raw[cut:])
        self.collect()
        self.assertEqual(self.periods(), [(BASE, BASE + 100)])

    def test_replaced_shortened_and_deleted_file(self):
        log = self.logs / "p/s1.jsonl"
        write(log, [claude(BASE), claude(BASE + 1000), claude(BASE + 1100)])
        self.collect()
        kept = self.periods()
        data = log.read_bytes()
        log.unlink()
        (self.logs / "p/other").write_bytes(b"")
        log.write_bytes(data)
        self.collect()
        self.assertEqual(self.periods(), kept)
        write(log, [claude(BASE + 1000)], "w")
        self.collect()
        self.assertEqual(self.periods(), kept)
        log.unlink()
        self.collect()
        self.assertEqual(self.periods(), kept)

    def test_another_session_takes_the_name_of_a_log(self):
        log = self.logs / "p/a.jsonl"
        write(log, [claude(BASE, session="one"), claude(BASE + 50, session="one")])
        self.collect()
        write(log, [claude(BASE + 10, session="two")], "w")
        self.collect()
        self.assertEqual(self.periods(), [(BASE, BASE + 50), (BASE + 10, BASE + 10)])
        sessions = {row[0] for row in self.db.execute("SELECT session FROM logs")}
        self.assertEqual(sessions, {"one", "two"})

    def test_long_line(self):
        log = self.logs / "p/a.jsonl"
        write(log, [claude(BASE), claude(BASE + 10, pad="x" * 9000), claude(BASE + 20)])
        with mock.patch.object(recorder, "LINE", 2000):
            self.collect()
        self.assertEqual(self.periods(), [(BASE, BASE + 20)])

    def test_huge_line_without_an_end_does_not_hold_up_others(self):
        big = self.logs / "p/a.jsonl"
        write(big, [claude(BASE)])
        with open(big, "ab") as file:
            file.write(b"x" * 20000)
        write(self.logs / "p/b.jsonl", [claude(BASE + 5, session="b")])
        with mock.patch.object(recorder, "LINE", 2000), mock.patch.object(recorder, "SHARE", 6000):
            self.assertFalse(self.collect()["complete"])
            self.assertEqual(len(self.periods()), 2)
            for _ in range(6):
                self.collect()
            self.assertTrue(self.collect()["complete"])
            with open(big, "ab") as file:
                file.write(b"yy\n" + claude(BASE + 9).encode() + b"\n")
            self.collect()
        self.assertEqual(self.periods(), [(BASE, BASE + 9), (BASE + 5, BASE + 5)])

    @unittest.skipIf(os.geteuid() == 0, "root can read everything")
    def test_unreadable_log(self):
        for name, at in (("a", BASE), ("b", BASE + 50), ("z", BASE + 90)):
            write(self.logs / f"p/{name}.jsonl", [claude(at, session=name)])
        (self.logs / "p/b.jsonl").chmod(0)
        self.assertEqual(self.collect()["failed"], 1)
        self.assertEqual([start for start, _ in self.periods()], [BASE, BASE + 90])
        state = recorder_state(self.db, NOW)
        self.assertEqual((state["at"], state["failed"], state["unreadable"]), (NOW, False, 1))
        for name in "az":
            (self.logs / f"p/{name}.jsonl").chmod(0)
        self.collect(NOW + 60)
        state = recorder_state(self.db, NOW + 60)
        self.assertEqual((state["at"], state["failed"], state["unreadable"]), (NOW, True, 3))

    def test_links_not_followed(self):
        write(self.root / "outside/x.jsonl", [claude(BASE + 500)])
        write(self.logs / "p/a.jsonl", [claude(BASE)])
        (self.logs / "p/link.jsonl").symlink_to(self.root / "outside/x.jsonl")
        (self.logs / "linked").symlink_to(self.root / "outside")
        os.mkfifo(self.logs / "p/pipe.jsonl")
        self.assertEqual(self.collect()["failed"], 0)
        self.assertEqual(self.periods(), [(BASE, BASE)])

    def test_time_in_the_future_does_not_hide_later_work(self):
        write(self.logs / "p/a.jsonl", [claude(BASE), claude(NOW + 86400), claude(BASE + 60)])
        self.collect()
        self.assertEqual(self.periods(), [(BASE, BASE + 60)])

    def test_forked_codex_session_repeats_history(self):
        write(self.root / "codex/2026/12/25/two.jsonl",
              [codex_start(BASE + 200, "two", "/w/api"), codex(BASE + 1, "task_started"), codex(BASE + 100),
               codex(BASE + 201, "task_started"), codex(BASE + 260), codex_start(BASE, "one", "/w/other"),
               codex(BASE + 300)])
        self.collect()
        self.assertEqual(self.periods("codex"), [(BASE + 201, BASE + 300)])
        self.assertEqual(self.db.execute("SELECT session, folder FROM logs").fetchall(), [("two", "/w/api")])

    def test_odd_ids_and_subagents(self):
        write(self.logs / "p/a.jsonl", [json.dumps({"type": "assistant", "timestamp": iso(BASE), "sessionId": 5,
                                                    "cwd": "/x/\ud800"}), claude(BASE + 1)])
        write(self.logs / "p/s1/subagents/agent-1.jsonl", [claude(BASE)])
        self.assertEqual(self.collect()["failed"], 0)
        self.assertEqual(sorted(self.db.execute("SELECT session, main FROM logs")), [("s1", 0), ("s1", 1)])

    def test_time_limit(self):
        for name in "abc":
            write(self.logs / f"p/{name}.jsonl", [claude(BASE, session=name)])
        self.assertFalse(self.collect(seconds=0)["complete"])
        self.assertEqual(len(self.periods()), 1)
        results = [self.collect(seconds=0)["complete"] for _ in range(9)]
        self.assertTrue(results[-1])
        self.assertEqual(len(self.periods()), 3)

    def projects(self):
        return dict(self.db.execute("SELECT log, project FROM logs"))

    def test_project_is_kept(self):
        repo, tree = self.home / "website", self.home / "trees/fix"
        (repo / ".git").mkdir(parents=True)
        tree.mkdir(parents=True)
        (tree / ".git").write_text(f"gitdir: {repo}/.git/worktrees/fix")
        write(self.logs / "p/a.jsonl", [claude(BASE, folder=str(tree))])
        self.collect()
        self.assertEqual(self.projects(), {"p/a.jsonl": str(repo)})
        (tree / ".git").unlink()
        tree.rmdir()
        write(self.logs / "p/a.jsonl", [claude(BASE + 10, folder=str(tree))])
        self.collect()
        self.assertEqual(self.projects(), {"p/a.jsonl": str(repo)})

    def test_project_is_kept_when_the_log_is_replaced(self):
        repo, tree, log = self.home / "website", self.home / "trees/fix", self.logs / "p/a.jsonl"
        (repo / ".git").mkdir(parents=True)
        tree.mkdir(parents=True)
        (tree / ".git").write_text(f"gitdir: {repo}/.git/worktrees/fix")
        write(log, [claude(BASE, session="one", folder=str(tree))])
        self.collect()
        (tree / ".git").unlink()
        tree.rmdir()
        write(log, [claude(BASE, session="two", folder="/w/api")], "w")
        self.collect()
        log.unlink()
        for _ in range(2):  # the first session returns, then its log is rewritten
            write(log, [claude(BASE, session="one", folder=str(tree))], "w")
            self.collect()
            self.assertEqual(self.projects()["p/a.jsonl"], str(repo))

    def test_returning_session_with_a_time_ahead(self):
        log = self.logs / "p/a.jsonl"
        for at, session, folder in ((BASE, "one", "/w/website"), (BASE + 50, "two", "/w/api"), (NOW + 120, "one", "/w/x")):
            write(log, [claude(at, session=session, folder=folder)], "w")
            self.collect()
        self.collect(NOW + 120)
        found = self.db.execute("SELECT session, project FROM logs ORDER BY session").fetchall()
        self.assertEqual(found, [("one", "/w/website"), ("two", "/w/api")])
        self.assertEqual(len(self.periods()), 3)

    def test_rewritten_log_that_is_not_shorter(self):
        log = self.logs / "p/a.jsonl"
        write(log, [claude(BASE)])
        self.collect()
        for number, lines in enumerate(([1000], [2000, 2100, 2200]), 1):  # the same length, then longer
            with open(log, "r+", encoding="utf-8") as file:
                file.truncate(0)
                file.write("".join(claude(BASE + at) + "\n" for at in lines))
            os.utime(log, (NOW, NOW + number))
            self.collect()
        self.assertEqual(self.periods(), [(BASE, BASE), (BASE + 1000, BASE + 1000), (BASE + 2000, BASE + 2200)])

    def test_clock_set_back(self):
        write(self.logs / "p/a.jsonl", [claude(NOW + 120), claude(NOW + 130)])
        result = self.collect()
        self.assertEqual((result["complete"], result["waiting"]), (True, 1))
        self.assertEqual(self.periods(), [])
        self.collect(NOW + 120)
        self.assertEqual(self.periods(), [(NOW + 120, NOW + 130)])

    def test_folder_that_is_gone_waits_for_all_logs(self):
        notes = self.home / "notes"
        notes.mkdir(parents=True)
        write(self.logs / "p/a.jsonl", [claude(BASE, session="a", folder=str(notes / "gone"))])
        write(self.logs / "p/b.jsonl", [claude(BASE, session="b", folder=str(notes))])
        while not self.collect(seconds=0)["complete"]:
            pass
        self.assertEqual(self.projects(), {"p/a.jsonl": str(notes), "p/b.jsonl": str(notes)})

    def test_entries_are_handed_on(self):
        seen = []
        write(self.root / "codex/a.jsonl", [codex_start(BASE), codex(BASE + 1, rate_limits={"x": 1})])
        write(self.logs / "p/a.jsonl", [claude(BASE + 2), claude(NOW + 9999)])
        watcher = mock.Mock(entry=lambda agent, entry, at: seen.append((agent, entry["type"], at)))
        self.collect(watcher=watcher)
        self.assertEqual(watcher.save.call_count, 2)
        self.assertEqual(sorted(seen), [("claude", "assistant", BASE + 2), ("codex", "event_msg", BASE + 1),
                                        ("codex", "session_meta", BASE)])

    def test_nothing_private_is_stored(self):
        word = "SECRETWORD"
        write(self.logs / "p/a.jsonl", [
            claude(BASE, "user", content=word), claude(BASE + 1, content=[{"type": "text", "text": word}]),
            claude(BASE + 2, content=[{"type": "tool_use", "input": {"command": word}}], toolUseResult=word),
            claude(BASE + 3, "user", content=[{"type": "tool_result", "content": word}]), "{" + word])
        write(self.root / "codex/a.jsonl", [codex_start(BASE), codex(BASE + 1, message=word)])
        state = self.root / "new"
        result = record(state, self.sources, self.home, NOW)
        self.assertNotIn(word, repr(result))
        files = [path for path in state.rglob("*") if path.is_file()]
        self.assertGreaterEqual(len(files), 3)
        for path in files:
            self.assertNotIn(word.encode(), path.read_bytes(), path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600, path)
        for path in [state, *(p for p in state.rglob("*") if p.is_dir())]:
            self.assertEqual(path.stat().st_mode & 0o777, 0o700, path)

    def test_second_recorder(self):
        state = self.root / "new"
        write(self.logs / "p/a.jsonl", [claude(BASE)])
        self.assertEqual(record(state, self.sources, self.home, NOW)["events"], 1)
        write(self.logs / "p/a.jsonl", [claude(BASE + 1)])
        with open(state / "recorder.lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIsNone(record(state, self.sources, self.home, NOW))
        self.assertEqual(record(state, self.sources, self.home, NOW)["events"], 1)

    def test_copies(self):
        folder = self.root / "copies"
        write(self.logs / "p/a.jsonl", [claude(BASE)])
        self.collect()
        for day in range(33):
            backup(self.db, folder, NOW + day * 86400)
            backup(self.db, folder, NOW + day * 86400 + 60)
        names = sorted(path.name for path in folder.iterdir())
        self.assertEqual((len(names), names[0], names[-1]), (30, "panel-2026-12-28.db", "panel-2027-01-26.db"))
        with contextlib.closing(connect(folder / names[-1], readonly=True)) as copy:
            self.assertEqual(copy.execute("SELECT count(*) FROM periods").fetchone(), (1,))

    def test_state(self):
        self.db.execute("UPDATE meta SET value=? WHERE key='created'", (NOW,))
        self.assertEqual(recorder_state(self.db, NOW + 900)["late"], False)
        self.assertEqual(recorder_state(self.db, NOW + 901)["late"], True)
        self.collect(NOW + 1000)
        self.assertEqual(recorder_state(self.db, NOW + 1900),
                         {"at": NOW + 1000, "late": False, "failed": False, "unreadable": 0})
        self.assertEqual(recorder_state(self.db, NOW + 1901)["late"], True)


if __name__ == "__main__":
    unittest.main()
