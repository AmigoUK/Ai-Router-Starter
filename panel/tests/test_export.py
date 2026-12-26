import csv
import io
import sqlite3
import unittest

from panel.export import build, changed, keep

DAY = "2026-12-01"


def found(**projects):
    rows = [{"project": name, "days": days, "work": round(sum(days.values()), 2)} for name, days in projects.items()]
    return {"projects": rows, "unassigned": {"work": .5, "session": .5}}


class Export(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.found = found(website={DAY: 1.25, "2026-12-02": .33}, api={DAY: .1})

    def test_file(self):
        result = build(self.found, "2026-12")
        self.assertEqual(result["csv"], "date,project,hours\r\n2026-12-01,api,0.10\r\n"
                                        "2026-12-01,website,1.25\r\n2026-12-02,website,0.33\r\n")
        self.assertEqual((result["name"], result["hours"], result["left_out"]), ("agent-time-2026-12.csv", 1.68, .5))
        self.assertEqual(result["hours"], round(sum(p["work"] for p in self.found["projects"]), 2))

    def test_choice(self):
        one = build(self.found, "2026-12", ["website"])
        self.assertEqual((one["name"], one["hours"], one["left_out"]), ("agent-time-2026-12-website.csv", 1.58, 0))
        self.assertEqual(build(self.found, "2026-12", ["api", "website"])["name"], "agent-time-2026-12-2-projects.csv")
        for bad in ([], ["x"], ["api", "api"], "api", [1]):
            with self.assertRaises(ValueError):
                build(self.found, "2026-12", bad)

    def test_file_name_is_safe(self):
        data = {"projects": [{"project": "../a b", "days": {DAY: 1}}], "unassigned": {"work": 0}}
        self.assertEqual(build(data, "2026-12", ["../a b"])["name"], "agent-time-2026-12-a-b.csv")

    def test_names_are_never_formulas(self):
        for name in ("=cmd", "+1", "-1", "@x", " =cmd", "\u200b=cmd", "\tx"):
            data = {"projects": [{"project": name, "days": {DAY: 1}}], "unassigned": {"work": 0}}
            rows = list(csv.reader(io.StringIO(build(data, "2026-12")["csv"], newline="")))
            self.assertEqual(rows[1][1], "'" + name)

    def test_later_changes(self):
        self.assertIsNone(changed(self.db, self.found, "2026-12", {}))
        keep(self.db, build(self.found, "2026-12"), "2026-12", None, 100, {})
        self.assertIsNone(changed(self.db, self.found, "2026-12", {}))
        self.assertIsNone(changed(self.db, self.found, "2026-11", {}))
        more = found(website={DAY: 2.25, "2026-12-02": .33}, api={DAY: .1})
        self.assertEqual(changed(self.db, more, "2026-12", {}), {"exported": 1.68, "current": 2.68, "at": 100})
        renamed = found(shop={DAY: 1.25, "2026-12-02": .33}, api={DAY: .1})
        self.assertEqual(changed(self.db, renamed, "2026-12", {}), {"exported": 1.68, "current": 1.68, "at": 100})
        keep(self.db, build(more, "2026-12"), "2026-12", None, 200, {})
        self.assertIsNone(changed(self.db, more, "2026-12", {}))

    def test_each_choice_has_its_own_last_export(self):
        names = {"/w/api": "api", "/w/website": "website"}
        keep(self.db, build(self.found, "2026-12", ["api"]), "2026-12", ["api"], 100, names)
        self.assertIsNone(changed(self.db, found(website={DAY: 9}, api={DAY: .1}), "2026-12", names))
        self.assertEqual(changed(self.db, found(api={DAY: .2}), "2026-12", names)["current"], .2)

    def test_chosen_project_is_found_under_its_new_name(self):
        keep(self.db, build(self.found, "2026-12", ["api"]), "2026-12", ["api"], 100, {"/w/api": "api"})
        renamed = found(service={DAY: .1}, api={DAY: 5})  # another project has the old name now
        self.assertEqual(changed(self.db, renamed, "2026-12", {"/w/api": "service", "/w/x": "api"}),
                         {"exported": .1, "current": .1, "at": 100})


if __name__ == "__main__":
    unittest.main()
