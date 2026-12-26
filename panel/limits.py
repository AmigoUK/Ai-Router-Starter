"""What is left of the limits of Codex and Claude Code, and whether it lasts until the reset.

Codex writes its limits into its session logs. Claude Code is asked with a control request that runs no model; the
request is not officially documented, so every unknown answer counts as no reading. An old reading always says so."""

import json
import math
import shutil
import subprocess
from pathlib import Path

from panel.recorder import moment

HOUR, DAY = 3600, 86400
FIVE_HOURS, WEEK = 300, 10080  # minutes
OLD = 2400  # seconds after which a reading no longer counts as current
NO_READING, NOT_FOUND, NOT_REPORTED = "no current reading", "claude not found", "not reported"
SWITCHED_OFF = "switched off"
URGENCY = ["used up", "too fast", "nearly used", "old reading", "ok", "renewed", "idle",
           NOT_REPORTED, NO_READING, NOT_FOUND, SWITCHED_OFF]
CURRENT = URGENCY[:5]  # states in which a window restricts work
COMMAND = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
           "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "user"]


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def codex_reading(entry):
    """[(minutes of the window, percentage left, reset)] of a log line, [] when it has none. One wrong window refuses
    the whole reading. A window is known by its length: a plan can have one only, in either place."""
    payload = entry.get("payload") if isinstance(entry, dict) and entry.get("type") == "event_msg" else None
    found = payload.get("rate_limits") if isinstance(payload, dict) else None
    if not isinstance(found, dict) or found.get("limit_id") not in (None, "codex"):
        return []
    readings = []
    for name in ("primary", "secondary"):
        window = found.get(name)
        if window is None:
            continue
        if not isinstance(window, dict):
            return []
        used, minutes, reset = (window.get(key) for key in ("used_percent", "window_minutes", "resets_at"))
        reset = 0 if reset is None else reset
        if not _number(used) or not 0 <= used <= 100 or type(minutes) is not int or minutes <= 0 or not _number(reset):
            return []
        readings.append((minutes, 100 - used, reset))
    return readings


def claude_answer(output):
    """(state, readings) from what claude printed. The state is "ok" or a reason why there are no readings."""
    for line in output.splitlines():
        try:
            answer = json.loads(line)["response"]
            if answer["request_id"] != "get_usage" or answer["subtype"] != "success":
                continue
            answer = answer["response"]
            if answer["rate_limits_available"] is False:
                return NOT_REPORTED, []
            windows = answer["rate_limits"]
            readings = []
            for name, minutes in (("five_hour", FIVE_HOURS), ("seven_day", WEEK)):
                window = windows.get(name)
                if window is None:
                    continue
                used, reset = window["utilization"], window.get("resets_at")
                reset = 0 if reset is None else moment(reset)
                if not _number(used) or not 0 <= used <= 100 or reset is None:
                    return NO_READING, []
                readings.append((minutes, 100 - used, reset))
            if readings:
                return "ok", readings
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            continue
    return NO_READING, []


def ask_claude(environment, run=subprocess.run):
    """Ask the installed claude, with the user's subscription: keys and settings of other profiles are left out."""
    program = shutil.which("claude", path=environment.get("PATH"))
    if not program:
        usual = Path.home() / ".local/bin/claude"
        if not usual.is_file():
            return NOT_FOUND, []
        program = str(usual)
    environment = {key: value for key, value in environment.items()
                   if key == "CLAUDE_CONFIG_DIR" or not key.startswith(("ANTHROPIC_", "CLAUDE_"))}
    requests = [{"type": "control_request", "request_id": name, "request": {"subtype": name}}
                for name in ("initialize", "get_usage")]
    try:
        done = run([program, *COMMAND], input="".join(json.dumps(request) + "\n" for request in requests),
                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=18, text=True, encoding="utf-8",
                   env=environment)
    except (OSError, ValueError, subprocess.SubprocessError):
        return NO_READING, []
    return claude_answer(done.stdout) if done.returncode == 0 else (NO_READING, [])


def put(connection, agent, readings, at):
    """Keep the newest reading of each window, inside the transaction of the caller."""
    connection.executemany(
        "INSERT INTO readings VALUES(?,?,?,?,?) ON CONFLICT(agent, minutes) DO UPDATE SET left=excluded.left, "
        "reset=excluded.reset, read_at=excluded.read_at WHERE excluded.read_at >= readings.read_at",
        [(agent, minutes, left, reset, at) for minutes, left, reset in readings])


