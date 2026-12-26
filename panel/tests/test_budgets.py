import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import routing
from panel import limits, recorder
from panel.budgets import BudgetError, fill
from panel.config import defaults, save
from panel.tests.test_setup import NOW, Home

ROOT = Path(routing.__file__).parent
DAY = 86400
WEEK, FIVE = limits.WEEK, limits.FIVE_HOURS
MIDWEEK = NOW + 3.5 * DAY


def example():
    return json.loads((ROOT / "example.json").read_text())


class Fill(unittest.TestCase):
    def setUp(self):
        self.readings = {"claude": [(FIVE, 100, 0, NOW - 60), (WEEK, 20, MIDWEEK, NOW - 60)],
                         "codex": [(WEEK, 70, MIDWEEK, NOW - 60)]}

    def fill(self, **readings):
        return fill(example(), {**self.readings, **readings}, NOW)

    def test_real_figures(self):
        old = example()
        new, notes = self.fill()
        self.assertEqual(new["providers"]["claude"], {**old["providers"]["claude"], "left": 20, "elapsed": 50})
        self.assertEqual(new["providers"]["codex"]["left"], 70)
        self.assertEqual(new["providers"]["gemini"], old["providers"]["gemini"])
        self.assertEqual({k: v for k, v in new.items() if k != "providers"},
                         {k: v for k, v in old.items() if k != "providers"})
        self.assertEqual(notes, [])

    def test_five_hours_used_up(self):
        def blocked(reset):
            return self.fill(claude=[(FIVE, 0, reset, NOW - 60), (WEEK, 20, MIDWEEK, NOW - 60)])[0]["blocked"]
        self.assertEqual(blocked(NOW + 60), ["claude"])
        self.assertEqual(blocked(NOW - 1), [])
        scenario = {**example(), "blocked": ["claude"]}
        readings = {**self.readings, "claude": [(FIVE, 0, NOW + 60, NOW), (WEEK, 20, MIDWEEK, NOW)]}
        self.assertEqual(fill(scenario, readings, NOW)[0]["blocked"], ["claude"])
        del scenario["blocked"]
        self.assertEqual(fill(scenario, readings, NOW)[0]["blocked"], ["claude"])

    def test_old_codex_reading_holds_until_its_reset(self):
        new, notes = self.fill(codex=[(WEEK, 70, NOW + 1.75 * DAY, NOW - 5 * DAY)])
        self.assertEqual((new["providers"]["codex"]["left"], new["providers"]["codex"]["elapsed"]), (70, 75))
        self.assertEqual(notes, ["codex: the reading is 5 days old"])
        with self.assertRaisesRegex(BudgetError, "codex"):
            self.fill(codex=[(WEEK, 70, NOW - 1, NOW - DAY)])

    def test_unusable_readings(self):
        for readings in ([], [(FIVE, 50, NOW + 60, NOW)], [(WEEK, 50, MIDWEEK, NOW - 2401)], [(WEEK, 50, 0, NOW)]):
            with self.assertRaisesRegex(BudgetError, "claude"):
                self.fill(claude=readings)

    def test_a_window_that_is_no_longer_reported(self):
        with self.assertRaisesRegex(BudgetError, "codex"):
            self.fill(codex=[(FIVE, 50, NOW + 60, NOW - 60), (WEEK, 70, MIDWEEK, NOW - 600)])
        new, _ = self.fill(codex=[(FIVE, 0, NOW + 60, NOW - 600), (WEEK, 70, MIDWEEK, NOW - 60)])
        self.assertEqual(new["blocked"], [])

    def test_unused_week_has_not_begun(self):
        new, _ = self.fill(codex=[(WEEK, 100, 0, NOW)])
        self.assertEqual((new["providers"]["codex"]["left"], new["providers"]["codex"]["elapsed"]), (100, 0))

    def test_only_the_providers_of_the_scenario(self):
        scenario = {"providers": {"gemini": {"left": 1, "elapsed": 1}}, "roles": {}}
        self.assertEqual(fill(scenario, {}, NOW), (scenario, []))


