"""drift (v0.10.x) as a program, and drift.lock as a file: read here, and written here where drift has no command for it.

Several of these take `git_repo`: the repository, when `repo` is a copy of its files. `git config asbuilt.drift` can say
where drift is, and a copy has no git settings.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import tomllib
from collections.abc import Iterator
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from . import gitx, writer

TIMEOUT = 20
CHECK_TIMEOUT = 180  # a whole vault: 2,300 bindings cost 31 s of CPU, which a two-core CI machine feels
_SIG = re.compile(r"sig:([0-9a-f]+)")


class DriftError(RuntimeError):
    pass


class DriftMissing(DriftError):
    """drift is not installed (or not findable): nothing can be bound or checked. Never a per-binding failure."""


class DriftStopped(DriftError):
    """drift took too long, was killed or did not start. That says nothing about what it was asked: next time it may answer."""


_DIRS = ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin")  # drift's installer, Homebrew


def binary(repo: str | Path | None = None) -> str:
    """The drift executable: $ASBUILT_DRIFT, PATH, `git config asbuilt.drift` in this repository (written by
    init; without `repo`, in the one we are in), then the usual install directories. GUI apps (the Obsidian Git
    plugin) run hooks with PATH=/usr/bin:/bin, where a Homebrew drift is invisible."""
    for c in _candidates(repo):
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return os.path.abspath(c)
    raise DriftMissing("drift not found (PATH, ASBUILT_DRIFT, git config asbuilt.drift, ~/.local/bin, "
                       "/opt/homebrew/bin, /usr/local/bin); install it: brew install fiberplane/tap/drift")


def _candidates(repo: str | Path | None) -> Iterator[str | None]:
    yield os.environ.get("ASBUILT_DRIFT")
    yield shutil.which("drift")
    yield _git_setting(os.path.realpath(repo or os.getcwd()))
    yield from (str(Path(d).expanduser() / "drift") for d in _DIRS)


@functools.lru_cache(maxsize=32)
def _git_setting(repo: str) -> str:
    """Asked once for each repository: it takes a process, and drift runs for every binding."""
    try:
        return subprocess.run(["git", "-C", repo, "config", "--get", "asbuilt.drift"], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


_until: ContextVar[float | None] = ContextVar("until", default=None)


@contextlib.contextmanager
def until(when: float | None) -> Iterator[None]:
    """No drift runs past `when` (by `time.monotonic`), if there is such a time, whatever it is asked. For this thread only."""
    before = _until.set(when)
    try:
        yield
    finally:
        _until.reset(before)


def expired() -> bool:
    """Whether the time that `until` gives this thread is over, so that no drift answers any more."""
    return (when := _until.get()) is not None and time.monotonic() >= when


def _run(repo: str | Path, *args: str, git_repo: str | Path | None, timeout: float = TIMEOUT) -> subprocess.CompletedProcess[str]:
    exe = binary(git_repo or repo)
    if (when := _until.get()) is not None:
        timeout = min(timeout, when - time.monotonic())
        if timeout <= 0:
            raise DriftStopped(f"no time left for drift {args[0]}")
    try:
        p = subprocess.run([exe, *args], cwd=str(repo), capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    except FileNotFoundError as e:
        raise DriftMissing("drift binary not found") from e
    except subprocess.TimeoutExpired as e:
        raise DriftStopped(f"drift {args[0]} timed out") from e
    except OSError as e:
        raise DriftStopped(f"drift {args[0]} did not start: {e}") from e
    if p.returncode < 0:
        raise DriftStopped(f"drift {args[0]} was killed (signal {-p.returncode})")
    return p


_UNREADABLE = re.compile(r"[\x00-\x07\x0b\x0e-\x1f\x7f]")


def _recordable(*paths: str) -> None:
    """Refuse a name that drift can't write to drift.lock, or can't read back."""
    for path in paths:
        try:
            path.encode("utf-8")
        except UnicodeEncodeError:
            raise DriftError(f"drift.lock can't hold the name {ascii(path)}, which is not UTF-8") from None
        if _UNREADABLE.search(path):
            raise DriftError(f"drift.lock can't hold the name {ascii(path)}, because of the control character in it")


@contextlib.contextmanager
def or_as_it_was(repo: str | Path) -> Iterator[None]:
    """drift writes drift.lock over the old one. When it fails halfway or is killed, what it had written by then is all there
    is: a name that it couldn't write left none of a vault's bindings. So the old file is put back. Also for several commands that
    belong together. Whoever uses it has the lock."""
    p = Path(repo) / "drift.lock"
    was = p.read_bytes() if p.is_file() else None
    try:
        yield
    except BaseException:
        if was is None:
            p.unlink(missing_ok=True)
        elif not p.is_file() or p.read_bytes() != was:
            writer.replace_file(p, was)
        raise


def link(repo: str | Path, doc: str, target: str, *, git_repo: str | Path | None = None) -> str:
    """Bind doc → target and return the sig. Always vouches, so re-links aren't refused;
    the note hash in our stamp carries the real "author verified this" semantics."""
    _recordable(doc, target)
    with or_as_it_was(repo):
        p = _run(repo, "link", doc, target, "--doc-is-still-accurate", git_repo=git_repo)
        out = (p.stdout + p.stderr).strip()
        said = _SIG.findall(out)  # it comes last, and a name can have such a text in it too
        # Match drift's own prefixes, not substrings: a symbol may be called _explain_provision_error.
        bad = any(l.startswith(("error:", "refused")) for l in out.splitlines())
        if p.returncode != 0 or bad or not said:
            raise DriftError(out or f"drift link {target} failed")
    return str(said[-1])


_NONE_THERE = ("cannot compute fingerprint", "target not found")  # what drift says of a target that has none
_FINGERPRINTS: dict[tuple[str, str, str], str | None] = {}  # (drift, target, hash of the content) → fingerprint, oldest first
_MOST = 4096
_fingerprinting = threading.Lock()


def fingerprint(target: str, content: bytes, repo: str | Path | None = None) -> str | None:
    """drift's fingerprint of `target` in a file with this content, None if it has none. It depends on
    nothing else (checked on 1,250 bindings of five projects), so it says whether a text is the one a stamp
    was made from, which a commit found in the history only suggests. Also None when drift gave no answer, but
    that isn't remembered: the next call asks again. `repo`: as in `binary`."""
    if expired():
        return None
    key = binary(repo), target, hashlib.sha256(content).hexdigest()
    with _fingerprinting:
        if key in _FINGERPRINTS:
            return _FINGERPRINTS[key]
    path = target.split("#", 1)[0]
    with tempfile.TemporaryDirectory(prefix="asbuilt-fingerprint-") as d:
        root = Path(d)
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(content)
        (root / "drift.lock").write_text("version = 1\n")  # drift roots itself here
        (root / "fingerprint.md").write_text("x\n")
        found: str | None = None
        try:
            found = link(root, "fingerprint.md", target, git_repo=repo or os.getcwd())
        except DriftMissing:
            raise
        except DriftError as e:
            if isinstance(e, DriftStopped) or not any(x in str(e) for x in _NONE_THERE):
                return None
    with _fingerprinting:
        while len(_FINGERPRINTS) >= _MOST:
            del _FINGERPRINTS[next(iter(_FINGERPRINTS))]
        _FINGERPRINTS[key] = found
    return found


