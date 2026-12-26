import json
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

from panel import limits
from panel.recorder import connect
from panel.tests.logs import utc

NOW = utc(2026, 12, 25, 12)
DAY = 86400
WEEK, FIVE = 10080, 300
RESET = NOW + 3.5 * DAY


def token_count(value):
    return {"type": "event_msg", "payload": {"type": "token_count", "rate_limits": value}}


def codex(primary=(82.0, WEEK, RESET), secondary=None, **fields):
    def window(values):
        return values and dict(zip(("used_percent", "window_minutes", "resets_at"), values))
    return token_count({"limit_id": "codex", "primary": window(primary), "secondary": window(secondary), **fields})


def answer(available=True, subtype="success", **windows):
    windows = {name: {"utilization": used, "resets_at": reset} for name, (used, reset) in windows.items()}
    response = {"rate_limits_available": available, "rate_limits": windows}
    lines = [{"type": "system"}, {"type": "control_response", "response": {"request_id": "initialize"}},
             {"type": "control_response", "response": {"request_id": "get_usage", "subtype": subtype,
                                                       "response": response}}]
    return "\n".join(map(json.dumps, lines))


class Codex(unittest.TestCase):
    def test_window_is_known_by_its_length(self):
        self.assertEqual(limits.codex_reading(codex()), [(WEEK, 18.0, RESET)])
        self.assertEqual(limits.codex_reading(codex(secondary=(1, FIVE, NOW))), [(WEEK, 18.0, RESET), (FIVE, 99, NOW)])
        self.assertEqual(limits.codex_reading(codex(limit_id=None)), [(WEEK, 18.0, RESET)])

    def test_nothing_to_read(self):
        for entry in (token_count(None), token_count({}), token_count([]), codex(limit_id="other-model"), {}, None,
                      {"type": "event_msg", "payload": None}, codex(primary=None),
                      {**codex(), "type": "response_item"}):
            self.assertEqual(limits.codex_reading(entry), [], entry)

    def test_a_wrong_window_refuses_the_whole_reading(self):
        for bad in ((101, WEEK, RESET), (-1, WEEK, RESET), ("x", WEEK, RESET), (float("nan"), WEEK, RESET),
                    (True, WEEK, RESET), (10, 0, RESET), (10, "300", RESET), (10, WEEK, "soon"),
                    (10, 2 ** 63, RESET), (10, WEEK, 10 ** 400), (10 ** 400, WEEK, RESET), (10, WEEK, -1)):
            self.assertEqual(limits.codex_reading(codex(primary=bad, secondary=(1, FIVE, NOW))), [], bad)
        self.assertEqual(limits.codex_reading(codex(primary=(0, WEEK, None))), [(WEEK, 100, 0)])


class Claude(unittest.TestCase):
    def test_answer(self):
        text = answer(five_hour=(40, "2026-12-25T15:00:00Z"), seven_day=(38, "2026-12-28T12:00:00+00:00"))
        self.assertEqual(limits.claude_answer(text), (
            "ok", [(FIVE, 60, utc(2026, 12, 25, 15)), (WEEK, 62, utc(2026, 12, 28, 12))]))
        self.assertEqual(limits.claude_answer(answer(False)), ("not reported", []))

    def test_unknown_answers(self):
        empty = json.dumps({"type": "control_response", "response": {"request_id": "get_usage", "subtype": "success"}})
        for text in ("", "not json", "[1]\nnull\n3", answer(subtype="error"), answer(), empty,
                     answer(seven_day=("x", None)), answer(seven_day=(400, None)), answer(seven_day=(10 ** 400, None))):
            self.assertEqual(limits.claude_answer(text), ("no current reading", []), text)

    def ask(self, environment=None, found="/x/claude", **result):
        run = mock.Mock(**result)
        with mock.patch("shutil.which", return_value=found), mock.patch.object(Path, "is_file", return_value=False):
            return limits.ask_claude(environment or {}, run), run

    def test_question(self):
        done = subprocess.CompletedProcess([], 0, answer(seven_day=(38, None)), "")
        environment = {"PATH": "/bin", "CLAUDE_CONFIG_DIR": "/c", "ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_ENTRYPOINT": "x"}
        (state, readings), run = self.ask(environment, return_value=done)
        self.assertEqual((state, readings), ("ok", [(WEEK, 62, 0)]))
        options = run.call_args.kwargs
        self.assertEqual(options["env"], {"PATH": "/bin", "CLAUDE_CONFIG_DIR": "/c"})
        self.assertEqual(options["timeout"], 18)
        sent = [json.loads(line) for line in options["input"].splitlines()]
        self.assertEqual([(m["type"], m["request"]["subtype"]) for m in sent],
                         [("control_request", "initialize"), ("control_request", "get_usage")])

    def test_failures(self):
        failed = ("no current reading", [])
        self.assertEqual(self.ask(return_value=subprocess.CompletedProcess([], 1, "", ""))[0], failed)
        self.assertEqual(self.ask(side_effect=subprocess.TimeoutExpired("claude", 18))[0], failed)
        self.assertEqual(self.ask(side_effect=PermissionError())[0], failed)
        self.assertEqual(self.ask(found=None)[0], ("claude not found", []))