class Command(Home):
    def setUp(self):
        super().setUp()
        self.add_logs("website")
        save(self.paths.config, defaults(self.paths))
        self.out = self.home / "live.json"
        self.scenario = self.home / "team.json"
        data = example()
        self.scenario.write_text(json.dumps(data))

    def store(self, codex=((WEEK, 70, MIDWEEK),)):
        db = recorder.connect(self.paths.database)
        limits.store(db, "codex", codex, NOW)
        db.close()

    def budgets(self, scenario=None, out=None, answer=("ok", [(WEEK, 20, MIDWEEK)])):
        with mock.patch("panel.limits.ask_claude", return_value=answer) as self.question, \
                mock.patch("time.time", return_value=NOW):
            return self.run_panel("budgets", "--config", str(scenario or self.scenario), "--out", str(out or self.out))

    def test_the_router_accepts_the_file(self):
        self.store()
        self.assertEqual(self.budgets(), 0, self.said)
        self.assertEqual(json.loads(self.out.read_text())["providers"]["claude"]["left"], 20)
        done = subprocess.run([sys.executable, "-B", str(ROOT / "routing.py"), "--config", str(self.out)],
                              capture_output=True, text=True)
        self.assertIn(done.returncode, (0, 1), done.stderr)
        self.assertEqual(self.budgets(), 0)
        self.assertEqual(self.question.call_count, 0)  # asked less than ten minutes ago

    def test_codex_is_asked_for_a_scenario_with_codex(self):
        with mock.patch("panel.limits.ask_codex", return_value=[(WEEK, 88, MIDWEEK)]):
            (self.home / ".codex/sessions").mkdir(parents=True)
            self.assertEqual(self.budgets(), 0, self.said)
        self.assertEqual(json.loads(self.out.read_text())["providers"]["codex"]["left"], 88)

    def test_nothing_is_written_without_real_figures(self):
        self.assertEqual(self.budgets(), 1)
        self.assertIn("codex", self.said[-1])
        self.assertFalse(self.out.exists())
        self.out.write_text("mine")
        self.assertEqual(self.budgets(), 1)
        self.assertEqual(self.out.read_text(), "mine")
        self.store()
        config = {**defaults(self.paths), "claude_limits": False}
        save(self.paths.config, config)
        db = recorder.connect(self.paths.database)
        with db:
            db.execute("DELETE FROM readings WHERE agent='claude'")
        db.close()
        self.assertEqual(self.budgets(), 1)
        self.assertIn("switched off", self.said[-1])

    def test_limits_that_no_longer_exist_are_not_used(self):
        self.store()
        self.assertEqual(self.budgets(), 0)
        db = recorder.connect(self.paths.database)
        limits.claude_state(db, limits.NOT_REPORTED)
        db.close()
        self.out.unlink()
        self.assertEqual(self.budgets(), 1)
        self.assertIn("not reported", self.said[-1])
        self.assertFalse(self.out.exists())

    def test_all_logs_have_to_be_read(self):
        self.store()
        for result in (None, {"events": 1, "complete": False, "failed": 0, "waiting": 0},
                       {"events": 1, "complete": True, "failed": 0, "waiting": 1}):
            with mock.patch("panel.recorder.record", return_value=result):
                self.assertEqual(self.budgets(), 1)
            self.assertIn("again", self.said[-1])
            self.assertFalse(self.out.exists())

    def test_unreadable_logs_are_told(self):
        self.store()
        done = {"events": 1, "complete": True, "failed": 2, "waiting": 0}
        with mock.patch("panel.recorder.record", return_value=done), mock.patch("sys.stderr") as errors:
            self.assertEqual(self.budgets(), 0)
        self.assertIn("2 logs could not be read", "".join(call.args[0] for call in errors.write.call_args_list))

    def test_the_input_is_never_overwritten(self):
        self.store()
        before = self.scenario.read_text()
        self.out.symlink_to(self.scenario)
        for out in (self.scenario, self.out):
            self.assertEqual(self.budgets(out=out), 2)
        self.assertEqual(self.scenario.read_text(), before)

    def test_invalid_scenario(self):
        self.scenario.write_text('{"providers": {}}')
        self.assertEqual(self.budgets(), 2)
        self.assertEqual(self.budgets(scenario=self.home / "missing.json"), 2)
        self.assertFalse(self.out.exists())

    def test_claude_is_asked_only_for_a_scenario_with_claude(self):
        self.store()
        self.scenario.write_text(json.dumps({"providers": {"codex": {"left": 1, "elapsed": 1}},
                                             "roles": {"code": ["codex"], "review": ["codex"]}}))
        self.assertEqual(self.budgets(), 0, self.said)
        self.assertEqual(self.question.call_count, 0)


if __name__ == "__main__":
    unittest.main()
