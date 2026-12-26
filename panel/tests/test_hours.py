import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

from panel.hours import active, cut, month_bounds, report, union
from panel.recorder import connect
from panel.tests.logs import utc

LONDON = ZoneInfo("Europe/London")
NOW = utc(2026, 12, 25, 12)
START = utc(2026, 12, 24, 10)
HOUR = 3600


class Database(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = connect(Path(folder.name) / "panel.db")
        self.addCleanup(self.db.close)

    def add(self, *periods, log="s1.jsonl", session="s1", project="/w/website", agent="claude", main=1):
        self.db.execute("INSERT OR REPLACE INTO logs(agent, log, session, folder, project, main) VALUES(?,?,?,?,?,?)",
                        (agent, log, session, project, project, main))
        self.db.executemany("INSERT INTO periods VALUES(?,?,?,?)", [(agent, log, a, b) for a, b in periods])

    def report(self, since=utc(2026, 1, 1), until=NOW, zone=LONDON, chosen=None):
        return report(self.db, since, until, zone, chosen or {})

    def project(self, name="website", **options):
        return next((row for row in self.report(**options)["projects"] if row["project"] == name), None)

    def figures(self, name="website"):
        row = self.project(name)
        return row["work"], row["session"]


class Hours(Database):
    def test_parts(self):
        self.assertEqual(union([(0, 10), (5, 20), (30, 40), (31, 32)]), [(0, 20), (30, 40)])
        self.assertEqual(union([]), [])
        self.assertEqual([cut(s) for s in (35.9, 60, 71.9, 72, 22500, 1200)], [0, .01, .01, .02, 6.25, .33])

    def test_parallel_work_counts_once(self):
        self.add((START, START + HOUR))
        self.add((START + HOUR / 2, START + 1.5 * HOUR), log="s2.jsonl", session="s2")
        row = self.project()
        self.assertEqual((row["work"], row["session"], row["agents"], row["share"]), (1.5, 2.0, {"claude": 1.5}, 100))
        self.assertEqual(self.report()["first"], START)
        self.add((START, START + HOUR), log="x.jsonl", session="x", agent="codex")
        row = self.project()
        self.assertEqual((row["work"], row["agents"]), (1.5, {"claude": 1.5, "codex": 1.0}))

    def test_resumed_session_counts_once_and_subagents_each(self):
        self.add((START, START + HOUR))
        self.add((START, START + 1.6 * HOUR), log="copy.jsonl")
        self.assertEqual(self.figures(), (1.6, 1.6))
        for name in "12":
            self.add((START, START + HOUR), log=f"s1/subagents/{name}.jsonl", main=0, project="/w/other")
        self.assertEqual(self.figures(), (1.6, 3.6))
        self.assertIsNone(self.project("other"))

    def test_days_add_up_to_the_total(self):
        for day in range(1, 8):
            self.add((utc(2026, 12, day, 9), utc(2026, 12, day, 9, 20)), log=str(day), session=str(day))
        row = self.project()
        self.assertEqual((len(row["days"]), set(row["days"].values()), row["work"]), (7, {.33}, 2.31))
        self.assertEqual(self.project(since=utc(2026, 12, 1, 9, 10), until=utc(2026, 12, 2))["work"], .16)

    def test_clock_goes_back(self):
        self.add((utc(2026, 10, 24, 23), utc(2026, 10, 25, 3)))  # 00:00 to 03:00 in London
        self.assertEqual(self.project()["days"], {"2026-10-25": 4.0})

    def test_clock_goes_forward(self):
        self.add((utc(2026, 3, 28, 23), utc(2026, 3, 29, 2)))  # 23:00 to 03:00 in London
        self.assertEqual(self.project()["days"], {"2026-03-28": 1.0, "2026-03-29": 2.0})

    def test_time_zone_decides_the_month(self):
        self.add((utc(2026, 12, 1, 2), utc(2026, 12, 1, 3)))
        for zone, month in (("UTC", "2026-12"), ("America/New_York", "2026-11")):
            zone = ZoneInfo(zone)
            since, until = month_bounds(month, zone)
            self.assertEqual(self.project(since=since, until=until, zone=zone)["work"], 1.0)

    def test_month_bounds(self):
        self.assertEqual(month_bounds("2026-12", LONDON), (utc(2026, 12, 1), utc(2027, 1, 1)))
        self.assertEqual(month_bounds("2027-10", LONDON), (utc(2027, 9, 30, 23), utc(2027, 11, 1)))
        for bad in ("2026-13", "2026-1", "x", "", None, "2026-12-01", "2026-12\n"):
            with self.assertRaises(ValueError):
                month_bounds(bad, LONDON)

    def test_merged_projects(self):
        self.add((START, START + HOUR), project="/w/a")
        self.add((START, START + 2 * HOUR), log="s2.jsonl", session="s2", project="/w/b")
        row = self.project("Shop", chosen={"/w/a": "Shop", "/w/b": "Shop"})
        self.assertEqual((row["work"], row["session"]), (2.0, 3.0))

    def test_equal_names_stay_apart_in_every_month(self):
        self.add((START, START + HOUR), project="/w/a/site")
        self.add((utc(2026, 11, 2), utc(2026, 11, 2, 1)), log="s2.jsonl", session="s2", project="/w/b/site")
        self.assertEqual([r["project"] for r in self.report(since=utc(2026, 12, 1))["projects"]], ["a/site"])

    def test_work_without_a_project(self):
        self.add((START, START + HOUR), project="")
        self.add((START, START + HOUR), log="s2.jsonl", session="s2", project=None)
        self.add((START, START + 2 * HOUR), log="s3.jsonl", session="s3")
        found = self.report()
        self.assertEqual(found["unassigned"], {"work": 1.0, "session": 2.0})
        self.assertEqual([(r["project"], r["share"]) for r in found["projects"]], [("website", 50)])


class Active(Database):
    def test_one_line_per_project_and_agent(self):
        self.add((NOW - 3600, NOW - 1200), (NOW - 600, NOW - 200))
        self.add((NOW - 100, NOW - 100), log="s2.jsonl", session="s2")
        self.add((NOW - 301, NOW - 301), log="s3.jsonl", session="s3", project="/w/api")
        self.add((NOW - 10, NOW - 10), log="s4.jsonl", session="s4", project="")
        self.assertEqual(active(self.db, NOW, {}), [{"project": "website", "agent": "claude", "since": NOW - 600}])

    def test_300_seconds_is_still_active(self):
        self.add((NOW - 300, NOW - 300))
        self.assertEqual(len(active(self.db, NOW, {})), 1)

    def test_session_resumed_in_another_log(self):
        self.add((NOW - 2400, NOW - 1200))
        self.add((NOW - 1440, NOW), log="copy.jsonl")
        self.assertEqual(active(self.db, NOW, {})[0]["since"], NOW - 2400)


if __name__ == "__main__":
    unittest.main()