def unlink(repo: str | Path, doc: str, target: str, *, git_repo: str | Path | None = None) -> None:
    with or_as_it_was(repo):
        p = _run(repo, "unlink", doc, target, git_repo=git_repo)
        if p.returncode != 0:
            raise DriftError((p.stdout + p.stderr).strip())


def check_json(repo: str | Path, *, git_repo: str | Path | None = None) -> dict[str, Any]:
    p = _run(repo, "check", "--format", "json", timeout=CHECK_TIMEOUT, git_repo=git_repo)
    try:
        out: dict[str, Any] = json.loads(p.stdout)
    except json.JSONDecodeError as e:
        raise DriftError(f"drift check: bad JSON ({(p.stderr or p.stdout)[:200]})") from e
    return out


def anchors_for(check: dict[str, Any], doc: str) -> list[dict[str, Any]] | None:
    """Anchor entries for one doc from check_json output, or None if drift didn't list it."""
    for d in check.get("docs", ()):
        if d.get("path") == doc:
            return list(d.get("anchors", ()))
    return None


BROKEN_CODES = frozenset({"symbol_not_found", "file_not_found"})


def parse_lock(text: str) -> dict[tuple[str, str], str]:
    try:
        lock = {(b["doc"], b["target"]): b["sig"] for b in tomllib.loads(text).get("bindings", ())}
        if not all(isinstance(x, str) for (doc, target), sig in lock.items() for x in (doc, target, sig)):
            raise TypeError("a binding holds something else than text")
        return lock
    except (tomllib.TOMLDecodeError, KeyError, TypeError) as e:
        raise DriftError(f"drift.lock can't be read ({e}). If that is from a merge conflict, `asbuilt ack` keeps the bindings of both "
                         "sides") from None