def store(connection, agent, readings, at):
    with connection:
        put(connection, agent, readings, at)


class CodexWatcher:
    """Finds the newest limits of Codex while the recorder reads its logs."""

    def __init__(self):
        self.at, self.readings = 0, []

    def entry(self, agent, entry, at):
        if agent == "codex" and at >= self.at:
            readings = codex_reading(entry)
            if readings:
                self.at, self.readings = at, readings

    def save(self, connection):
        put(connection, "codex", self.readings, self.at)


def claude_state(connection, value=None):
    """How the last question to claude ended; with a value, store it."""
    if value is not None:
        with connection:
            connection.execute("INSERT OR REPLACE INTO meta VALUES('claude', ?)", (value,))
        return value
    row = connection.execute("SELECT value FROM meta WHERE key='claude'").fetchone()
    return row[0] if row else NO_READING


def latest(connection):
    """{agent: [(minutes, left, reset, read_at)]}"""
    found = {}
    for agent, *reading in connection.execute("SELECT agent, minutes, left, reset, read_at FROM readings ORDER BY minutes"):
        found.setdefault(agent, []).append(tuple(reading))
    return found


def window_name(minutes):
    if minutes == WEEK:
        return "week"
    for unit, name in ((1440, "days"), (60, "hours"), (1, "minutes")):
        if minutes % unit == 0:
            return f"{minutes // unit} {name}"


def _row(agent, minutes, left, reset, read_at, now):
    """Pace compares the part used with the part of the window that had passed at the reading: over 1, it runs out
    before the reset."""
    pace = runs_out = None
    if reset and reset <= now:
        status = "renewed"
    elif left <= 0:
        status = "used up"
    elif minutes == FIVE_HOURS and left >= 100:
        status = "idle"
    else:
        if reset:
            start = reset - minutes * 60
            elapsed = min(1, max(0, (read_at - start) / (reset - start)))
            if elapsed >= .1:
                pace = (100 - left) / (100 * elapsed)
            if pace and pace > 1:
                runs_out = start + (read_at - start) * 100 / (100 - left)
        status = "too fast" if runs_out else "nearly used" if left <= 15 else "ok"
    return {"agent": agent, "window": window_name(minutes), "left": left, "pace": pace, "runs_out": runs_out,
            "reset": reset or None, "read_at": read_at, "status": status}


def _nothing(agent, status):
    return {"agent": agent, "window": None, "left": None, "pace": None, "runs_out": None, "reset": None,
            "read_at": None, "status": status, "others": []}


def _leading(rows):
    """The window that restricts work: an empty one, then the one that runs out, then the one with the least left.
    Old readings only stand in when there is nothing newer."""
    current = [row for row in rows if row["status"] in CURRENT]
    current = [row for row in current if row["status"] != "old reading"] or current
    if not current:
        return min(rows, key=lambda row: URGENCY.index(row["status"]))
    return min(current, key=lambda row: (0, 0) if row["left"] <= 0 else
               (1, -row["pace"]) if row["runs_out"] else (2, row["left"]))


def rows(connection, agents, now, claude_limits=True):
    """One row per agent, the most urgent first, with its other windows in short."""
    found, result = latest(connection), []
    state = claude_state(connection)
    for agent in agents:
        readings = found.get(agent, [])
        if agent == "claude" and not claude_limits:
            result.append(_nothing(agent, SWITCHED_OFF))
            continue
        if agent == "claude" and (state == NOT_REPORTED or not readings):
            result.append(_nothing(agent, NO_READING if state == "ok" else state))
            continue
        if not readings:
            result.append(_nothing(agent, NO_READING))
            continue
        mine = [_row(agent, *reading, now) for reading in readings]
        newest = max(row["read_at"] for row in mine)
        for row in mine:
            # Claude can leave out a window for a while that has not begun.
            if newest - row["read_at"] > (DAY if agent == "claude" else 0):
                row["status"] = NOT_REPORTED
            elif now - row["read_at"] > OLD and row["status"] in CURRENT and row["status"] != "used up":
                row["status"] = "old reading"
        lead = _leading(mine)
        lead["others"] = [
            {"window": row["window"], "status": row["status"],
             "left": row["left"] if row["status"] in CURRENT and row["status"] != "old reading" else None}
            for row in mine if row is not lead]
        result.append(lead)
    return sorted(result, key=lambda row: (URGENCY.index(row["status"]), row["agent"]))