class AskCodex(unittest.TestCase):
    """With a program of our own in the place of codex."""

    def ask(self, body, seconds=10, **environment):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        program = Path(folder.name) / "codex"
        program.write_text(f"#!{sys.executable}\nimport json, os, sys, time\n{textwrap.dedent(body)}")
        program.chmod(0o755)
        return limits.ask_codex({"PATH": folder.name, **environment}, seconds)

    def answer(self, **result):
        return self.ask(f"""
            asked = [json.loads(sys.stdin.readline()) for _ in range(3)]
            assert [m["method"] for m in asked] == ["initialize", "initialized", "account/rateLimits/read"]
            assert "OPENAI_API_KEY" not in os.environ and os.environ["CODEX_HOME"] == "/c"
            print("a line that is not JSON")
            print(json.dumps({{"id": 1, "result": {{}}}}))
            print(json.dumps({{"method": "something/changed"}}))
            print(json.dumps({{"id": 2, "result": {result!r}}}), flush=True)
            time.sleep(60)
            """, OPENAI_API_KEY="k", CODEX_HOME="/c")

    def test_answer(self):
        week = {"usedPercent": 30, "windowDurationMins": WEEK, "resetsAt": 5}
        five = {"usedPercent": 1, "windowDurationMins": FIVE, "resetsAt": None}
        started = time.monotonic()
        self.assertEqual(self.answer(rateLimits={"limitId": "codex", "primary": week, "secondary": None}), [(WEEK, 70, 5)])
        self.assertLess(time.monotonic() - started, 8)  # it does not wait for the program to end by itself
        both = {"primary": five, "secondary": week}
        self.assertEqual(self.answer(rateLimits=both), [(FIVE, 99, 0), (WEEK, 70, 5)])
        other = {"limitId": "other-model", "primary": five}
        self.assertEqual(self.answer(rateLimits=other, rateLimitsByLimitId={"codex": {"limitId": "codex", "primary": week}}),
                         [(WEEK, 70, 5)])

    def test_no_reading(self):
        self.assertEqual(self.answer(rateLimits=None), [])
        self.assertEqual(self.answer(rateLimits={"primary": {"usedPercent": 101, "windowDurationMins": 1}}), [])
        self.assertEqual(self.ask("print(json.dumps({'id': 2, 'error': {'message': 'log in first'}}))"), [])
        self.assertEqual(self.ask("sys.exit(1)"), [])
        self.assertEqual(self.ask("print('[1]'); print('null')"), [])

    def test_a_program_that_hangs_is_ended(self):
        started = time.monotonic()
        self.assertEqual(self.ask("time.sleep(60)", seconds=1), [])
        self.assertLess(time.monotonic() - started, 8)

    def test_a_helper_in_a_session_of_its_own(self):
        started = time.monotonic()
        self.assertEqual(self.ask("""
            if os.fork():
                sys.exit()
            os.setsid()
            time.sleep(6)
            """, seconds=1), [])
        self.assertLess(time.monotonic() - started, 5)

    def test_endless_output(self):
        started = time.monotonic()
        self.assertEqual(self.ask("while True: print('x' * 1000)", seconds=1), [])
        self.assertLess(time.monotonic() - started, 5)

    def test_no_program(self):
        with mock.patch("panel.limits.PLACES", ()):
            self.assertEqual(limits.ask_codex({"PATH": "/nowhere"}), [])


