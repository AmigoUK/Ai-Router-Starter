"""When agents worked, kept for good: Claude Code deletes the session logs this is read from.

An event is a log line that shows an agent at work. Events at most GAP seconds apart form a period. The wait before a
message of the user is never part of one. Only times, folder names, ids and counts are kept."""

import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import sqlite3
import stat
import time
from collections import namedtuple
from pathlib import Path

from panel.projects import project_folder

Source = namedtuple("Source", "agent root")  # agent: "claude" or "codex"

GAP = 300
EARLIEST = 1704067200  # 1 January 2024 UTC: an earlier time in a log is wrong
WAIT = 3600  # events up to this far ahead are read later: the clock may have been set back
LATE = 900
LINE = 20_000_000  # a longer line is skipped
SHARE = 200_000_000  # bytes read of one log in one run, so that no log holds up the others
CLAUDE_WORK = {"assistant", "api-request", "call-started"}
CODEX_WORK = {"token_count", "item_completed", "task_complete"}

TABLES = """
CREATE TABLE IF NOT EXISTS periods(agent TEXT, log TEXT, start REAL, end REAL, PRIMARY KEY(agent, log, start));
CREATE TABLE IF NOT EXISTS logs(agent TEXT, log TEXT, session TEXT, folder TEXT, project TEXT, main INTEGER,
    born REAL, inode INTEGER, offset INTEGER, skipping INTEGER, start REAL, last REAL, seen REAL,
    mtime INTEGER, mark TEXT,
    PRIMARY KEY(agent, log));
CREATE TABLE IF NOT EXISTS readings(agent TEXT, minutes INTEGER, left REAL, reset REAL, read_at REAL,
    PRIMARY KEY(agent, minutes));
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value REAL);
INSERT OR IGNORE INTO meta VALUES('created', CAST(strftime('%s', 'now') AS REAL));
"""


def moment(text):
    """Seconds since 1970 of an ISO 8601 time, which is UTC when it names no offset; None when it is not a time."""
    try:
        at = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        return (at if at.tzinfo else at.replace(tzinfo=datetime.timezone.utc)).timestamp()
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def usable(at, born, now):
    """Lines from before the session was born are history copied from the session it was forked from."""
    return max(EARLIEST, born) <= at <= now + 60


def _entry(entry, part):
    """(time, type, the dictionary in entry[part] or None) of a log line."""
    if not isinstance(entry, dict) or not isinstance(entry.get("type"), str):
        return None, "", None
    value = entry.get(part)
    return moment(entry.get("timestamp")), entry["type"], value if isinstance(value, dict) else None


def claude_event(entry):
    """(time, whether the wait before it is left out) of a line that shows work, else None."""
    at, kind, message = _entry(entry, "message")
    if at is None:
        return None
    if kind in CLAUDE_WORK:
        return at, False
    if kind != "user" or message is None:
        return None
    content = message.get("content")
    result = isinstance(content, list) and any(
        isinstance(block, dict) and block.get("type") == "tool_result" for block in content)
    origin = entry.get("origin")
    human = not origin or (isinstance(origin, dict) and origin.get("kind") == "human")
    return at, bool(human and not result and not entry.get("isMeta") and not entry.get("isSidechain"))


def codex_event(entry):
    """The same for Codex. task_started opens each turn, so the wait before it was for the user."""
    at, kind, payload = _entry(entry, "payload")
    if at is None or payload is None:
        return None
    if kind == "response_item":
        return at, False
    event = payload.get("type")
    if kind != "event_msg" or not isinstance(event, str):
        return None
    if event == "task_started":
        return at, True
    return (at, False) if event in CODEX_WORK else None


def advance(period, at, cut):
    """The open period (start, last) after an event. An event older than the last one changes nothing."""
    if period is None:
        return at, at
    if at <= period[1]:
        return period
    if cut or at - period[1] > GAP:
        return at, at
    return period[0], at


def connect(path, readonly=False):
    path = Path(path).absolute()
    if readonly:
        return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600)
    connection = sqlite3.connect(path, timeout=15)
    try:
        connection.executescript(TABLES)
    except sqlite3.Error:
        connection.close()
        raise
    return connection


def _text(value):
    """A name from a log in a form that SQLite can store."""
    return value[:4096].encode("utf-8", "replace").decode() if isinstance(value, str) else ""


def _lines(file, position, skipping):
    """(end position, line, whether a line is being skipped). A line over LINE bytes comes in pieces, as None.
    A shorter line without its end is still being written and is left for the next run."""
    file.seek(position)
    while line := file.readline(LINE):
        whole = line.endswith(b"\n")
        if not whole and len(line) < LINE and not skipping:
            return
        position += len(line)
        yield position, line if whole and not skipping else None, not whole
        skipping = not whole


