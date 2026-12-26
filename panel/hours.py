"""Hours per project, worked out from the recorded periods whenever they are shown. A corrected project name
therefore also corrects past months."""

import datetime
import re
from collections import defaultdict

from panel.projects import shown_names
from panel.recorder import GAP

DAY = 86400


def union(spans):
    """The same time without overlaps."""
    joined = []
    for start, end in sorted(spans):
        if joined and start <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(end, joined[-1][1]))
        else:
            joined.append((start, end))
    return joined


def cut(seconds):
    """Seconds as billed hours: whole hundredths, never rounded up."""
    return int(seconds / 36 + 1e-6) / 100


def day_start(date, timezone):
    return datetime.datetime.combine(date, datetime.time(), timezone).timestamp()


def month_bounds(text, timezone):
    """Start and end of a month "YYYY-MM"."""
    if not isinstance(text, str) or not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", text):
        raise ValueError("Choose a month from the list.")
    first = datetime.date.fromisoformat(text + "-01")
    following = (first + datetime.timedelta(31)).replace(day=1)
    return day_start(first, timezone), day_start(following, timezone)


def _days(spans, timezone):
    """Seconds per day of spans that do not overlap."""
    days = defaultdict(float)
    for start, end in spans:
        while start < end:
            date = datetime.datetime.fromtimestamp(start, timezone).date()
            stop = min(end, day_start(date + datetime.timedelta(1), timezone))
            days[date.isoformat()] += stop - start
            start = stop
    return days


def names(connection, chosen):
    """{project folder: shown name} of every project ever recorded."""
    folders = connection.execute("SELECT DISTINCT project FROM logs WHERE project <> ''")
    return shown_names([folder for folder, in folders], chosen)


def spans(connection, since, until, chosen):
    """[(project name or '', agent, start, end)] that touch the time asked for, uncut. Overlaps inside one session are
    joined, also when it was resumed in another log. Subagents work beside it and count each, for its project."""
    shown = names(connection, chosen)
    logs = {(agent, log): (session, project or "", main) for agent, log, session, project, main in
            connection.execute("SELECT agent, log, session, project, main FROM logs")}
    parents = {(agent, session): project for (agent, _), (session, project, main) in logs.items()
               if main and session and project}
    sessions = defaultdict(list)
    for agent, log, start, end in connection.execute(
            "SELECT agent, log, start, end FROM periods WHERE end >= ? AND start <= ?", (since, until)):
        session, project, main = logs.get((agent, log), ("", "", 1))
        if not main:
            project = parents.get((agent, session), project)
        key = shown.get(project, ""), agent, session or log, "" if main and session else log
        sessions[key].append((start, end))
    return [(project, agent, start, end) for (project, agent, *_), found in sessions.items()
            for start, end in union(found)]


def _hours(seconds):
    return round(seconds / 3600 + 1e-9, 2)


def _summary(found, timezone):
    days = _days(union((start, end) for _, start, end in found), timezone)
    days = {day: cut(seconds) for day, seconds in sorted(days.items())}
    agents = defaultdict(list)
    for agent, start, end in found:
        agents[agent].append((start, end))
    return {
        "work": round(sum(days.values()), 2),
        "session": _hours(sum(end - start for _, start, end in found)),
        "days": {day: hours for day, hours in days.items() if hours},
        "agents": {agent: _hours(sum(b - a for a, b in union(times))) for agent, times in sorted(agents.items())},
    }


def report(connection, since, until, timezone, chosen):
    """work: time with at least one agent at work, the figure to bill, as the sum of its days. session: all sessions
    added up. first: the first work ever recorded."""
    groups = defaultdict(list)
    for project, agent, start, end in spans(connection, since, until, chosen):
        start, end = max(start, since), min(end, until)
        if start < end:
            groups[project].append((agent, start, end))
    unassigned = _summary(groups.pop("", []), timezone)
    rows = [{"project": project, **_summary(found, timezone)} for project, found in groups.items()]
    rows = sorted((row for row in rows if row["work"] or row["session"]),
                  key=lambda row: (-row["work"], row["project"]))
    total = sum(row["session"] for row in rows) + unassigned["session"]
    for row in rows:
        row["share"] = 100 * row["session"] / total if total else 0
    first = connection.execute("SELECT min(start) FROM periods").fetchone()[0]
    return {"first": first, "projects": rows,
            "unassigned": {"work": unassigned["work"], "session": unassigned["session"]}}


def active(connection, now, chosen):
    """Projects an agent works on now: one line per project and agent, with the start of the current period."""
    since = {}
    # A day back: a session resumed in another log began in the first one, which may have been silent for long.
    for project, agent, start, end in spans(connection, now - DAY, now + 60, chosen):
        if project and end >= now - GAP:
            since[project, agent] = min(start, since.get((project, agent), now))
    return [{"project": project, "agent": agent, "since": start} for (project, agent), start in sorted(since.items())]
