"""The staged tree as a folder of its own, where the gate and `ack` check and stamp what a commit contains."""

from __future__ import annotations

import contextlib
import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import gitx, names, stamps as st


def records(root: Path, vault_rel: str) -> list[str]:
    return ["drift.lock", st.stamps_rel(root, vault_rel)]


def add_command(repo: Path, vault_rel: str) -> str:
    """`git add` for the records. git runs hooks from the top of the repository; `:/` makes the printed
    paths work from the folder it was called in."""
    top = ":/" if os.environ.get("GIT_PREFIX") else ""
    return "git add " + " ".join(shlex.quote(top + r) for r in records(repo, vault_rel))


@contextlib.contextmanager
def tree(repo: Path):
    """A copy of the index, removed afterwards."""
    tmp = Path(tempfile.mkdtemp(prefix="asbuilt-index-"))
    try:
        subprocess.run(["git", "-C", str(repo), "checkout-index", "-a", "--prefix", str(tmp) + "/"], check=True)
        # drift roots itself at the nearest .git or existing drift.lock; a snapshot has neither, and
        # without a lock at the root drift writes one next to the note. Seed an empty lock so every
        # binding made here lands at the snapshot root, where it is copied back from.
        lock = tmp / "drift.lock"
        if not lock.exists():
            lock.write_text("version = 1\n")
        config = names.folder(repo).relative_to(repo) / "config.json"
        if not (tmp / config).exists() and (repo / config).exists():  # a clone that keeps it out of git
            (tmp / config).parent.mkdir(exist_ok=True)
            shutil.copy(repo / config, tmp / config)
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def copy_records(src: Path, dst: Path, vault_rel: str) -> None:
    for rel in records(src, vault_rel):
        if (src / rel).exists():
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(src / rel, dst / rel)


def stage_records(repo: Path, vault_rel: str) -> None:
    for rel in records(repo, vault_rel):
        if (repo / rel).exists():
            gitx.run(repo, "add", "--", rel)