def _parse(line):
    try:
        entry = json.loads(line) if line else None
    except (ValueError, RecursionError):
        return None
    return entry if isinstance(entry, dict) else None


def _mark(descriptor, position):
    """A checksum of the last bytes that were read, which tells whether a log was rewritten in place."""
    length = min(1024, position)
    return hashlib.sha256(os.pread(descriptor, length, position - length)).hexdigest()[:16]


def _rename(connection, agent, old, new):
    connection.execute(
        "INSERT INTO periods SELECT agent, ?, start, end FROM periods WHERE agent=? AND log=? "
        "ON CONFLICT(agent, log, start) DO UPDATE SET end=max(end, excluded.end)", (new, agent, old))
    connection.execute("DELETE FROM periods WHERE agent=? AND log=?", (agent, old))
    connection.execute("UPDATE OR REPLACE logs SET log=? WHERE agent=? AND log=?", (new, agent, old))


def _read(connection, agent, log, descriptor, now, until, watcher):
    """Add what one log gained. Returns (events, whether its end was reached, whether there was anything to read, whether
    an event ahead of the clock has to wait)."""
    info = os.fstat(descriptor)
    row = connection.execute(
        "SELECT session, folder, project, born, inode, offset, skipping, start, last, mtime, mark FROM logs "
        "WHERE agent=? AND log=?", (agent, log)).fetchone()
    session, folder, project, born, inode, position, skipping, start, last, mtime, mark = (
        row or ("", "", None, 0, None, 0, 0, None, None, None, None))
    before = None
    if row and inode == info.st_ino and position == info.st_size and mtime == info.st_mtime_ns:
        return 0, True, False, False
    if row and (inode != info.st_ino or position > info.st_size or mark != _mark(descriptor, position)):
        # A new, shortened or rewritten file is read from its start.
        before, session, folder, project, born, position, skipping, start = session, "", "", None, 0, 0, 0, None
    period = None if start is None else (start, last)
    parse_event = codex_event if agent == "codex" else claude_event
    end, events, done, waits, touched = position, 0, True, False, {}
    with open(descriptor, "rb", closefd=False) as file:
        for reached, line, piece in _lines(file, position, bool(skipping)):
            entry = _parse(line)
            event = parse_event(entry)
            if event and now + 60 < event[0] <= now + WAIT:
                if before is not None:  # the old log keeps its place until this one can be read
                    return 0, True, False, True
                waits = True
                break
            end, skipping = reached, piece
            if time.monotonic() > until or end - position > SHARE:
                done = end == info.st_size
            if entry is not None:
                if agent == "codex":
                    payload = entry.get("payload")
                    if entry.get("type") == "session_meta" and isinstance(payload, dict) and not session:
                        session, folder = _text(payload.get("id")), _text(payload.get("cwd"))
                        born = moment(payload.get("timestamp")) or 0
                else:
                    session = session or _text(entry.get("sessionId"))
                    folder = folder or _text(entry.get("cwd"))
                if event and usable(event[0], born, now):
                    events += 1
                    period = advance(period, *event)
                    touched[period[0]] = period[1]
                if watcher:
                    at = moment(entry.get("timestamp"))
                    if at is not None and usable(at, born, now):
                        watcher.entry(agent, entry, at)
            if not done:
                break
    with connection:
        if before and before != session:  # another session took the name: the old one keeps its hours
            _rename(connection, agent, log, f"{log}#{before}")
            _rename(connection, agent, f"{log}#{session}", log)  # and gets the name back when it returns
        if before is not None:  # the folder may be gone by now: a session keeps the project it had
            known = connection.execute("SELECT project FROM logs WHERE agent=? AND log=? AND session=?",
                                       (agent, log, session)).fetchone()
            project = known[0] if known else None
        connection.executemany(
            "INSERT INTO periods VALUES(?,?,?,?) "
            "ON CONFLICT(agent, log, start) DO UPDATE SET end=max(end, excluded.end)",
            [(agent, log, a, b) for a, b in touched.items()])
        connection.execute(
            "INSERT OR REPLACE INTO logs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (agent, log, session, folder, project, int("/subagents/" not in f"/{log}"), born, info.st_ino, end,
             int(skipping), *(period or (None, None)), now, info.st_mtime_ns, _mark(descriptor, end)))
        if watcher:
            watcher.save(connection)
    return events, done, True, waits


def _find(root, on_error, until):
    """Paths of the logs below a folder, in parts. Links are never followed."""
    found = []
    for folder, _, names, descriptor in os.fwalk(root, onerror=on_error, follow_symlinks=False):
        parts = Path(folder).relative_to(root).parts
        for name in sorted(names):
            if name.endswith(".jsonl"):
                with contextlib.suppress(OSError):
                    if stat.S_ISREG(os.lstat(name, dir_fd=descriptor).st_mode):
                        found.append((*parts, name))
        if time.monotonic() > until:
            return found, False
    return found, True


