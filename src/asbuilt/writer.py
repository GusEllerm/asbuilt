"""The one place `init` and `new-vault` change a repository, so `--dry-run` lists what a real run writes."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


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
        # bytes, not read_text(): that hides CRLF line endings, and the next write would change them all
        return path.read_bytes().decode("utf-8") if path.exists() else None

    def rel(self, path: Path) -> str:
        p = Path(os.path.realpath(path.parent)) / path.name
        return p.relative_to(self.repo).as_posix() if p.is_relative_to(self.repo) else str(p)

    def write(self, path: Path, text: str, *, executable: bool = False) -> bool:
        """Write the file if its text (or its executable bit) would change. Returns whether it did."""
        old = self.read(path)
        if old == text:
            if executable and path.exists() and not os.access(path, os.X_OK):  # git skips such a hook
                self.log.append(f"make {self.rel(path)} executable")
                if not self.dry:
                    path.chmod(path.stat().st_mode | 0o111)
                return True
            return False
        rel = self.rel(path)
        if rel not in self._files:
            self._files[rel] = "create" if old is None else "update"
            self.log.append(f"{self._files[rel]} {rel}")
        if self.dry:
            self._pending[path] = text
            return True
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        if executable:
            path.chmod(path.stat().st_mode | 0o111)
        return True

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
                self._pending[to] = f.read_text(encoding="utf-8", errors="replace")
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
        self.log.append(f"set git config {key} = {value}")
        if not self.dry:
            subprocess.run(["git", "-C", str(self.repo), "config", key, value], check=True)

    def say(self, line: str) -> None:
        """Something the reader has to know that isn't a write: what was left alone, and why."""
        self.log.append(line)
