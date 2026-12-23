"""What this tool is called on disk, and what it was called as livedocs (until 0.3).

A project that hasn't moved yet keeps working as it is: its `.livedocs/` folders, its `livedocs: snapshot`
notes, its git settings, its environment variables and its hooks that run `livedocs`. `asbuilt init` moves
the folders and the hooks; nobody has to edit notes, because both frontmatter keys are read for good.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

TOOL, OLD_TOOL = "asbuilt", "livedocs"
FOLDER, OLD_FOLDER = ".asbuilt", ".livedocs"
HIDDEN = (FOLDER, OLD_FOLDER, ".obsidian")  # folders in a vault that hold no notes

# Git tracks these, so they say which folder a checkout uses. A folder alone doesn't: the untracked cache
# stays behind when its folder is moved, or when an older branch is checked out.
_TRACKED = ("config.json", "stamps.jsonl", ".gitignore", ".gitattributes")


def folder(root: str | Path) -> Path:
    """`root`'s own folder: `.asbuilt/`, or `.livedocs/` in a project that hasn't been moved yet. `root` is
    a repository (its settings) or a vault (its stamps)."""
    new, old = Path(root) / FOLDER, Path(root) / OLD_FOLDER
    for d in (new, old):
        if any((d / f).exists() for f in _TRACKED):
            return d
    return new


def in_hidden(path: str | Path) -> bool:
    """Whether a path inside a vault lies in a folder that holds no notes."""
    return any(p in HIDDEN for p in Path(path).parts)


def env(name: str) -> str | None:
    """`ASBUILT_<name>` from the environment, or `LIVEDOCS_<name>`."""
    return os.environ.get(f"ASBUILT_{name}") or os.environ.get(f"LIVEDOCS_{name}")


def git_setting(name: str, repo: str | Path | None = None) -> str:
    """`git config asbuilt.<name>`, or `livedocs.<name>`; empty if neither is set."""
    where = ["-C", str(repo)] if repo else []
    for tool in (TOOL, OLD_TOOL):
        try:
            out = subprocess.run(["git", *where, "config", "--get", f"{tool}.{name}"], capture_output=True,
                                 text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            return ""
        if out:
            return out
    return ""