def _open(root, parts):
    """Open a log folder by folder, so that a link put in the way since the search is refused."""
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    for number, part in enumerate(parts, 1):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        if number < len(parts):
            flags |= os.O_DIRECTORY
        try:
            following = os.open(part, flags, dir_fd=descriptor)
        finally:
            os.close(descriptor)
        descriptor = following
    return descriptor


def _find_projects(connection, home, complete):
    """Store the project of each new log, once: the folder may be deleted later. A folder that is gone already can
    belong to a project of another log, so it waits until all logs have been read."""
    new = connection.execute("SELECT DISTINCT folder FROM logs WHERE project IS NULL").fetchall()
    gone = [folder for folder, in new if folder and not os.path.isdir(folder)]
    found = {folder: project_folder(folder, home) for folder, in new if folder not in gone}
    if gone and complete:
        known = {p for p, in connection.execute("SELECT DISTINCT project FROM logs WHERE project <> ''")}
        known |= {p for p in found.values() if p}
        found |= {folder: project_folder(folder, home, known) for folder in gone}
    with connection:
        connection.executemany("UPDATE logs SET project=? WHERE folder=? AND project IS NULL",
                               [(_text(project), folder) for folder, project in found.items()])


def collect(connection, sources, home, now=None, seconds=45, watcher=None):
    """Record what all logs gained since the last run. Each log is a short transaction of its own; one that cannot
    be read is counted and left for the next run. The log read longest ago comes first. A watcher sees every entry
    with entry(agent, entry, at) and stores what it found with save(connection) in the transaction of the log."""
    now = time.time() if now is None else now
    until = time.monotonic() + seconds
    failed, events, good, read, waiting, complete = 0, 0, 0, 0, 0, True

    def on_error(_):
        nonlocal failed
        failed += 1

    seen = {(agent, log): at for agent, log, at in connection.execute("SELECT agent, log, seen FROM logs")}
    logs = []
    for number, source in enumerate(sources):
        if not Path(source.root).is_dir():
            continue
        found, whole = _find(source.root, on_error, time.monotonic() + 10)
        complete = complete and whole
        for parts in found:
            log = _text("/".join(parts))
            logs.append((seen.get((source.agent, log), 0), number, parts, log, source))
    for _, _, parts, log, source in sorted(logs, key=lambda item: item[:3]):
        if read and time.monotonic() > until:
            complete = False
            break
        try:
            descriptor = _open(source.root, parts)
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                    continue
                count, done, any_new, waits = _read(connection, source.agent, log, descriptor, now, until, watcher)
            finally:
                os.close(descriptor)
        except (OSError, ValueError, OverflowError, sqlite3.Error):
            failed += 1
            continue
        good += 1
        events += count
        read += any_new
        waiting += waits
        complete = complete and done
    _find_projects(connection, home, complete)
    with connection:
        values = {"tried": now, "unreadable": failed}
        if good or not failed:
            values["recorded"] = now
        connection.executemany("INSERT OR REPLACE INTO meta VALUES(?,?)", values.items())
    return {"events": events, "complete": complete, "failed": failed, "waiting": waiting}


def backup(connection, folder, now, keep=30):
    """One copy a day, the newest `keep` kept."""
    folder = Path(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    day = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date()
    target = folder / f"panel-{day}.db"
    if not target.exists():
        part = target.with_suffix(".part")
        part.unlink(missing_ok=True)
        part.touch(mode=0o600)
        with contextlib.closing(sqlite3.connect(part)) as copy:
            connection.backup(copy)
        os.replace(part, target)
    for old in sorted(folder.glob("panel-????-??-??.db"))[:-keep]:
        old.unlink()


def record(state, sources, home, now=None, watcher=None, seconds=45):
    """One recording into state/panel.db with its daily copy; None when another one is running."""
    now = time.time() if now is None else now
    state = Path(state)
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(state / "recorder.lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        with contextlib.closing(connect(state / "panel.db")) as connection:
            result = collect(connection, sources, home, now, seconds, watcher)
            backup(connection, state / "copies", now)
        return result
    finally:
        os.close(descriptor)


def recorder_state(connection, now):
    """at: the last recording that worked. failed: a later one did not. late: none for LATE seconds."""
    meta = dict(connection.execute("SELECT key, value FROM meta"))
    at = meta.get("recorded")
    return {"at": at, "late": now - (meta.get("created", 0) if at is None else at) > LATE,
            "failed": meta.get("tried", 0) > (at or 0), "unreadable": int(meta.get("unreadable", 0))}
