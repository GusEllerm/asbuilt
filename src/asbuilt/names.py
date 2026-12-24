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
COPY = "asbuilt-index-"  # how the name of a folder with a copy of the staged tree begins (`staged.tree`)
HIDDEN = (FOLDER, OLD_FOLDER, ".obsidian", ".trash")  # folders in a vault that hold no notes (Obsidian moves deleted ones to .trash)

# Git tracks these, so they say which folder a checkout uses. A folder alone doesn't: the untracked cache
# stays behind when its folder is moved, or when an older branch is checked out.
TRACKED = ("config.json", "stamps.jsonl", ".gitignore", ".gitattributes")


def folder(root: str | Path) -> Path:
    """`root`'s own folder: `.asbuilt/`, or `.livedocs/` in a project that hasn't been moved yet. `root` is
    a repository (its settings) or a vault (its stamps)."""
    new, old = Path(root) / FOLDER, Path(root) / OLD_FOLDER
    for d in (new, old):
        if any((d / f).exists() for f in TRACKED):
            return d
    return old if old.is_dir() and not new.is_dir() else new


def leftover(root: str | Path) -> Path | None:
    """The old folder's stamps file, when the new folder has one too: a branch from before the move was
    merged after it, and half of the vault's stamps are where nothing reads them."""
    old, new = (Path(root) / d / "stamps.jsonl" for d in (OLD_FOLDER, FOLDER))
    return old if old.exists() and new.exists() else None


def cache(root: str | Path) -> Path:
    """A vault's cache folder, for this machine only. It held the lock until 0.6; now it does so only in a copy of a checkout, which
    has no git folder for it. It ignores itself, because the rule in `.asbuilt/.gitignore` isn't there on a branch from before the
    folder had this name."""
    d = folder(root) / "cache"
    d.mkdir(parents=True, exist_ok=True)
    if not (d / ".gitignore").exists():
        (d / ".gitignore").write_text("*\n")
    return d


def take_cache(root: str | Path) -> None:
    """Bring over the untracked cache when a pull or a merge moved the folder: git moves only what it tracks, and the
    `.gitignore` that covered the rest went with it, so `git add -A` would commit what is in it (before 0.6, the gate's
    log). Not while the old folder is in use: that is a checkout from before the move."""
    old, new = Path(root) / OLD_FOLDER, Path(root) / FOLDER
    if not (old / "cache").is_dir() or not any((new / f).exists() for f in TRACKED) or any((old / f).exists() for f in TRACKED):
        return
    try:
        for f in sorted(p for p in (old / "cache").rglob("*") if p.is_file()):
            to = new / f.relative_to(old)
            if to.exists() and f.suffix != ".jsonl":  # a lock, or the ignore rule
                f.unlink()
                continue
            n = 0
            while to.exists():  # a log goes beside the one in use: another process may be writing to that
                n += 1
                to = (new / f.relative_to(old)).with_suffix(f".before-{n}.jsonl")
            cache(root)
            to.parent.mkdir(parents=True, exist_ok=True)
            f.rename(to)
        for d in sorted((p for p in old.rglob("*") if p.is_dir()), reverse=True):
            d.rmdir()
        old.rmdir()
    except OSError:  # another process is doing it, or something else is in there: it stays
        pass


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