def lock(repo: str | Path) -> dict[tuple[str, str], str]:
    """drift.lock as {(doc, target): sig}, read anew each time. ~1,500 bindings take ~30 ms to parse, so whoever needs
    it for every note asks a `workspace.RecordStore`, which knows when the file was written."""
    try:
        text = (Path(repo) / "drift.lock").read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except UnicodeDecodeError as e:
        raise DriftError(f"drift.lock can't be read ({e})") from None
    return parse_lock(text)


def rename(repo: str | Path, old: str, new: str) -> None:
    """Put a note's bindings under its new name. drift has no command for that, and binding the note anew would vouch for the
    code as it is now. The rest of the file stays as it is, to the byte."""
    p = Path(repo) / "drift.lock"
    if not p.is_file():
        return
    was, now = (f"doc = {gitx.toml(doc)}".encode("utf-8", "surrogateescape") for doc in (old, new))
    lines = p.read_bytes().split(b"\n")
    out = [now + l[len(was):] if l.rstrip(b"\r") == was else l for l in lines]
    if out != lines:
        _recordable(new)
        writer.replace_file(p, b"\n".join(out))


_KEY = re.compile(r'^(doc|target|sig) = ".*"$')
_MARKER = re.compile(r"(<{7,}|\|{7,}|={7,}|>{7,})(?: |$)")
_FOLLOWS = {"<": (0,), "|": (), "=": (1,), ">": (0, 1)}  # whose lines come after a marker; `|`: what both started from (diff3)


def joined(repo: Path, text: str) -> str | None:
    """A drift.lock that can't be read after a merge, with the bindings of both sides; None if it can be read, or
    isn't that. git puts only the lines that differ between its markers, and any line of a binding may be one that both sides have:
    two bindings of one note share their `doc`, two notes bound to the same code share `target` and `sig`. So the file is read
    once as each side has it. Where both have the same binding, the one the code fits stays."""
    try:
        tomllib.loads(text)
        return None
    except tomllib.TOMLDecodeError:
        pass
    sides: tuple[list[str], list[str]] = [], []
    of, size = _FOLLOWS[">"], 0
    for line in text.split("\n"):  # not splitlines(): that also splits at U+2028, which a name can have
        line = line.rstrip("\r")
        if (m := _MARKER.match(line)) and size in (0, len(m[1])):  # longer ones are in what both started from, if that had a conflict
            of, size = _FOLLOWS[line[0]], 0 if line[0] == ">" else len(m[1])
        else:
            for i in of:
                sides[i].append(line)
    found: dict[tuple[str, str], list[str]] = {}
    for lines in sides:
        bindings = _bindings(lines)
        if bindings is None:
            return None
        for doc, target, sig in bindings:
            found.setdefault((doc, target), []).append(sig)
    out = "version = 1\n"
    for (doc, target), sigs in sorted(found.items()):  # as drift sorts them
        p = repo / target.split("#", 1)[0]
        fits = [s for s in sigs if len(set(sigs)) > 1 and p.is_file() and fingerprint(target, p.read_bytes(), repo) == s]
        out += f"\n[[bindings]]\n{gitx.lock_block(doc, target, (fits or sigs)[0])}\n"
    return out


def _bindings(lines: list[str]) -> list[tuple[str, str, str]] | None:
    """The bindings in these lines of a drift.lock, or None if they are of something else. A binding may have two `sig` lines:
    somebody took out git's markers and no more."""
    out: list[tuple[str, str, str]] = []
    now: dict[str, str] = {}
    for line in lines:
        if line.strip() == "[[bindings]]":
            now = {}
        elif m := _KEY.match(line):
            try:
                now[m[1]] = tomllib.loads(line)[m[1]]  # the name itself, without TOML's `\"` and `\\`
            except tomllib.TOMLDecodeError:
                return None
            if m[1] == "sig" and len(now) == 3:
                out.append((now["doc"], now["target"], now["sig"]))
        elif line.strip() and not line.startswith(("version", "#")):
            return None
    return out
