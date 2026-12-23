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


def heal(repo: Path, vault_rel: str, staged: list[str]) -> list[str]:
    """`git commit <path>` runs the gate on an index of its own: the records it stages there reach the
    commit, but the real index keeps the old ones, and the next commit would put those back, dropping the
    stamps just made. Records staged differently from both HEAD and the files here are such leftovers when
    the files here are what HEAD has. Returns what is staged without them."""
    if not gitx.has_head(repo):
        return staged
    stale = [r for r in records(repo, vault_rel)
             if r in staged and (repo / r).exists() and not gitx.paths(repo, "diff", "--name-only", "HEAD", "--", r)]
    for r in stale:
        gitx.run(repo, "add", "--", r)
    return [p for p in staged if p not in stale]


def left_out(repo: Path, vault_rel: str) -> list[str]:
    """Records whose text here is not what is staged."""
    rs = records(repo, vault_rel)
    return sorted(set(rs) & {*gitx.unstaged_files(repo), *gitx.paths(repo, "ls-files", "--others", "--exclude-standard", "--", *rs)})


def half_moved(repo: Path, vault_rel: str) -> bool:
    """Whether the stamps file moved to the vault's other folder here but not in what is staged."""
    vault = repo / vault_rel
    other = names.OLD_FOLDER if names.folder(vault).name == names.FOLDER else names.FOLDER
    return not (vault / other / "stamps.jsonl").exists() and bool(gitx.paths(repo, "ls-files", "--", f"{vault_rel}/{other}/stamps.jsonl"))


@contextlib.contextmanager
def tree(repo: Path, vault_rel: str):
    """A copy of the index, removed afterwards."""
    tmp = Path(tempfile.mkdtemp(prefix="asbuilt-index-"))
    try:
        # A sparse checkout leaves files out here, not in the commit.
        whole = ["--ignore-skip-worktree-bits"] if gitx.sparse(repo) else []
        subprocess.run(["git", "-C", str(repo), "checkout-index", "-a", *whole, "--prefix", str(tmp) + "/"], check=True)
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
        if (tmp / vault_rel).is_dir():  # its stamps go in the folder this checkout uses, tracked yet or not
            (tmp / vault_rel / names.folder(repo / vault_rel).name).mkdir(exist_ok=True)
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
