"""Which project a folder belongs to, and the name it is shown under."""

import os
from collections import Counter
from pathlib import Path

MARKER = 10_000  # bytes; a .git file holds one line with a path


def _repository(holder):
    """The project of a folder that holds .git: a worktree counts as its main repository."""
    marker = holder / ".git"
    if not marker.is_file():
        return holder
    try:
        with open(marker, "rb") as file:
            text = file.read(MARKER + 1)
        text = text.decode().strip() if len(text) <= MARKER else ""
    except (OSError, ValueError):
        return holder
    if not text.startswith("gitdir:"):
        return holder
    git = Path(os.path.normpath(holder / text[len("gitdir:"):].strip()))
    if git.parent.name != "worktrees":  # a submodule is a project of its own
        return holder
    main = git.parent.parent
    return main.parent if main.name == ".git" else main


def project_folder(folder, home, known=()):
    """The project's folder, or '' for none. `known` helps only with folders that no longer exist."""
    if not isinstance(folder, str) or not folder.startswith("/") or "\0" in folder:
        return ""
    path, home = Path(os.path.normpath(folder)), Path(home)
    nowhere = {home, Path(path.anchor), Path("/")}
    if path in nowhere:
        return ""
    for holder in (path, *path.parents):
        if holder in nowhere:  # a home folder kept in git is not one big project
            break
        try:
            found = (holder / ".git").exists()
        except OSError:
            continue
        if found:
            main = _repository(holder)
            return str(holder if main in nowhere else main)
    if not os.path.isdir(path):
        above = [p for p in known if p and Path(p) not in nowhere and path.is_relative_to(p)]
        if above:
            return max(above, key=len)
    return str(path)


def _tail(folder, parts):
    """The last parts of a path; the whole path when it has no more."""
    names = Path(folder).parts
    return "/".join(names[-parts:]).removesuffix(".git") if parts < len(names) else folder


def shown_names(folders, chosen):
    """{folder: name}. Names chosen by the user may be equal, which merges projects. Others never are."""
    folders = set(folders)
    names = {folder: chosen[folder] for folder in folders if folder in chosen}
    taken = set(names.values())
    parts = {folder: 1 for folder in folders - names.keys()}
    while True:
        default = {folder: _tail(folder, n) for folder, n in parts.items()}
        count = Counter(default.values())
        longer = [folder for folder, name in default.items()
                  if (count[name] > 1 or name in taken) and parts[folder] < len(Path(folder).parts)]
        if not longer:
            return names | default
        for folder in longer:
            parts[folder] += 1
