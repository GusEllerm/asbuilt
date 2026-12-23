"""Subprocess wrapper for drift (v0.10.x) and a drift.lock reader."""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

from . import names

TIMEOUT = 20
CHECK_TIMEOUT = 180  # a whole vault: 2,300 bindings cost 31 s of CPU, which a two-core CI machine feels
_SIG = re.compile(r"sig:([0-9a-f]+)")


class DriftError(RuntimeError):
    pass


class DriftMissing(DriftError):
    """drift is not installed (or not findable): nothing can be bound or checked. Never a per-binding failure."""


_DIRS = ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin")  # drift's installer, Homebrew


@functools.cache
def binary() -> str:
    """The drift executable: $ASBUILT_DRIFT, PATH, this clone's `git config asbuilt.drift` (written by
    init), then the usual install directories. GUI apps (the Obsidian Git plugin) run hooks with
    PATH=/usr/bin:/bin, where a Homebrew drift is invisible."""
    env = names.env("DRIFT")
    cands = [env] if env else []
    cands.append(shutil.which("drift"))
    cands.append(names.git_setting("drift"))
    cands += [str(Path(d).expanduser() / "drift") for d in _DIRS]
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    raise DriftMissing("drift not found (PATH, ASBUILT_DRIFT, git config asbuilt.drift, ~/.local/bin, "
                       "/opt/homebrew/bin, /usr/local/bin); install it: brew install fiberplane/tap/drift")


def _run(repo: str | Path, *args: str, timeout: int = TIMEOUT) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run([binary(), *args], cwd=str(repo), capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise DriftMissing("drift binary not found") from e
    except subprocess.TimeoutExpired as e:
        raise DriftError(f"drift {args[0]} timed out") from e


def link(repo: str | Path, doc: str, target: str) -> str:
    """Bind doc → target and return the sig. Always vouches, so re-links aren't refused;
    the note hash in our stamp carries the real "author verified this" semantics."""
    p = _run(repo, "link", doc, target, "--doc-is-still-accurate")
    out = (p.stdout + p.stderr).strip()
    m = _SIG.search(out)
    # Match drift's own prefixes, not substrings: a symbol may be called _explain_provision_error.
    bad = any(l.startswith(("error:", "refused")) for l in out.splitlines())
    if p.returncode != 0 or bad or not m:
        raise DriftError(out or f"drift link {target} failed")
    return m.group(1)


@functools.lru_cache(maxsize=1024)
def fingerprint(target: str, content: bytes) -> str | None:
    """drift's fingerprint of `target` in a file with this content, None if it has none. It depends on
    nothing else (checked on 1,250 bindings of five projects), so it says whether a text is the one a stamp
    was made from, which a commit found in the history only suggests."""
    path = target.split("#", 1)[0]
    with tempfile.TemporaryDirectory(prefix="asbuilt-fingerprint-") as d:
        root = Path(d)
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(content)
        (root / "drift.lock").write_text("version = 1\n")  # drift roots itself here
        (root / "fingerprint.md").write_text("x\n")
        try:
            return link(root, "fingerprint.md", target)
        except DriftMissing:
            raise
        except DriftError:
            return None


def unlink(repo: str | Path, doc: str, target: str) -> None:
    p = _run(repo, "unlink", doc, target)
    if p.returncode != 0:
        raise DriftError((p.stdout + p.stderr).strip())


def check_json(repo: str | Path) -> dict:
    p = _run(repo, "check", "--format", "json", timeout=CHECK_TIMEOUT)
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError as e:
        raise DriftError(f"drift check: bad JSON ({(p.stderr or p.stdout)[:200]})") from e


def anchors_for(check: dict, doc: str) -> list[dict] | None:
    """Anchor entries for one doc from check_json output, or None if drift didn't list it."""
    for d in check.get("docs", ()):
        if d.get("path") == doc:
            return list(d.get("anchors", ()))
    return None


BROKEN_CODES = frozenset({"symbol_not_found", "file_not_found"})


def parse_lock(text: str) -> dict[tuple[str, str], str]:
    try:
        return {(b["doc"], b["target"]): b["sig"] for b in tomllib.loads(text).get("bindings", ())}
    except (tomllib.TOMLDecodeError, KeyError) as e:
        raise DriftError(f"drift.lock can't be read ({e}). If that is from a merge conflict, `asbuilt ack` keeps the bindings of both "
                         "sides") from None


_KEY = re.compile(r'^(doc|target|sig) = "(.*)"$')


def joined(repo: Path, text: str) -> str | None:
    """A drift.lock that can't be read after a merge, with the bindings of both sides; None if it can be read, or
    isn't that. git puts only the lines that differ between its markers, so a binding of either side may
    share its `doc` line with the other's. Where both have the same binding, the one the code fits stays."""
    try:
        tomllib.loads(text)
        return None
    except tomllib.TOMLDecodeError:
        pass
    found: dict[tuple[str, str], list[str]] = {}
    now: dict[str, str] = {}
    base = False  # git can also show what both sides started from (merge.conflictStyle = diff3)
    for line in text.splitlines():
        if line.startswith("|||||||"):
            base = True
        elif line.startswith("======="):
            base = False
        elif line.strip() == "[[bindings]]" and not base:
            now = {}
        elif (m := _KEY.match(line)) and not base:
            now[m[1]] = m[2]
            if m[1] == "sig" and len(now) == 3:
                found.setdefault((now["doc"], now["target"]), []).append(m[2])
        elif line.strip() and not base and not line.startswith(("<<<<<<<", ">>>>>>>", "version", "#")):
            return None
    out = "version = 1\n"
    for (doc, target), sigs in found.items():
        p = repo / target.split("#", 1)[0]
        fits = [s for s in sigs if len(set(sigs)) > 1 and p.is_file() and fingerprint(target, p.read_bytes()) == s]
        out += f'\n[[bindings]]\ndoc = "{doc}"\ntarget = "{target}"\nsig = "{(fits or sigs)[0]}"\n'
    return out


_LOCKS: dict[str, tuple[tuple[int, int, int], dict[tuple[str, str], str]]] = {}


def lock(repo: str | Path, lock_path: str = "drift.lock") -> dict[tuple[str, str], str]:
    """drift.lock as {(doc, target): sig}. Parsed once per version of the file: the gate and the checks
    read it for every note, and a vault with ~1,500 bindings takes ~30 ms to parse."""
    p = Path(repo) / lock_path
    try:
        stt = p.stat()
    except FileNotFoundError:
        return {}
    key, version = str(p.resolve()), (stt.st_ino, stt.st_mtime_ns, stt.st_size)
    hit = _LOCKS.get(key)
    if hit is None or hit[0] != version:
        hit = (version, parse_lock(p.read_text(encoding="utf-8")))
        _LOCKS[key] = hit
    return dict(hit[1])
