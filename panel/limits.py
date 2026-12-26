"""What is left of the limits of Codex and Claude Code, and whether it lasts until the reset.

Both programs are asked with a request that runs no model. The requests can change with an update, so every unknown
answer counts as no reading. Codex also writes its limits into its session logs, which stand in when it cannot be
asked. An old reading always says so."""

import contextlib
import json
import os
import selectors
import shutil
import signal
import subprocess
import time
from pathlib import Path

from panel.recorder import moment

HOUR, DAY = 3600, 86400
FIVE_HOURS, WEEK, YEAR = 300, 10080, 527040  # minutes
ANSWER = 5_000_000  # bytes; codex says far less
OLD = 2400  # seconds after which a reading no longer counts as current
NO_READING, NOT_FOUND, NOT_REPORTED = "no current reading", "claude not found", "not reported"
SWITCHED_OFF = "switched off"
URGENCY = ["used up", "too fast", "nearly used", "old reading", "ok", "renewed", "idle",
           NOT_REPORTED, NO_READING, NOT_FOUND, SWITCHED_OFF]
CURRENT = URGENCY[:5]  # states in which a window restricts work
PLACES = (Path.home() / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin"))  # cron knows few folders
COMMAND = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
           "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "user"]


def _number(value):
    """A number that can be a percentage, a length or a time; the size is checked first, as an integer can be huge."""
    return type(value) in (int, float) and -1e12 < value < 1e12


def _codex_windows(found, names):
    """[(minutes of the window, percentage left, reset)], [] when there is none. One wrong window refuses the whole
    reading. A window is known by its length: a plan can have one only, in either place."""
    limit_id, *names = names
    if not isinstance(found, dict) or found.get(limit_id) not in (None, "codex"):
        return []
    readings = []
    for name in ("primary", "secondary"):
        window = found.get(name)
        if window is None:
            continue
        if not isinstance(window, dict):
            return []
        used, minutes, reset = (window.get(key) for key in names)
        reset = 0 if reset is None else reset
        if not _number(used) or not 0 <= used <= 100 or type(minutes) is not int or (
                not 0 < minutes <= YEAR) or not _number(reset) or reset < 0:
            return []
        readings.append((minutes, 100 - used, reset))
    return readings


def codex_reading(entry):
    """The limits in a line of a Codex log."""
    payload = entry.get("payload") if isinstance(entry, dict) and entry.get("type") == "event_msg" else None
    found = payload.get("rate_limits") if isinstance(payload, dict) else None
    return _codex_windows(found, ("limit_id", "used_percent", "window_minutes", "resets_at"))


def codex_answer(message):
    """The limits in the answer of the installed codex."""
    result = message.get("result")
    if not isinstance(result, dict):
        return []
    each = result.get("rateLimitsByLimitId")
    found = each.get("codex") if isinstance(each, dict) else None
    return _codex_windows(found or result.get("rateLimits"), ("limitId", "usedPercent", "windowDurationMins", "resetsAt"))


def _lines_until(descriptor, deadline):
    """Lines from a pipe until its end, the deadline or ANSWER bytes, whoever still holds the other side."""
    rest, size = b"", 0
    with selectors.DefaultSelector() as selector:
        selector.register(descriptor, selectors.EVENT_READ)
        while size < ANSWER and selector.select(max(0, deadline - time.monotonic())):
            piece = os.read(descriptor, 65536)
            if not piece:
                return
            size += len(piece)
            *lines, rest = (rest + piece).split(b"\n")
            yield from lines


def _program(name, environment):
    """The path of an installed program, None without one."""
    return shutil.which(name, path=environment.get("PATH")) or next(
        (str(folder / name) for folder in PLACES if (folder / name).is_file()), None)


def ask_codex(environment, seconds=15):
    """Ask the installed codex, with the user's subscription. [] when there is no usable answer."""
    program = _program("codex", environment)
    if not program:
        return []
    environment = {key: value for key, value in environment.items() if key not in ("OPENAI_API_KEY", "CODEX_API_KEY")}
    requests = [{"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "ai-router-panel", "version": "1"}}},
                {"method": "initialized"}, {"id": 2, "method": "account/rateLimits/read", "params": {}}]
    try:
        # A session of its own, so that a helper started by codex ends with it.
        process = subprocess.Popen([program, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, env=environment, start_new_session=True)
    except (OSError, ValueError):
        return []
    try:
        # codex ends as soon as its input ends, so the input stays open until the answer is there.
        os.write(process.stdin.fileno(), "".join(json.dumps(request) + "\n" for request in requests).encode())
        for line in _lines_until(process.stdout.fileno(), time.monotonic() + seconds):
            try:
                message = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(message, dict) and message.get("id") == 2:
                return codex_answer(message)
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):  # before wait(), so the number cannot belong to another program yet
            os.killpg(process.pid, signal.SIGKILL)
        process.stdin.close()
        process.stdout.close()
        process.wait()
    return []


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
    program = _program("claude", environment)
    if not program:
        return NOT_FOUND, []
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
