"""Invented data for python3 -m panel --demo. Nothing of the user is read."""

import contextlib
import datetime
import os
import random

from panel import config, limits, recorder

HOUR, DAY = 3600, 86400
PROJECTS = {"website": .9, "api": .7, "mobile-app": .5}  # how likely a day has work on it


def _sessions(now):
    """(project, agent, start, end): work in progress, work earlier today, and ten weeks of working days before."""
    yield "website", "claude", now - 42 * 60, now - 20
    yield "api", "codex", now - 3 * HOUR, now - 1.6 * HOUR
    yield "website", "claude", now - 4.5 * HOUR, now - 2.2 * HOUR
    chance = random.Random(1)
    today = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).replace(hour=9, minute=0, second=0, microsecond=0)
    for back in range(1, 71):
        morning = today - datetime.timedelta(back)
        for project, likely in PROJECTS.items():
            for agent, most in (("claude", 3.5), ("codex", 2)):
                works, start, length = chance.random(), chance.uniform(0, 5), chance.uniform(.3, most)
                if morning.weekday() < 5 and works < likely:
                    start = morning.timestamp() + start * HOUR
                    yield project, agent, start, start + length * HOUR


def demo(folder, now):
    """(paths, configuration) of a panel with invented data below `folder`."""
    paths = config.Paths(folder, {})
    for source in paths.logs:
        source.root.mkdir(parents=True)
    with contextlib.closing(recorder.connect(paths.database)) as connection:
        with connection:
            for number, (project, agent, start, end) in enumerate(_sessions(now)):
                log, place = f"{number}.jsonl", f"/demo/{project}"
                connection.execute(
                    "INSERT INTO logs(agent, log, session, folder, project, main) VALUES(?,?,?,?,?,1)",
                    (agent, log, str(number), place, place))
                connection.execute("INSERT INTO periods VALUES(?,?,?,?)", (agent, log, start, end))
            connection.executemany("INSERT OR REPLACE INTO meta VALUES(?,?)", [("recorded", now), ("tried", now)])
        limits.claude_state(connection, "ok")
        limits.store(connection, "claude", [(limits.WEEK, 62, now + 3.5 * DAY), (limits.FIVE_HOURS, 71, now + 2 * HOUR)], now)
        limits.store(connection, "codex", [(limits.WEEK, 24, now + 2.5 * DAY)], now - 600)
    zone = config.local_timezone(os.environ) or "UTC"
    return paths, {**config.defaults(paths), "title": "AI panel", "timezone": zone}
