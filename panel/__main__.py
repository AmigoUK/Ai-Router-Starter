"""python3 -m panel: hours per project and the limits of Claude Code and Codex, on this computer only."""

import sys

if sys.version_info < (3, 10) or sys.platform == "win32":
    sys.exit("The panel needs Python 3.10 or later on Linux or macOS.")

import argparse
import contextlib
import errno
import os
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

from panel import budgets, config, demo, recorder, server


def parser():
    result = argparse.ArgumentParser(prog="python3 -m panel", description=__doc__)
    result.add_argument("--demo", action="store_true", help="look around with invented data")
    commands = result.add_subparsers(dest="command", metavar="command")
    setup = commands.add_parser("setup", help="answer a few questions, or change earlier answers")
    setup.add_argument("--yes", action="store_true", help="accept all defaults")
    commands.add_parser("record", help="record once and end, for cron or launchd")
    real = commands.add_parser("budgets", help="write a scenario for routing.py with your real limits")
    real.add_argument("--config", required=True, help="the scenario to start from, such as example.json")
    real.add_argument("--out", required=True, help="the file to write")
    return result


def set_up(paths, accept, read, write):
    exists = paths.config.exists()
    current = config.load(paths.config) if exists else config.defaults(paths)
    if paths.sources:
        write("Reading the logs. The first time can take a few minutes.")
    while True:
        result = config.refresh(paths, current, claude=False)
        if result is None or result["complete"]:
            break
    with contextlib.closing(recorder.connect(paths.database)) as connection:
        folders = [folder for folder, in connection.execute(
            "SELECT DISTINCT project FROM logs WHERE project <> '' ORDER BY project")]
    config.save(paths.config, config.ask(paths, current, folders, read, write, accept))
    write(f"Saved in {paths.config}")
    write("Start the panel with: python3 -m panel")
    return 0


def configuration_or_defaults(paths):
    return config.load(paths.config) if paths.config.exists() else config.defaults(paths)


def record(paths, write):
    configuration = configuration_or_defaults(paths)
    result = config.refresh(paths, configuration)
    if result is None:
        write("Another recording is running")
        return 0
    write(f"{result['events']} events recorded"
          + ("" if result["complete"] else ", more to read")
          + (f", {result['failed']} logs could not be read" if result["failed"] else ""))
    return 0


def run(panel, port, write, record=True):
    """Serve the panel until Ctrl+C."""
    try:
        running = server.serve(panel, port)
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        write(f"Port {port} is in use. Is the panel running already? Otherwise change port in {panel.paths.config}")
        return 1
    stop = threading.Event()
    with contextlib.closing(running.socket):
        write(f"Open http://127.0.0.1:{running.server_address[1]}/{panel.key}")
        write("Ctrl+C ends it.")
        if record:
            threading.Thread(target=panel.keep_recording, args=(stop,), daemon=True).start()
        with contextlib.suppress(KeyboardInterrupt):
            running.serve_forever()
        stop.set()
    return 0


def run_demo(write):
    """The panel with invented data in a folder that is deleted at the end. Its clock stands still."""
    now = time.time()
    with tempfile.TemporaryDirectory(prefix="ai-router-panel-") as folder:
        paths, configuration = demo.demo(Path(folder), now)
        write("All figures are invented. Your logs are not read.")
        return run(server.Panel(paths, configuration, demo=True, clock=lambda: now), 0, write, record=False)


def main(arguments=None, paths=None, read=input, write=print):
    options = parser().parse_args(arguments)
    if options.demo:
        if options.command:
            parser().error("--demo goes without a command")
        return run_demo(write)
    paths = paths or config.Paths(Path.home(), os.environ)
    try:
        if options.command == "setup":
            return set_up(paths, options.yes, read, write)
        if options.command == "record":
            return record(paths, write)
        if options.command == "budgets":
            for note in budgets.write_budgets(paths, configuration_or_defaults(paths), options.config, options.out):
                print(note, file=sys.stderr)
            write(f"Written to {options.out}")
            return 0
        if not paths.config.exists():
            write("Run python3 -m panel setup first, or python3 -m panel --demo to look around.")
            return 2
        configuration = config.load(paths.config)
        recorder.connect(paths.database).close()
        return run(server.Panel(paths, configuration), configuration["port"], write)
    except config.ConfigError as error:
        write(str(error))
        return 2
    except budgets.BudgetError as error:
        write(str(error))
        return 1
    except (KeyboardInterrupt, EOFError):
        write("\nStopped. The configuration was not changed.")
        return 1
    except sqlite3.Error as error:
        write(f"{paths.database} could not be used: {error}. Copies are in {paths.state / 'copies'}.")
        return 1
    except OSError as error:
        write(f"{error.filename or paths.state}: {error.strerror}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
