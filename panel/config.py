"""Where the panel keeps its files, its configuration, and the questions of `python3 -m panel setup`."""

import contextlib
import json
import os
import tempfile
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from panel import limits, recorder
from panel.projects import shown_names

ASK_AGAIN = 600  # seconds between two questions to the same agent
AGENTS = {"claude": "Claude Code", "codex": "Codex"}


class ConfigError(ValueError):
    """Something in the configuration that has to be corrected by hand."""


class Paths:
    def __init__(self, home, environment):
        self.home = Path(home)
        self.environment = environment
        self.config = self.home / ".config/ai-router-panel/config.json"
        self.state = self.home / ".local/state/ai-router-panel"
        self.database = self.state / "panel.db"
        self.key = self.state / "key"
        self.logs = [
            recorder.Source("claude", Path(environment.get("CLAUDE_CONFIG_DIR") or self.home / ".claude") / "projects"),
            recorder.Source("codex", Path(environment.get("CODEX_HOME") or self.home / ".codex") / "sessions")]

    @property
    def sources(self):
        return [source for source in self.logs if source.root.is_dir()]


def is_timezone(name):
    try:
        return isinstance(name, str) and bool(name) and bool(ZoneInfo(name))
    except (KeyError, ValueError, OSError):
        return False


def local_timezone(environment, link=Path("/etc/localtime")):
    """The name of the computer's time zone, None when it has none."""
    name = environment.get("TZ", "").lstrip(":")
    if is_timezone(name):
        return name
    with contextlib.suppress(OSError):
        for target in (os.readlink(link), os.path.realpath(link)):
            name = target.partition("zoneinfo/")[2]
            if is_timezone(name):
                return name
    return None


def defaults(paths):
    return {"title": "AI panel", "timezone": local_timezone(paths.environment) or "UTC", "port": 8765,
            "claude_limits": True, "codex_limits": True, "projects": {}}


def is_port(value):
    return type(value) is int and 1024 <= value <= 65535


def _is_name(value):
    return isinstance(value, str) and value == value.strip() and 0 < len(value) <= 80 and value.isprintable()


def _is_project_name(value):
    """A name never looks like a folder: a project without a name of its own can be shown as its folder."""
    return _is_name(value) and not value.startswith("/")


CHECKS = {
    "title": (_is_name, "a text of 1 to 80 characters"),
    "timezone": (is_timezone, "a time zone such as Europe/London"),
    "port": (is_port, "a number between 1024 and 65535"),
    "claude_limits": (lambda value: type(value) is bool, "true or false"),
    "codex_limits": (lambda value: type(value) is bool, "true or false"),
    "projects": (lambda value: isinstance(value, dict) and all(
        folder.startswith("/") and _is_project_name(name) for folder, name in value.items()),
        "pairs of a folder and a name of 1 to 80 characters that does not begin with /"),
}


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ConfigError("a field appears twice")
    return data


