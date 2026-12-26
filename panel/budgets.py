"""The real limits of Claude Code and Codex in a scenario for routing.py."""

import contextlib
import copy
import os
import tempfile
import time
from pathlib import Path

import routing
from panel import config, limits, recorder

AGENTS = ("claude", "codex")
WEEK_SECONDS = limits.WEEK * 60


class BudgetError(ValueError):
    """A provider without a figure that can be trusted."""


def _age(seconds):
    days, hours = int(seconds // 86400), int(seconds // 3600)
    count, unit = (days, "day") if days else (hours, "hour") if hours else (int(seconds // 60), "minute")
    return f"{count} {unit}{'' if count == 1 else 's'} old"


def _week(agent, readings, now):
    """(left, elapsed, age) of the weekly window now. The week of an unused limit has not begun. A Codex reading from
    its logs is used at any age until its reset, since later use on this computer would have left a newer one, and its
    age is told. A Claude reading has to be current."""
    newest = max((read_at for *_, read_at in readings), default=0)
    for minutes, left, reset, read_at in readings:
        if minutes != limits.WEEK or (agent == "codex" and read_at < newest):
            continue
        if agent == "claude" and now - read_at > limits.OLD:
            raise BudgetError(f"{agent}: the last reading is {_age(now - read_at)}")
        if not reset and left >= 100:
            return left, 0, now - read_at
        if reset <= now:
            raise BudgetError(f"{agent}: the limit was renewed after the last reading")
        elapsed = 100 * (now - (reset - WEEK_SECONDS)) / WEEK_SECONDS
        return left, min(100, max(0, elapsed)), now - read_at
    raise BudgetError(f"{agent}: no reading of the weekly limit")


def fill(scenario, readings, now):
    """(new scenario, notes). Only claude and codex change; the rest stays as it was."""
    scenario, notes = copy.deepcopy(scenario), []
    for agent in AGENTS:
        if agent not in scenario["providers"]:
            continue
        mine = readings.get(agent, [])
        left, elapsed, age = _week(agent, mine, now)
        scenario["providers"][agent].update(left=round(left, 2), elapsed=round(elapsed, 2))
        if age > limits.OLD:
            notes.append(f"{agent}: the reading is {_age(age)}")
        newest = max(read_at for *_, read_at in mine)
        if any(minutes == limits.FIVE_HOURS and left <= 0 and reset > now and read_at == newest
               for minutes, left, reset, read_at in mine):
            blocked = scenario.setdefault("blocked", [])
            if agent not in blocked:
                blocked.append(agent)
    return scenario, notes


def write_budgets(paths, configuration, source, target, now=None):
    """Write the scenario with real limits to `target`. Returns the notes."""
    now = time.time() if now is None else now
    source, target = Path(source), Path(target)
    if os.path.realpath(source) == os.path.realpath(target):
        raise config.ConfigError("Choose another file for --out: the scenario itself is never overwritten.")
    try:
        scenario, _ = routing.load_config(source)
    except (OSError, ValueError, RecursionError) as error:
        raise config.ConfigError(f"{source}: {error}") from None
    result = config.refresh(paths, configuration, now, ask=[agent for agent in AGENTS if agent in scenario["providers"]])
    if "codex" in scenario["providers"] and not (result and result["complete"] and not result["waiting"]):
        # An unread log can hold a newer reading.
        raise BudgetError("Not all logs have been read yet. Nothing was written. Try again in a minute.")
    with contextlib.closing(recorder.connect(paths.database)) as connection:
        readings, state = limits.latest(connection), limits.claude_state(connection)
    if not configuration["claude_limits"]:
        state = limits.SWITCHED_OFF
    if state == limits.NOT_REPORTED:
        readings.pop("claude", None)  # a reading from before is no longer true
    try:
        filled, notes = fill(scenario, readings, now)
    except BudgetError as error:
        reason = f" ({state})" if str(error).startswith("claude") and state != "ok" else ""
        raise BudgetError(f"{error}{reason}. Nothing was written.") from None
    if result and result["failed"]:
        notes.append(f"{result['failed']} logs could not be read, so a newer Codex reading may be missing")
    descriptor, part = tempfile.mkstemp(dir=target.parent, prefix=".budgets-", suffix=".json")
    try:
        with open(descriptor, "w", encoding="utf-8") as file:
            file.write(config.as_json(filled))
        routing.load_config(part)
        os.replace(part, target)
    except BaseException:
        os.unlink(part)
        raise
    return notes
