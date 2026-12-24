"""Stamps: the record that a note was verified against specific fingerprints.

The file holds the stamps still in use, normally one per note; a new stamp takes the place of the note's
earlier ones, which stay in git history. (Until 0.2.3 it was append-only: one adopter's reached 50 MB in
eight weeks, of which the latest stamps were 1%, and GitHub refuses files over 100 MB.) Order in the file
means nothing, because a union merge can put an old line after a newer one: `stamped` decides.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import os
import re
import threading
import time
import weakref
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, fields, asdict, replace
from datetime import datetime, UTC
from pathlib import Path
from typing import Any, Protocol, TextIO

from . import gitx, names, writer
from .mentions import frontmatter_end

try:
    import fcntl
except ImportError:  # Windows: only the threads of one process take turns
    fcntl = None  # type: ignore[assignment]

INITIAL, UPDATE, ACK = "initial", "update", "ack"
FOUND = "bound as it was found: nobody checked it"  # the reason of a first stamp that no commit of the note made
MECHANICAL = ("ack", "pre-commit")  # who acks what can't have made a note wrong, without anybody reading it
VERSION = 3  # of the stamp format. 2 brought type tags; 3 says that the stamp took the place of the note's earlier ones


@dataclass
class Binding:
    sig: str  # drift's fingerprint of the top-level target
    deco: str = ""  # our hash of the target's decorators (drift misses decorator changes)
    qualnames: list[str] = field(default_factory=list)  # what the note actually mentioned under this target
    members: dict[str, str] = field(default_factory=dict)  # qualname → member hash at stamp time; bare hex = 0.1 Python scheme, else tagged (py2:, ts1:, json1:)


@dataclass
class Stamp:
    note: str  # vault-relative path
    note_hash: str
    bindings: dict[str, Binding]  # drift target → Binding
    mentions: dict[str, list[list[Any]]]  # drift target → [[raw, line], …]
    unresolved: list[str]
    stamped: str
    by: str
    verdict: str
    reason: str = ""
    dangling: list[str] = field(default_factory=list)  # code-like mentions that resolve to nothing in src
    snapshot: bool = False  # P25: a dated record; binds nothing, never blocks
    ambiguous: list[str] = field(default_factory=list)  # names in several files, so bound to none until the note says which
    acks: int = 0  # times someone has said this text is still right, instead of editing it
    v: int = field(default=VERSION, compare=False)

    def meant(self) -> dict[str, dict[str, set[str]]]:
        """Mention → the files it was bound to → the names it can have meant there ("" is the whole file). Not those it was
        bound to by mistake (`strayed`): the note loses nothing with them."""
        out: dict[str, dict[str, set[str]]] = {}
        for target, raws in self.mentions.items():
            if self.strayed(target):
                continue
            names_there = self.bindings[target].qualnames if target in self.bindings else ()
            for raw, _line in raws:
                out.setdefault(raw, {}).setdefault(target.split("#", 1)[0], set()).update(names_there)
        return out

    def paths(self) -> set[str]:
        """The files it binds."""
        return {t.split("#", 1)[0] for t in self.bindings if not self.strayed(t)}

    def strayed(self, target: str) -> bool:
        """Whether it binds this tool's own settings, which `init` moves, by mistake: until 0.5 a bare `config.json`
        could mean them."""
        return names.in_hidden(target.split("#", 1)[0]) and not any(
            names.in_hidden(raw.split("#", 1)[0]) for raw, _line in self.mentions.get(target, ()))

    def to_json(self) -> str:
        """Since format v2 every fingerprint carries a type tag (`drift:`, `ast:`) and members are
        stored as [qualname, fingerprint] pairs, never as a `"name": "<hex>"` mapping: a documented
        function called `get_access_token` next to a bare hex value reads to secret scanners as an
        access token (GitGuardian flagged exactly that on a user's repo, 2026-09-28)."""
        d = asdict(self)
        d["bindings"] = {t: _binding_out(b) for t, b in self.bindings.items()}
        for optional in ("ambiguous", "acks"):
            if not d[optional]:
                del d[optional]
        return json.dumps({"v": max(d.pop("v"), 2), **d}, separators=(",", ":"))  # a v1 line gets the tags of v2

    @classmethod
    def from_json(cls, line: str | bytes) -> Stamp:
        d = json.loads(line)
        d.setdefault("v", 1)  # every format reads the same way
        d["bindings"] = {k: _binding_in(v) for k, v in d["bindings"].items()}
        known = {f.name for f in fields(cls)}  # a later version may add fields
        return cls(**{k: v for k, v in d.items() if k in known})


def _tag(prefix: str, h: str) -> str:
    return f"{prefix}{h}" if h else ""


def _untag(h: str) -> str:
    return h.split(":", 1)[1] if ":" in h else h


def _binding_out(b: Binding) -> dict[str, Any]:
    return {"fp": _tag("drift:", b.sig), "deco": _tag("ast:", b.deco), "qualnames": b.qualnames,
            "members": [[q, h if ":" in h else _tag("ast:", h)] for q, h in b.members.items()]}


def _binding_in(v: dict[str, Any]) -> Binding:
    sig = _untag(v.get("fp", "")) or v.get("sig", "")  # v2 "fp", v1 "sig"
    members = v.get("members") or {}
    if isinstance(members, list):  # `ast:` is the 0.1 scheme, kept bare; newer schemes keep their tag
        members = {q: h[len("ast:"):] if h.startswith("ast:") else h for q, h in members}
    return Binding(sig=sig, deco=_untag(v.get("deco", "")), qualnames=list(v.get("qualnames", [])), members=dict(members))


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


_DEPENDS_ON = re.compile(r"^depends_on:\s*(.*)$", re.M)


def note_hash(text: str) -> str:
    """sha256 over the body after frontmatter, CRLF→LF, trailing whitespace stripped,
    plus the depends_on frontmatter value (it is a claim about code)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    start = frontmatter_end(lines)
    fm, body = lines[:start], lines[start:]
    while body and not body[-1].strip():  # trailing blank lines don't change the note
        body.pop()
    h = hashlib.sha256()
    for l in body:
        h.update(l.rstrip().encode("utf-8"))
        h.update(b"\n")
    m = _DEPENDS_ON.search("\n".join(fm))
    if m:
        h.update(b"depends_on:" + m.group(1).strip().encode("utf-8"))
    return "sha256:" + h.hexdigest()


def stamps_path(vault: str | Path) -> Path:
    return names.folder(vault) / "stamps.jsonl"


def stamps_rel(repo: str | Path, vault_rel: str) -> str:
    """The stamps file's path from the repository root, as git writes it."""
    return stamps_path(Path(repo) / vault_rel).relative_to(repo).as_posix()


_STAMPED_FIELD = re.compile(rb'"stamped":"([^"]*)"')  # inside a string its quotes would be escaped
_NOTE_FIELD = re.compile(rb'^\{(?:"v":\d+,)?"note":("(?:[^"\\]|\\.)*")')
_HASH_FIELD = re.compile(rb'"note_hash":"([^"]*)"')
_VERSION_FIELD = re.compile(rb'^\{"v":(\d+),')


def _note_of(line: bytes) -> str:
    """The note a line is about, without parsing the rest of it."""
    m = _NOTE_FIELD.match(line)
    try:
        return str(json.loads(m.group(1)) if m else json.loads(line)["note"])
    except (ValueError, KeyError, TypeError):
        raise Unreadable(f"stamps.jsonl has a line that is no stamp: {line[:40].decode(errors='replace')!r}. If that is from a "
                         "merge conflict, `asbuilt ack` keeps the stamps of both sides") from None


class Unreadable(RuntimeError):
    pass


def joined(text: str) -> str | None:
    """A stamps file with a merge conflict in it, with the stamps of both sides; None if it has none."""
    lines = text.removesuffix("\n").split("\n")
    kept = [l for l in lines if l.startswith("{") or not l.strip()]
    return "\n".join(kept) + "\n" if len(kept) < len(lines) and any(l.startswith("<<<<<<<") for l in lines) else None


def _lines(p: Path) -> list[bytes]:
    return [l for l in p.read_bytes().split(b"\n") if l.strip()] if p.exists() else []


class Stamps:
    """A vault's stamps by note, each note's oldest first. A note's lines are parsed when it is asked for:
    a file written before 0.2.3 holds thousands of superseded stamps that nothing needs to read."""

    def __init__(self, lines: list[bytes]):
        self._lines: dict[str, list[bytes]] = {}
        for l in lines:
            self._lines.setdefault(_note_of(l), []).append(l)
        self._parsed: dict[str, list[Stamp]] = {}
        self._latest: dict[str, Stamp] = {}

    def notes(self) -> list[str]:
        return sorted(self._lines)

    def for_note(self, note: str) -> list[Stamp]:
        if note not in self._parsed:
            stamps = [Stamp.from_json(l) for l in self._lines.get(note, ())]
            self._parsed[note] = sorted(stamps, key=lambda s: s.stamped)  # stable: a tie keeps file order
        return self._parsed[note]

    def latest(self, note: str) -> Stamp | None:
        """The newest, without parsing the others."""
        if note not in self._latest and (lines := self._lines.get(note)):
            when = lambda x: ((m := _STAMPED_FIELD.search(x[1])) and m[1] or b"", x[0])
            self._latest[note] = self._parsed[note][-1] if note in self._parsed else Stamp.from_json(max(enumerate(lines), key=when)[1])
        return self._latest.get(note)

    def standing(self, vault: Path, vault_rel: str, note: str, lock: Mapping[tuple[str, str], str], code: Code | None = None) -> Stamp | None:
        """What the note, as its file is now, was checked as (`vouched`). After a merge the newest stamp may be
        the other branch's, of another text: going by that one, until 0.5 the names and the code that this text
        has and the other hasn't were forgotten. `code`: for whoever goes by the hashes, and not only by the names."""
        lines = self._lines.get(note, ())
        if len(lines) < 2 or not (vault / note).is_file():
            return self.latest(note)
        text_hash = note_hash((vault / note).read_text(encoding="utf-8"))
        own = [] if _merged([_version(l) for l in lines]) else [l for l in lines if text_hash.encode() in l]  # the rest is history
        stamps = sorted(map(Stamp.from_json, own), key=lambda s: s.stamped) if own else self.for_note(note)
        return vouched(stamps, text_hash, lock, _in_vault(vault_rel, note), code)[0]

    def all_standing(self, vault: Path, vault_rel: str, lock: Mapping[tuple[str, str], str], code: Code | None = None) -> Iterator[tuple[str, Stamp]]:
        """Every note that has a stamp, with what it was checked as."""
        for note in self.notes():
            if s := self.standing(vault, vault_rel, note, lock, code):
                yield note, s

    def __iter__(self) -> Iterator[Stamp]:
        return (s for n in self.notes() for s in self.for_note(n))


def _version(line: bytes) -> int:
    return int(m[1]) if (m := _VERSION_FIELD.match(line)) else 1


def changes(repo: str | Path, vault_rel: str, note: str, since: str, until: str = "HEAD") -> list[str]:
    """The commits after `since` that changed the note's stamps, newest first. Merges too (`-m`): the gate stamps what is edited in one."""
    written = re.sub(r"([][\\.^$*+?(){}|])", r"\\\1", f'"note":{json.dumps(note)}')  # as `to_json` has it, for git's kind of pattern
    files = [_in_vault(vault_rel, f"{d}/stamps.jsonl") for d in (names.FOLDER, names.OLD_FOLDER)]
    found = gitx.run(repo, "log", "-m", "--format=%H", "--text", f"-G{written}", f"{since}..{until}", "--", *files, check=False).split()
    return list(dict.fromkeys(found))  # a merge comes up once for each of its parents


def _in_vault(vault_rel: str, path: str) -> str:
    return f"{vault_rel}/{path}" if vault_rel else path


def committed(repo: str | Path, vault_rel: str) -> Stamps:
    """The stamps as the last commit has them."""
    text = next((b for d in (names.FOLDER, names.OLD_FOLDER) if (b := gitx.blob_bytes(repo, "HEAD", _in_vault(vault_rel, f"{d}/stamps.jsonl")))), b"")
    return Stamps([l for l in text.split(b"\n") if l.strip()])


Texts = Callable[[], Mapping[str, list[str]]]


def texts(vault: Path) -> dict[str, list[str]]:
    """A vault's notes by the hash of their text. That reads every one of them, so `RecordStore` asks once."""
    out: dict[str, list[str]] = {}
    for p in sorted(vault.rglob("*.md")):
        note = p.relative_to(vault).as_posix()
        if not names.in_hidden(note) and p.is_file():
            out.setdefault(note_hash(p.read_text(encoding="utf-8", errors="replace")), []).append(note)
    return out


def load(vault: str | Path, *, as_written: bool = False, notes: Texts | None = None) -> Stamps:
    """`as_written`: without the stamps that a note finds under its former name (`_former`). `notes`: the vault's `texts`, for who
    has them already."""
    lines = _lines(stamps_path(vault))
    for i, note in () if as_written else _former(Path(vault), lines, notes):
        lines[i] = replace(Stamp.from_json(lines[i]), note=note).to_json().encode()
    return Stamps(lines)


def _former(vault: Path, lines: list[bytes], notes: Texts | None = None) -> list[tuple[int, str]]:
    """Lines that are about a note under another name than it has now: one branch renamed it and the other edited
    it, so the merge has the stamp of its text under a name that is gone. Left there, a change to what
    the edit named passed. Files from before format 3 also have the stamps of notes deleted long ago."""
    gone = {n for n in {_note_of(l) for l in lines if _version(l) >= VERSION} if not (vault / n).is_file()}
    orphans = {m[1].decode(): i for i, l in enumerate(lines) if _version(l) >= VERSION and (m := _HASH_FIELD.search(l)) and _note_of(l) in gone}
    if not orphans:
        return []
    known = {(_note_of(l), m[1].decode()) for l in lines if (m := _HASH_FIELD.search(l))}
    there = notes() if notes else texts(vault)
    return [(i, new) for h, i in orphans.items() if (new := next((n for n in there.get(h, ()) if (n, h) not in known), None))]


def former_names(vault: str | Path, note: str, notes: Texts | None = None) -> list[str]:
    """Names that are gone and still have stamps which `note` goes by."""
    lines = _lines(stamps_path(vault))
    return [_note_of(lines[i]) for i, n in _former(Path(vault), lines, notes) if n == note]


LOCK_WAIT_S = 60


class Busy(RuntimeError):
    """The records could not be locked, so nothing was written."""


class _Lock:
    """One lock file, as this process has it. The file's own lock keeps other processes out. It can't tell threads apart, and a
    second one taken by the same process would wait for the first, so inside the process threads take turns, and the one whose turn it
    is may go in again: stamping locks, and so does each write inside it."""

    def __init__(self) -> None:
        self.turn = threading.RLock()
        self.owner: int | None = None  # the thread whose turn it is
        self.depth = 0  # how often it went in
        self.file: TextIO | None = None


_locks: weakref.WeakValueDictionary[str, _Lock] = weakref.WeakValueDictionary()  # by path, for as long as somebody has or wants it
_finding = threading.Lock()


_IN_CACHE = "write.lock"  # what the lock is called there


def lock_path(vault: str | Path) -> Path:
    """The file that whoever writes the records of this vault holds. One for the whole checkout, because drift.lock is: in git's
    own folder, where no `git status` shows it, each worktree has another, and a move of `.asbuilt/` changes nothing. A copy of what is
    staged has no such folder, and its lock is in the vault's cache: a `.git` further up belongs to somebody else (a home folder that
    is a repository, with the temporary files in it). By its real path, because `/var` and `/private/var`, or a
    relative path and an absolute one, lead to the same file. This only says where it is: whoever takes it makes its folder."""
    here, real = Path(os.path.abspath(vault)), Path(os.path.realpath(vault))
    for d in (here, *here.parents, real, *real.parents):  # a vault can be a link to a folder that is somewhere else
        if (d / ".git").exists():
            return Path(_git_dir(str(d)), "asbuilt-write.lock")
        if d.name.startswith(names.COPY):
            break
    return Path(os.path.realpath(names.folder(real)), "cache", _IN_CACHE)


@functools.lru_cache(maxsize=32)
def _git_dir(top: str) -> str:
    return os.path.realpath(os.path.join(top, gitx.run(top, "rev-parse", "--git-dir").strip()))


@contextlib.contextmanager
def writing(vault: str | Path) -> Iterator[None]:
    """One writer at a time in a checkout. An agent acks several notes with parallel commands; each rewrites the stamps
    file and drift.lock, and without this the last one wins (24 parallel `drift link`s left 8 bindings)."""
    p = lock_path(vault)
    with _finding:
        lock = _locks.setdefault(str(p), _Lock())
    until = time.monotonic() + LOCK_WAIT_S
    if not lock.turn.acquire(timeout=LOCK_WAIT_S):
        raise Busy(f"another thread has been writing to {vault} for {LOCK_WAIT_S} s")
    try:
        if not lock.depth:
            lock.file = _flocked(p, until, vault)
            lock.owner = threading.get_ident()
        lock.depth += 1
        try:
            yield
        finally:
            lock.depth -= 1
            if not lock.depth:
                lock.owner = None
                f, lock.file = lock.file, None
                if f:
                    f.close()  # which releases it
    finally:
        lock.turn.release()


def _flocked(p: Path, until: float, vault: str | Path) -> TextIO | None:
    if fcntl is None:
        return None
    try:
        if p.name == _IN_CACHE:
            names.cache(os.path.realpath(vault))
        f = p.open("a")  # not "w": whoever only waits for it changes nothing
    except OSError as e:
        raise Busy(f"the records can't be locked ({e})") from e
    try:
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return f
            except BlockingIOError:
                if time.monotonic() > until:
                    raise Busy(f"another asbuilt has been writing to {vault} for {LOCK_WAIT_S} s") from None
                time.sleep(0.05)
            except OSError as e:  # a file system that has no locks
                raise Busy(f"the records can't be locked ({p}: {e})") from e
    except BaseException:
        f.close()
        raise


def held(vault: str | Path) -> bool:
    """Whether this thread is the one that may write."""
    p = str(lock_path(vault))
    with _finding:
        lock = _locks.get(p)
    return lock is not None and lock.owner == threading.get_ident()


def _write(p: Path, lines: list[bytes]) -> None:
    # A blank line between stamps: git then merges two branches that stamped neighbouring notes without
    # a conflict, on GitHub too, where a pull request ignores `merge=union`.
    writer.replace_file(p, b"\n".join(l + b"\n" for l in lines))


def acked(stamps: list[Stamp], text_hash: str) -> int:
    """How often someone has acked this text (`stamps`: one note's, oldest first). What the gate and a bare
    `asbuilt ack` ack by themselves doesn't count, nor does `rebind`: nobody looked."""
    n = 0
    for s in stamps:
        if s.note_hash == text_hash:
            by_hand = s.verdict == ACK and s.by not in MECHANICAL and not s.reason.startswith(("mechanical", "rebind"))
            n = max(s.acks, n + by_hand)  # the count a stamp carries includes its own ack
    return n


def put(vault: str | Path, stamp: Stamp) -> None:
    """Record `stamp` in place of the note's earlier ones. Other notes' lines keep their place, and a new
    note goes in note order rather than at the end, so branches that stamp different notes rarely touch
    the same lines."""
    p = stamps_path(vault)
    with writing(vault):
        lines = _lines(p)
        notes = [_note_of(l) for l in lines]
        earlier = sorted((Stamp.from_json(l) for l, n in zip(lines, notes) if n == stamp.note), key=lambda s: s.stamped)
        stamp.acks = acked([*earlier, stamp], stamp.note_hash)
        new = stamp.to_json().encode()
        at = next((i for i, n in enumerate(notes) if n == stamp.note), None)
        if at is None:
            at = next((i for i, n in enumerate(notes) if n > stamp.note), len(lines))
        _write(p, [l for l, n in zip(lines[:at], notes) if n != stamp.note] + [new]
               + [l for l, n in zip(lines[at:], notes[at:]) if n != stamp.note])


def forget(vault: str | Path, note: str) -> None:
    """Drop a deleted note's stamps."""
    p = stamps_path(vault)
    with writing(vault):
        lines = _lines(p)
        kept = [l for l in lines if _note_of(l) != note]
        if len(kept) != len(lines):
            _write(p, kept)


def rename(vault: str | Path, old: str, new: str) -> None:
    """Move a note's stamps to its new name: all of them, because after a merge it takes several to say what it
    was checked as."""
    p = stamps_path(vault)
    with writing(vault):
        lines = _lines(p)
        moved = [replace(Stamp.from_json(l), note=new).to_json().encode() for l in lines if _note_of(l) == old]
        if moved:
            kept = [l for l in lines if _note_of(l) != old]
            at = next((i for i, l in enumerate(kept) if _note_of(l) > new), len(kept))
            _write(p, kept[:at] + moved + kept[at:])


def compact(vault: str | Path, lock: Mapping[tuple[str, str], str], vault_rel: str, code: Code | None = None) -> tuple[int, int]:
    """Keep one stamp for each existing note: what it is compared with, which after a merge may be put
    together from several. Returns (stamps before, stamps kept)."""
    vault = Path(vault)
    with writing(vault):
        all_stamps = load(vault)
        before = sum(len(v) for v in all_stamps._lines.values())
        out: list[bytes] = []
        for note in all_stamps.notes():
            f = vault / note
            if not f.exists():
                continue
            stamps = all_stamps.for_note(note)
            text_hash = note_hash(f.read_text(encoding="utf-8"))
            now, _odd = vouched(stamps, text_hash, lock, _in_vault(vault_rel, note), code)
            out.append(replace(now, acks=acked(stamps, now.note_hash), v=VERSION).to_json().encode())
        if before:
            _write(stamps_path(vault), out)
    return before, len(out)


MERGED = 3  # as many stamps as a merge usually leaves a note with; more of an older format are its history


def _merged(versions: list[int]) -> bool:
    """Whether one note's stamps are what merged branches each made of it, and not what it was over time."""
    return len(versions) <= MERGED or min(versions) >= VERSION


class Code(Protocol):
    """What the code is now, for `vouched` to tell which of several stamps knew it."""
    def sig(self, target: str, sig: str) -> bool: ...
    def deco(self, target: str, deco: str) -> bool: ...
    def member(self, target: str, qualname: str, h: str) -> bool: ...


def vouched(stamps: list[Stamp], text_hash: str, lock: Mapping[tuple[str, str], str], doc: str,
            code: Code | None = None) -> tuple[Stamp, set[str]]:
    """What `stamps` (one note's, oldest first) vouch for, and the targets that drift.lock has otherwise.

    Normally that is the newest stamp of the note's text, with nothing left over. A merge leaves the note with a
    stamp from each branch, and drift.lock with some bindings of either. What a name was checked as is then taken
    from whichever knew the code as it is (`code`; without it, from the first): out of the stamps of this
    text, and of the others those that drift.lock agrees with. So one branch's ack counts for the other
    branch's edit, and two branches that each acked one name of a file both count. (Until 0.2.3 a binding the
    lock had otherwise made the whole note `unknown`, and `unknown` passes.)

    When both branches edited the note, no stamp has its text, and they speak for it together: every name that
    any of them bound is bound, and a name waits for its code if any of them had it waiting. (Until 0.5 only the
    newest one's names in a file counted, and a change to the others passed.)

    A file from before 0.2.3 holds every stamp the note ever had. Those of other texts are its past, not a
    branch's: one that happens to agree with the lock says nothing about this text."""
    ours = [s for s in reversed(stamps) if s.note_hash == text_hash]
    others = [s for s in reversed(stamps) if s.note_hash != text_hash]
    merged = _merged([s.v for s in stamps])
    order = [*ours, *others] if merged or not ours else ours
    base = order[0]
    if len(order) == 1:
        return base, {t for t, b in base.bindings.items() if lock.get((doc, t)) != b.sig}
    bindings, mentions = {}, dict(base.mentions)
    for t in dict.fromkeys(t for s in order for t in s.bindings):
        own = base.bindings.get(t) if ours or not merged else None
        # A conflict in drift.lock settled for one side drops the other's bindings: its stamp still has them.
        if not own and (doc, t) not in lock and not (merged and not ours):
            continue
        having = [s for s in order if t in s.bindings]
        trusted = [s.bindings[t] for s in having
                   if s is base and own or merged and s.note_hash == text_hash or s.bindings[t].sig == lock.get((doc, t))]
        every = [s.bindings[t] for s in having]
        first = (trusted or every)[0]
        quals = own.qualnames if own else list(dict.fromkeys(q for b in every for q in b.qualnames))
        known = {q: [b.members[q] for b in trusted if q in b.members] or [b.members[q] for b in every if q in b.members]
                 for q in (own.members if own else quals)}
        bindings[t] = Binding(
            sig=_pick([b.sig for b in trusted] or [first.sig], lambda x: code.sig(t, x) if code else x == lock.get((doc, t))),  # noqa: B023
            deco=_pick([b.deco for b in trusted] or [first.deco], lambda x: code is not None and code.deco(t, x)),  # noqa: B023
            qualnames=quals,
            members={q: _pick(hs, lambda h: code is not None and code.member(t, q, h)) for q, hs in known.items() if hs})  # noqa: B023
        if not own:
            mentions[t] = list({raw: [raw, line] for s in reversed(having) for raw, line in s.mentions.get(t, [])}.values())
    odd = {t for t, b in bindings.items() if lock.get((doc, t)) != b.sig}
    bound = {raw for raws in mentions.values() for raw, _line in raws}
    speak = [base] if ours else order
    left = {f: sorted({raw for s in speak for raw in getattr(s, f)} - bound) for f in ("unresolved", "ambiguous", "dangling")}
    whole = replace(base, bindings=bindings, mentions=mentions,
                    unresolved=left["unresolved"], ambiguous=left["ambiguous"], dangling=left["dangling"])
    return (base if whole == base else whole), odd


def _pick(options: list[str], fits: Callable[[str], bool]) -> str:
    """The option that fits the code, if they differ; else the first."""
    return next((x for x in options if len(set(options)) > 1 and fits(x)), options[0])


def latest(note_stamps: list[Stamp]) -> Stamp | None:
    return note_stamps[-1] if note_stamps else None
