"""The staged tree as a folder of its own, where the gate and `ack` check and stamp what a commit contains."""

from __future__ import annotations

import contextlib
import os
import shlex
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

from . import config, drift_io, gitx, stamps as st, writer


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


@contextlib.contextmanager
def tree(repo: Path, vault_rel: str, timeout: float | None = None) -> Iterator[Path]:
    """A copy of the index, removed afterwards. If git takes longer than `timeout` seconds to make it: `subprocess.TimeoutExpired`."""
    tmp = Path(tempfile.mkdtemp(prefix=config.COPY))
    try:
        # A sparse checkout leaves files out here, not in the commit.
        whole = ["--ignore-skip-worktree-bits"] if gitx.sparse(repo) else []
        subprocess.run(["git", "-C", str(repo), "checkout-index", "-a", *whole, "--prefix", str(tmp) + "/"], check=True, timeout=timeout)
        # drift roots itself at the nearest .git or existing drift.lock; a snapshot has neither, and
        # without a lock at the root drift writes one next to the note. Seed an empty lock so every
        # binding made here lands at the snapshot root, where it is copied back from.
        lock = tmp / "drift.lock"
        if not lock.exists():
            lock.write_text("version = 1\n")
        # Old settings that only git has are refused as that. Found in the copy, they would sound as if they were here, for 0.5.1 to move.
        here = config.file(repo, staged=(tmp / config.OLD_FOLDER / "config.json").exists())
        there = config.file(tmp)
        if not there.exists() and here.exists():  # a clone that keeps it out of git
            there.parent.mkdir(exist_ok=True)
            shutil.copy(here, there)
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@contextlib.contextmanager
def complete(repo: Path, vault_rel: str, timeout: float | None = None) -> Iterator[Path]:
    """The files as they are here, with the ones that a sparse checkout leaves out: that code isn't gone. `timeout`: as in `tree`,
    for all of it."""
    if not gitx.sparse(repo):
        yield repo
        return
    start = time.monotonic()

    def in_time() -> float:
        """The seconds that are left, or what git usually has where there is no limit."""
        if timeout is None:
            return 60
        if (left := timeout - (time.monotonic() - start)) <= 0:
            raise subprocess.TimeoutExpired("copy", timeout)
        return left

    with tree(repo, vault_rel, timeout) as root:
        changed = gitx.unstaged_files(repo, timeout=in_time())
        for p in {*changed, *gitx.paths(repo, "ls-files", "--others", "--exclude-standard", timeout=in_time())}:
            in_time()  # untracked data can be more files than git has
            if (repo / p).is_file():
                (root / p).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(repo / p, root / p)
            else:
                (root / p).unlink(missing_ok=True)
        yield root


def join(repo: Path, vault_rel: str) -> list[str]:
    """Settle a merge conflict in the records by keeping what both sides have. By hand that is easy to get wrong:
    git's conflict covers only the lines that differ, so in drift.lock both sides together often aren't a
    table any more. Returns the files that had one. A byte that isn't UTF-8 stays as it is: whoever reads the records next says where it is."""
    done = []
    for rel in records(repo, vault_rel):
        p = repo / rel
        text = p.read_text(encoding="utf-8", errors="surrogateescape") if p.is_file() else ""
        new = drift_io.joined(repo, text) if rel == "drift.lock" else st.joined(text)
        if new is not None:
            writer.replace_file(p, new.encode("utf-8", "surrogateescape"))
            gitx.run(repo, "add", "--", rel)
            done.append(rel)
    return done


def copy_records(src: Path, dst: Path, vault_rel: str) -> None:
    for rel in records(src, vault_rel):
        if (src / rel).exists():
            writer.replace_file(dst / rel, (src / rel).read_bytes())


def stage_records(repo: Path, vault_rel: str) -> None:
    """Both or neither. When git ignores one of the paths it is given, `git add` fails, but it has staged the others; a dry run
    fails for the same reasons and stages nothing."""
    if there := [rel for rel in records(repo, vault_rel) if (repo / rel).exists()]:
        gitx.run(repo, "add", "--dry-run", "--", *there)
        gitx.run(repo, "add", "--", *there)