def load(path):
    """The configuration. Nothing in a wrong file is ever replaced silently."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique)
    except ConfigError as error:
        raise ConfigError(f"{path}: {error}") from None
    except (ValueError, RecursionError):
        raise ConfigError(f"{path} is not valid JSON") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must hold one JSON object")
    for field, value in data.items():
        if field not in CHECKS:
            raise ConfigError(f"{path}: unknown field {field}")
        check, expected = CHECKS[field]
        if not check(value):
            raise ConfigError(f"{path}: {field} must be {expected}")
    if "claude_limits" in data:  # a file from before codex could be asked: an earlier no counts for both
        data = {"codex_limits": data["claude_limits"], **data}
    return {**defaults(Paths(Path.home(), os.environ)), **data}


def as_json(data):
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def save(path, data):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, part = tempfile.mkstemp(dir=path.parent, prefix=".config-")
    try:
        with open(descriptor, "w", encoding="utf-8") as file:
            file.write(as_json(data))
        os.replace(part, path)
    except BaseException:
        os.unlink(part)
        raise


def _is_due(connection, agent, now):
    """Whether an agent has not been asked for a while; if so, it counts as asked from now on."""
    with connection:  # one statement, so that of two at once only one asks
        return connection.execute(
            "INSERT INTO meta VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value "
            "WHERE value > excluded.value OR value <= excluded.value - ?", (f"{agent}_asked", now, ASK_AGAIN)).rowcount == 1


def _forget_other_profiles(connection, sources):
    """Limits belong to an account. With other folders of an agent, what was read before is no longer true."""
    for source in sources:
        key, place = f"{source.agent}_logs", str(source.root)
        row = connection.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if row and row[0] == place:
            continue
        with connection:
            if row:
                connection.execute("DELETE FROM readings WHERE agent=?", (source.agent,))
                connection.execute("DELETE FROM meta WHERE key IN (?, ?)", (source.agent, f"{source.agent}_asked"))
            connection.execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", (key, place))


def refresh(paths, configuration, now=None, ask=("claude", "codex"), seconds=45):
    """Record what the logs gained, with the limits Codex wrote there. Then ask the agents for their present limits,
    each if it is allowed, in use and due."""
    now = time.time() if now is None else now
    sources = paths.sources
    with contextlib.closing(recorder.connect(paths.database)) as connection:
        _forget_other_profiles(connection, sources)
    result = recorder.record(paths.state, sources, paths.home, now, limits.CodexWatcher(), seconds)
    agents = [s.agent for s in sources if s.agent in ask and configuration[f"{s.agent}_limits"]]
    if not agents:
        return result
    with contextlib.closing(recorder.connect(paths.database)) as connection:
        if "claude" in agents and _is_due(connection, "claude", now):
            state, readings = limits.ask_claude(paths.environment)
            limits.claude_state(connection, state)
            limits.store(connection, "claude", readings, now)
        if "codex" in agents and _is_due(connection, "codex", now):
            limits.store(connection, "codex", limits.ask_codex(paths.environment), now)
    return result


def _question(read, write, text, default, convert, expected):
    """Ask until the answer is usable; an empty one takes the default."""
    while True:
        answer = read(f"{text} [{default}]: ").strip()
        if not answer:
            return None
        value = convert(answer)
        if value is not None:
            return value
        write(f"Please enter {expected}.")


def _ask_projects(folders, chosen, read, write):
    chosen = dict(chosen)
    while folders:
        shown = shown_names(folders, chosen)
        for number, folder in enumerate(folders, 1):
            write(f"  {number}. {shown[folder]}  ({folder})")
        answer = read("Rename a project, for example 2=website. Equal names merge, 2= undoes it. Enter to finish: ")
        if not answer.strip():
            break
        number, equals, name = answer.partition("=")
        name = name.strip()
        if not equals or not number.strip().isdecimal() or not 1 <= int(number) <= len(folders) or (
                name and not _is_project_name(name)):
            write(f"Please enter a number from 1 to {len(folders)}, = and a name of at most 80 characters that does not begin with /.")
            continue
        folder = folders[int(number) - 1]
        chosen.pop(folder, None)
        if name:
            # The same name as another project means one project: both keep it, whatever is added later.
            chosen |= {other: name for other, present in shown.items() if present == name}
            chosen[folder] = name
    return chosen


def ask(paths, current, folders, read, write, accept=False):
    """The new configuration. accept: take all defaults without a question."""
    if not paths.sources:
        write("No Claude Code or Codex logs found. Looked in " + " and ".join(str(s.root) for s in paths.logs) + ".")
    else:
        write("Found: " + ", ".join(AGENTS[source.agent] for source in paths.sources))
    if current["timezone"] == "UTC" and local_timezone(paths.environment) is None:
        write("The name of this computer's time zone could not be read, so UTC is suggested.")
    if accept:
        for folder, name in shown_names(folders, current["projects"]).items():
            write(f"  {name}  ({folder})")
        return current

    def number(text):
        return int(text) if text.isdecimal() and is_port(int(text)) else None

    def one_of(check):
        return lambda text: text if check(text) else None

    def yes_or_no(field, question):
        return (field, question, "y" if current[field] else "n", {"y": True, "yes": True, "n": False, "no": False}.get, "y or n")

    new = dict(current)
    questions = [("title", "Title", current["title"], one_of(_is_name), CHECKS["title"][1]),
                 ("timezone", "Time zone", current["timezone"], one_of(is_timezone), CHECKS["timezone"][1]),
                 ("port", "Port", current["port"], number, CHECKS["port"][1]),
                 yes_or_no("claude_limits", "Let the installed claude ask Anthropic for your limits (y/n)"),
                 yes_or_no("codex_limits", "Let the installed codex ask OpenAI for your limits (y/n)")]
    for field, *question in questions:
        answer = _question(read, write, *question)
        if answer is not None:
            new[field] = answer
    if new["timezone"] != current["timezone"] and paths.config.exists():
        write("With another time zone, hours that are already recorded can move between days and months.")
    if folders:
        write("Projects:")
    new["projects"] = _ask_projects(folders, current["projects"], read, write)
    return new