class Rows(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = connect(Path(folder.name) / "panel.db")
        self.addCleanup(self.db.close)

    def row(self, *readings, agent="codex", at=NOW - 60, now=NOW, **options):
        limits.store(self.db, agent, readings, at)
        found = limits.rows(self.db, [agent], now, **options)
        self.assertEqual(len(found), 1)
        return found[0]

    def test_older_reading_never_replaces_a_newer_one(self):
        limits.store(self.db, "codex", [(WEEK, 50, RESET)], NOW)
        limits.store(self.db, "codex", [(WEEK, 90, RESET)], NOW - 1)
        self.assertEqual(limits.latest(self.db), {"codex": [(WEEK, 50, RESET, NOW)]})

    def test_ok(self):
        row = self.row((WEEK, 62, RESET))
        self.assertEqual((row["window"], row["left"], row["status"], row["runs_out"]), ("week", 62, "ok", None))
        self.assertAlmostEqual(row["pace"], .76, 2)

    def test_too_fast(self):
        row = self.row((WEEK, 20, RESET))
        self.assertEqual(row["status"], "too fast")
        self.assertTrue(NOW < row["runs_out"] < RESET)

    def test_too_early_to_judge(self):
        row = self.row((WEEK, 90, NOW + 6.9 * DAY))
        self.assertEqual((row["pace"], row["status"]), (None, "ok"))

    def test_nearly_used(self):
        self.assertEqual(self.row((WEEK, 12, NOW + .7 * DAY))["status"], "nearly used")

    def test_used_up_until_its_reset(self):
        self.assertEqual(self.row((WEEK, 0, RESET), at=NOW - DAY)["status"], "used up")

    def test_renewed(self):
        self.assertEqual(self.row((WEEK, 40, NOW - 1))["status"], "renewed")

    def test_old_reading(self):
        self.assertEqual(self.row((WEEK, 62, RESET), at=NOW - 2400)["status"], "ok")
        self.assertEqual(self.row((WEEK, 62, RESET), at=NOW - 2400, now=NOW + 1)["status"], "old reading")

    def test_idle(self):
        self.assertEqual(self.row((FIVE, 100, 0))["status"], "idle")

    def test_leading_window(self):
        row = self.row((WEEK, 62, RESET), (FIVE, 0, NOW + 3600))
        self.assertEqual((row["window"], row["status"]), ("5 hours", "used up"))
        self.assertEqual(row["others"], [{"window": "week", "left": 62, "status": "ok"}])
        row = self.row((FIVE, 60, NOW + 9000), (WEEK, 50, RESET), at=NOW - 30)
        self.assertEqual(row["window"], "week")

    def test_window_that_is_no_longer_reported(self):
        limits.store(self.db, "codex", [(FIVE, 0, NOW + 3600)], NOW - 600)
        row = self.row((WEEK, 46, NOW + 5 * DAY))
        self.assertEqual((row["window"], row["others"]),
                         ("week", [{"window": "5 hours", "left": None, "status": "not reported"}]))

    def test_unknown_window_has_no_pace(self):
        row = self.row((43200, 50, RESET))
        self.assertEqual((row["window"], row["status"]), ("30 days", "ok"))

    def test_claude_without_figures(self):
        for state in ("no current reading", "claude not found", "not reported"):
            limits.claude_state(self.db, state)
            row, = limits.rows(self.db, ["claude"], NOW)
            self.assertEqual((row["left"], row["status"], row["window"]), (None, state, None))
        row, = limits.rows(self.db, ["claude"], NOW, claude_limits=False)
        self.assertEqual(row["status"], "switched off")

    def test_claude_failure_keeps_the_last_reading(self):
        limits.claude_state(self.db, "no current reading")
        self.assertEqual(self.row((WEEK, 62, RESET), agent="claude")["status"], "ok")
        limits.claude_state(self.db, "not reported")
        self.assertIsNone(self.row((WEEK, 62, RESET), agent="claude")["left"])

    def test_nothing_read_yet(self):
        found = limits.rows(self.db, ["codex", "claude"], NOW)
        self.assertEqual([row["status"] for row in found], ["no current reading"] * 2)

    def test_most_urgent_first(self):
        limits.store(self.db, "claude", [(WEEK, 62, RESET)], NOW)
        limits.store(self.db, "codex", [(WEEK, 20, RESET)], NOW)
        self.assertEqual([row["agent"] for row in limits.rows(self.db, ["claude", "codex"], NOW)], ["codex", "claude"])


if __name__ == "__main__":
    unittest.main()
