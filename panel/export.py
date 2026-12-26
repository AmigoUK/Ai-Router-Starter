"""One month of project time as a CSV file, and a copy of every file that was exported."""

import csv
import io
import json
import re
import unicodedata

TABLE = """CREATE TABLE IF NOT EXISTS exports(
    id INTEGER PRIMARY KEY, at REAL, month TEXT, projects TEXT, hours REAL, csv TEXT)"""


def _cell(name):
    """A project name that a spreadsheet would run as a formula, also after skipping blanks, becomes text."""
    start = next((c for c in name if not c.isspace() and unicodedata.category(c)[0] != "C"), "")
    return "'" + name if start in tuple("=+-@") or name[:1] in ("\t", "\r") else name


def _file(rows):
    """(text, hours) with one row per day and project. rows: {project: {day: hours}}"""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["date", "project", "hours"])
    lines = sorted((day, project, hours) for project, days in rows.items() for day, hours in days.items())
    writer.writerows([day, _cell(project), f"{hours:.2f}"] for day, project, hours in lines)
    return out.getvalue(), round(sum(hours for *_, hours in lines), 2)


def _name(month, projects):
    if projects is None:
        tail = ""
    elif len(projects) == 1:
        tail = "-" + (re.sub(r"[^A-Za-z0-9._-]+", "-", projects[0]).strip(".-")[:60] or "project")
    else:
        tail = f"-{len(projects)}-projects"
    return f"agent-time-{month}{tail}.csv"


def build(found, month, projects=None):
    """The file of a month from its report. projects: names, or None for all. left_out: hours without a project."""
    rows = {row["project"]: row["days"] for row in found["projects"]}
    if projects is not None:
        if (not isinstance(projects, list) or not projects or not all(isinstance(p, str) for p in projects)
                or len(set(projects)) < len(projects) or set(projects) - set(rows)):
            raise ValueError("Choose projects from the list.")
        rows = {project: rows[project] for project in projects}
    text, hours = _file(rows)
    return {"name": _name(month, projects), "csv": text, "hours": hours,
            "left_out": found["unassigned"]["work"] if projects is None else 0}


def keep(connection, result, month, projects, now, names):
    """names: {folder: shown name}. The folders of chosen projects are kept, since names can change."""
    if projects is not None:
        projects = sorted(folder for folder, name in names.items() if name in projects)
    with connection:
        connection.execute(TABLE)
        connection.execute("INSERT INTO exports(at, month, projects, hours, csv) VALUES(?,?,?,?,?)",
                           (now, month, json.dumps(projects), result["hours"], result["csv"]))


def changed(connection, found, month, names):
    """Both sums when a month no longer has the figures of its last export; each choice of projects has its own."""
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE name='exports'").fetchone():
        return None
    for _, at, projects, exported, text in connection.execute(
            "SELECT max(id), at, projects, hours, csv FROM exports WHERE month=? GROUP BY projects ORDER BY id DESC",
            (month,)):
        folders = json.loads(projects)
        chosen = None if folders is None else {names.get(folder) for folder in folders}
        present, current = _file({row["project"]: row["days"] for row in found["projects"]
                                  if chosen is None or row["project"] in chosen})
        if present != text:
            return {"exported": exported, "current": current, "at": at}
    return None
