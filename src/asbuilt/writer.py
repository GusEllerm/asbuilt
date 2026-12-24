"""The one place `init` and `new-vault` change a repository, so `--dry-run` lists what a real run writes. And how the records
(drift.lock and the stamps) are written: `replace_file`."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path


class SetupError(RuntimeError):
    """Why a setup can't be done, or where it stopped and what it had done by then."""


def replace_file(path: Path, data: bytes) -> None:
    """Write a file whole or not at all. Whoever reads it meanwhile gets the old text or the new one, and an interrupted write
    leaves the old one. The file keeps its mode, and a link stays a link to it."""
    p = Path(os.path.realpath(path))
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{p.name}.", dir=p.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, p.stat().st_mode & 0o777 if p.exists() else 0o644)  # mkstemp makes it private
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def carry_out(repo: Path, steps: Callable[[Writer], object], dry: bool = False) -> list[str]:
    """Do the steps of a setup, and return what they did. They go through once on paper first, so that
    whatever would stop them halfway stops them while nothing has changed. A dry run is that and no more."""
    git = subprocess.run(["git", "-C", str(repo), "rev-parse", "--git-dir"], capture_output=True, text=True)
    if git.returncode != 0:
        raise SetupError(f"{repo} has to be a git repository (`git init` makes one). Git says: {git.stderr.strip()}")
    w = Writer(repo, dry=True)
    try:
        steps(w)
        if not dry:
            w = Writer(repo)
            steps(w)
    except (OSError, subprocess.CalledProcessError) as e:
        done = "\nDone before that:\n" + "\n".join(f"  {l}" for l in w.log) if not w.dry and w.log else " Nothing was changed."
        raise SetupError(f"{e}.{done}") from e
    return w.log


class Writer:
    """Writes files and git settings and keeps a log of them. A write that would change nothing isn't logged."""

    def __init__(self, repo: Path, dry: bool = False):
        self.repo, self.dry = Path(repo).resolve(), dry
        self.log: list[str] = []
        self._files: dict[str, str] = {}  # path → "create" or "update", so a file is listed once
        self._pending: dict[Path, str] = {}  # what a dry run "wrote", so its later steps can read it

    def read(self, path: Path) -> str | None:
        """The file's text, or None if there is no such file."""
        if path in self._pending:
            return self._pending[path]
        # bytes, not read_text(): that hides CRLF line endings, and the next write would change them all.
        # A byte that isn't UTF-8 comes through as itself: nothing here is about to change it.
        return path.read_bytes().decode("utf-8", "surrogateescape") if path.exists() else None

    def rel(self, path: Path) -> str:
        p = Path(os.path.realpath(path.parent)) / path.name
        return p.relative_to(self.repo).as_posix() if p.is_relative_to(self.repo) else str(p)

    def write(self, path: Path, text: str, *, executable: bool = False, record: bool = False) -> bool:
        """Write the file if its text (or its executable bit) would change. Returns whether it did. `record`: other commands may be
        reading it (`replace_file`)."""
        old = self.read(path)
        if old == text:
            if executable and path.exists() and not os.access(path, os.X_OK):  # git skips such a hook
                if not self.dry:
                    path.chmod(path.stat().st_mode | 0o111)
                self.log.append(f"make {self.rel(path)} executable")
                return True
            return False
        if self.dry:
            self._check(path)
            self._pending[path] = text
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = text.encode("utf-8", "surrogateescape")
            if record:
                replace_file(path, data)
            else:
                path.write_bytes(data)
            if executable:
                path.chmod(path.stat().st_mode | 0o111)
        rel = self.rel(path)
        if rel not in self._files:
            self._files[rel] = "create" if old is None else "update"
            self.log.append(f"{self._files[rel]} {rel}")
        return True

    def _check(self, path: Path) -> None:
        """What would stop a real run from writing this file."""
        at = next(p for p in (path, *path.parents) if p.exists())
        if not os.access(at, os.W_OK) or at != path and not at.is_dir():
            raise OSError(f"can't write {self.rel(path)}: " + ("it is read-only" if at == path else
                                                               f"{self.rel(at)} is not a folder that can be written to"))

    def remove(self, path: Path) -> None:
        """Delete a file, in git's index too where git tracks it."""
        self.log.append(f"remove {self.rel(path)}")
        if self.dry:
            return
        gone = subprocess.run(["git", "-C", str(self.repo), "rm", "-qf", "--", str(path)], capture_output=True)
        if gone.returncode != 0:  # not tracked
            path.unlink()
        if path.parent.is_dir() and not any(path.parent.iterdir()):
            path.parent.rmdir()

    def move(self, src: Path, dst: Path) -> None:
        """Move a folder's files, in git's index too where git tracks them. A file already at the
        destination stays, and so does the source's copy of it."""
        self.log.append(f"move {self.rel(src)}/ to {self.rel(dst)}/")
        for f in sorted(p for p in src.rglob("*") if p.is_file()):
            to = dst / f.relative_to(src)
            if to.exists():
                continue
            if self.dry:
                self._pending[to] = self.read(f) or ""
                continue
            to.parent.mkdir(parents=True, exist_ok=True)
            moved = subprocess.run(["git", "-C", str(self.repo), "mv", str(f), str(to)], capture_output=True)
            if moved.returncode != 0:  # not tracked
                f.rename(to)
        if not self.dry:
            for d in sorted((p for p in src.rglob("*") if p.is_dir()), reverse=True):
                if not any(d.iterdir()):
                    d.rmdir()
            if src.is_dir() and not any(src.iterdir()):
                src.rmdir()

    def git_config(self, key: str, value: str) -> None:
        if not self.dry:
            subprocess.run(["git", "-C", str(self.repo), "config", key, value], check=True)
        self.log.append(f"set git config {key} = {value}")

    def say(self, line: str) -> None:
        """Something the reader has to know that isn't a write: what was left alone, and why."""
        self.log.append(line)
