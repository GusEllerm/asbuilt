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

from . import config, gitx, writer
from .mentions import frontmatter_end

try:
    import fcntl
except ImportError:  # Windows: only the threads of one process take turns
    fcntl = None  # type: ignore[assignment]

INITIAL, UPDATE, ACK = "initial", "update", "ack"
FOUND = "bound as it was found: nobody checked it"  # the reason of a first stamp that no commit of the note made
MECHANICAL = ("ack", "pre-commit")  # who acks what can't have made a note wrong, without anybody reading it
VERSION = 3  # of the stamp format, since 0.5. An older line is refused (`_checked`), and one of a later version read as far as it goes


@dataclass
class Binding:
    sig: str  # drift's fingerprint of the top-level target
    deco: str = ""  # our hash of the target's decorators (drift misses decorator changes)
    qualnames: list[str] = field(default_factory=list)  # what the note actually mentioned under this target
    members: dict[str, str] = field(default_factory=dict)  # qualname → member hash at stamp time, with the tag of its scheme (py3:, ts1:, json1:)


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
        """Whether it binds this tool's own settings by mistake: until 0.5 a bare `config.json` could mean them."""
        return config.in_hidden(target.split("#", 1)[0]) and not any(
            config.in_hidden(raw.split("#", 1)[0]) for raw, _line in self.mentions.get(target, ()))

    def to_json(self) -> str:
        """Every fingerprint carries a type tag (`drift:`, `ast:`) and members are
        stored as [qualname, fingerprint] pairs, never as a `"name": "<hex>"` mapping: a documented
        function called `get_access_token` next to a bare hex value reads to secret scanners as an
        access token (GitGuardian flagged exactly that on a user's repo, 2026-09-28)."""
        d = asdict(self)
        d["bindings"] = {t: _binding_out(b) for t, b in self.bindings.items()}
        for optional in ("ambiguous", "acks"):
            if not d[optional]:
                del d[optional]
        return json.dumps({"v": d.pop("v"), **d}, separators=(",", ":"))

    @classmethod
    def from_json(cls, line: str | bytes) -> Stamp:
        """Raises `Unreadable` for a line that is damaged, or from an older version."""
        try:
            d: dict[str, Any] = json.loads(line)
            if d.get("v", 1) < VERSION:
                raise _old_format(d.get("note"))
            d["bindings"] = {k: _binding_in(v) for k, v in d["bindings"].items()}
            known = {f.name for f in fields(cls)}  # a later version may add fields
            s = cls(**{k: v for k, v in d.items() if k in known})
            if not _sound(s):
                raise ValueError("a field holds something else than it should")
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
            note = _note_of(line if isinstance(line, bytes) else line.encode())
            raise Unreadable(f"the stamp of {note} in stamps.jsonl is damaged ({type(e).__name__}: {e}), so nothing says what the note was checked as. "
                             "Take that line from git again, or delete it, read the note against its code and `asbuilt ack` it") from e
        if old := [q for b in s.bindings.values() for q, h in b.members.items() if h.startswith(_OLD_SCHEMES) or ":" not in h]:
            raise Unreadable(f"the stamp of {s.note} in stamps.jsonl has hashes from before asbuilt 0.5 (of {', '.join(old[:3])}), which this version "
                             f"can't compare. 0.5.1 can: {config.bridge('compact', 'rebind')}. It names the notes that it leaves, because their code changed "
                             "or they were edited past the gate. Correct those that are wrong and `git add` them. Then, for each of them, corrected or not: "
                             f"{config.bridge('ack')} <note> -m \"<why>\". Then the first two commands again, until they name none, and commit. While a file "
                             "that a note names can't be parsed, its old hashes stay: correct the file first, or run 0.5.1 with a newer Python")
        return s


def _sound(s: Stamp) -> bool:
    """Whether each field holds what the check takes for granted. A line that was cut off is no JSON; one that somebody edited may be."""
    texts = (s.note, s.note_hash, s.stamped, s.by, s.verdict, s.reason, *s.unresolved, *s.dangling, *s.ambiguous)
    rows = [row for raws in s.mentions.values() for row in raws]
    return (all(isinstance(t, str) for t in texts) and all(isinstance(f, list) for f in (s.unresolved, s.dangling, s.ambiguous))
            and all(isinstance(r, list) and len(r) == 2 and isinstance(r[0], str) and isinstance(r[1], int) for r in rows)
            and isinstance(s.snapshot, bool) and isinstance(s.acks, int))


_OLD_SCHEMES = ("py2:", "ast:")  # of a member: only the first definition of a name, or what one Python's `ast.dump` prints. `deco` has `ast:` for good


def _old_format(note: object) -> Unreadable:
    return Unreadable(f"stamps.jsonl has a stamp in the format from before asbuilt 0.5 (of {note}), which this version doesn't read. 0.5.1 does, "
                      f"and brings the file up to date: {config.bridge('compact', 'rebind')}. Then commit")


def _tag(prefix: str, h: str) -> str:
    return f"{prefix}{h}" if h else ""


def _untag(h: str) -> str:
    return h.split(":", 1)[1] if ":" in h else h


def _binding_out(b: Binding) -> dict[str, Any]:
    return {"fp": _tag("drift:", b.sig), "deco": _tag("ast:", b.deco), "qualnames": b.qualnames,
            "members": [[q, h] for q, h in b.members.items()]}


def _binding_in(v: dict[str, Any]) -> Binding:
    fp, deco, names, members = v["fp"], v["deco"], v["qualnames"], dict(v["members"])
    if not (isinstance(names, list) and all(isinstance(x, str) for x in (fp, deco, *names, *members, *members.values()))):
        raise ValueError("a binding holds something else than names and hashes")
    return Binding(sig=_untag(fp), deco=_untag(deco), qualnames=names, members=members)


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
    return Path(vault) / config.FOLDER / "stamps.jsonl"


def refuse_old(vault: Path, *, staged: bool = False) -> None:
    """Raise `Unreadable` if the vault has stamps in the old folder, also beside the new one: a branch from before the move that is merged
    after it brings its stamps there. `staged`: git's index has them there."""
    if why := config.from_livedocs(vault / config.OLD_FOLDER / "stamps.jsonl", f"{vault.name}/{config.OLD_FOLDER}/stamps.jsonl", staged=staged):
        raise Unreadable(why)


def read_note(vault: Path, note: str) -> str:
    """A note's text, to compare with what its stamp is about."""
    try:
        return (vault / note).read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise Unreadable(f"{note} is not UTF-8 text (byte {e.start}), so nothing can say whether it is as it was stamped. Save it as UTF-8") from e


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
    except (ValueError, KeyError, TypeError, RecursionError):
        raise Unreadable(f"stamps.jsonl has a line that is no stamp: {line[:40].decode(errors='replace')!r}. If that is from a "
                         "merge conflict, `asbuilt ack` keeps the stamps of both sides") from None


def _hash_of(line: bytes) -> str | None:
    """The hash of the text that a line is about, without parsing the rest of it."""
    m = _HASH_FIELD.search(line)
    try:
        return m[1].decode() if m else None
    except UnicodeDecodeError:
        return Stamp.from_json(line).note_hash  # raises, and says whose stamp it is


class Unreadable(RuntimeError):
    """The stamps, or a note that they are about, can't be read here. That must not read as a pass."""


def joined(text: str) -> str | None:
    """A stamps file with a merge conflict in it, with the stamps of both sides; None if it has none."""
    lines = text.removesuffix("\n").split("\n")
    kept = [l for l in lines if l.startswith("{") or not l.strip()]
    return "\n".join(kept) + "\n" if len(kept) < len(lines) and any(l.startswith("<<<<<<<") for l in lines) else None


def _lines(vault: str | Path) -> list[bytes]:
    """The stamps file, line by line. Raises `Unreadable` if any line is from an older version, also of a note that nobody asks about."""
    refuse_old(Path(vault))
    p = stamps_path(vault)
    lines = [l for l in p.read_bytes().split(b"\n") if l.strip()] if p.exists() else []
    for l in lines:
        _checked(l)
    return lines


_OLD_MEMBER = re.compile(rb'",\s*"(?:py2:|ast:|[0-9a-f]*"\s*\])')  # in `["name","py2:…"]`, which `deco` isn't. It finds some words too


def _checked(line: bytes) -> None:
    """Parses a line only if its beginning doesn't say which format it has, if it may have an old hash in it, or if it was cut off."""
    note = _note_of(line)
    if not (m := _VERSION_FIELD.match(line)) or _OLD_MEMBER.search(line) or not line.rstrip().endswith(b"}"):
        Stamp.from_json(line)
    elif int(m[1]) < VERSION:
        raise _old_format(note)


class Stamps:
    """A vault's stamps by note, each note's oldest first. A note's lines are parsed when it is asked for."""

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
        if len(self._lines.get(note, ())) < 2 or not (vault / note).is_file():
            return self.latest(note)
        return vouched(self.for_note(note), note_hash(read_note(vault, note)), lock, _in_vault(vault_rel, note), code)[0]

    def all_standing(self, vault: Path, vault_rel: str, lock: Mapping[tuple[str, str], str], code: Code | None = None) -> Iterator[tuple[str, Stamp]]:
        """Every note that has a stamp, with what it was checked as."""
        for note in self.notes():
            if s := self.standing(vault, vault_rel, note, lock, code):
                yield note, s

    def __iter__(self) -> Iterator[Stamp]:
        return (s for n in self.notes() for s in self.for_note(n))


def changes(repo: str | Path, vault_rel: str, note: str, since: str, until: str = "HEAD") -> list[str]:
    """The commits after `since` that changed the note's stamps, newest first. Merges too (`-m`): the gate stamps what is edited in one."""
    written = re.sub(r"([][\\.^$*+?(){}|])", r"\\\1", f'"note":{json.dumps(note)}')  # as `to_json` has it, for git's kind of pattern
    found = gitx.run(repo, "log", "-m", "--format=%H", "--text", f"-G{written}", f"{since}..{until}", "--", _file(vault_rel), check=False).split()
    return list(dict.fromkeys(found))  # a merge comes up once for each of its parents


def _in_vault(vault_rel: str, path: str) -> str:
    return f"{vault_rel}/{path}" if vault_rel else path


def _file(vault_rel: str) -> str:
    return _in_vault(vault_rel, f"{config.FOLDER}/stamps.jsonl")


def committed(repo: str | Path, vault_rel: str) -> set[tuple[str, ...]]:
    """The stamps that the last commit has: (note, stamped, by, reason). Any format has these, and it may still be an older one: 0.5.1 has
    just brought the file up to date, and nobody has committed that."""
    out: set[tuple[str, ...]] = set()
    for line in (gitx.blob_bytes(repo, "HEAD", _file(vault_rel)) or b"").split(b"\n"):
        try:
            d = json.loads(line)
            out.add(tuple(d[k] for k in ("note", "stamped", "by", "reason")))
        except (ValueError, KeyError, TypeError, RecursionError):  # not to say from this that something is committed
            continue
    return out


Texts = Callable[[], Mapping[str, list[str]]]


def texts(vault: Path) -> dict[str, list[str]]:
    """A vault's notes by the hash of their text. That reads every one of them, so `RecordStore` asks once."""
    out: dict[str, list[str]] = {}
    for p in sorted(vault.rglob("*.md")):
        note = p.relative_to(vault).as_posix()
        if not config.in_hidden(note) and p.is_file():
            out.setdefault(note_hash(p.read_text(encoding="utf-8", errors="replace")), []).append(note)
    return out


def load(vault: str | Path, *, as_written: bool = False, notes: Texts | None = None) -> Stamps:
    """`as_written`: without the stamps that a note finds under its former name (`_former`). `notes`: the vault's `texts`, for who
    has them already."""
    lines = _lines(vault)
    for i, note in () if as_written else _former(Path(vault), lines, notes):
        lines[i] = replace(Stamp.from_json(lines[i]), note=note).to_json().encode()
    return Stamps(lines)


def _former(vault: Path, lines: list[bytes], notes: Texts | None = None) -> list[tuple[int, str]]:
    """Lines that are about a note under another name than it has now: one branch renamed it and the other edited
    it, so the merge has the stamp of its text under a name that is gone. Left there, a change to what
    the edit named passed."""
    gone = {n for n in {_note_of(l) for l in lines} if not (vault / n).is_file()}
    orphans = {h: i for i, l in enumerate(lines) if (h := _hash_of(l)) and _note_of(l) in gone}
    if not orphans:
        return []
    known = {(_note_of(l), _hash_of(l)) for l in lines}
    there = notes() if notes else texts(vault)
    return [(i, new) for h, i in orphans.items() if (new := next((n for n in there.get(h, ()) if (n, h) not in known), None))]


def former_names(vault: str | Path, note: str, notes: Texts | None = None) -> list[str]:
    """Names that are gone and still have stamps which `note` goes by."""
    lines = _lines(vault)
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
        if d.name.startswith(config.COPY):
            break
    return Path(os.path.realpath(real / config.FOLDER), "cache", _IN_CACHE)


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


def _cache(vault: str) -> None:
    """The folder for what belongs to one machine, made if it isn't there. It keeps itself out of git, also where the vault's own
    `.gitignore` has no rule for it."""
    d = Path(vault) / config.FOLDER / "cache"
    d.mkdir(parents=True, exist_ok=True)
    if not (d / ".gitignore").exists():
        (d / ".gitignore").write_text("*\n")


def _flocked(p: Path, until: float, vault: str | Path) -> TextIO | None:
    if fcntl is None:
        return None
    try:
        if p.name == _IN_CACHE:
            _cache(os.path.realpath(vault))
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
        lines = _lines(vault)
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
        lines = _lines(vault)
        kept = [l for l in lines if _note_of(l) != note]
        if len(kept) != len(lines):
            _write(p, kept)


def of_two_names(stamps: list[Stamp]) -> list[Stamp]:
    """What counts of the stamps that one note got under two names. One that only says how the note was found was made because its other name
    wasn't looked up. Beside a stamp that somebody made of the same text it would answer for a change that nobody has read about."""
    read = {s.note_hash for s in stamps if s.reason != FOUND}
    return [s for s in stamps if s.reason != FOUND or s.note_hash not in read]


def rename(vault: str | Path, old: str, new: str) -> None:
    """Move a note's stamps to its new name: all of them, because after a merge it takes several to say what it
    was checked as. If the new name has some too, those that count of both (`of_two_names`), each once."""
    p = stamps_path(vault)
    with writing(vault):
        lines = _lines(vault)
        moved = [replace(Stamp.from_json(l), note=new) for l in lines if _note_of(l) == old]
        if moved:
            there = [Stamp.from_json(l) for l in lines if _note_of(l) == new]
            count = of_two_names([*there, *moved]) if there else moved
            kept = [l for l in lines if (n := _note_of(l)) != old and (n != new or Stamp.from_json(l) in count)]
            at = next((i for i, l in enumerate(kept) if _note_of(l) > new), len(kept))
            _write(p, kept[:at] + [s.to_json().encode() for s in count if s in moved and s not in there] + kept[at:])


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
            text_hash = note_hash(read_note(vault, note))
            now, _odd = vouched(stamps, text_hash, lock, _in_vault(vault_rel, note), code)
            out.append(replace(now, acks=acked(stamps, now.note_hash), v=VERSION).to_json().encode())
        if before:
            _write(stamps_path(vault), out)
    return before, len(out)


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
    newest one's names in a file counted, and a change to the others passed.)"""
    ours = [s for s in reversed(stamps) if s.note_hash == text_hash]
    others = [s for s in reversed(stamps) if s.note_hash != text_hash]
    order = [*ours, *others]
    base = order[0]
    if len(order) == 1:
        return base, {t for t, b in base.bindings.items() if lock.get((doc, t)) != b.sig}
    bindings, mentions = {}, dict(base.mentions)
    for t in dict.fromkeys(t for s in order for t in s.bindings):
        own = base.bindings.get(t) if ours else None
        # A conflict in drift.lock settled for one side drops the other's bindings: its stamp still has them.
        if ours and not own and (doc, t) not in lock:
            continue
        having = [s for s in order if t in s.bindings]
        trusted = [s.bindings[t] for s in having
                   if s.note_hash == text_hash or s.bindings[t].sig == lock.get((doc, t))]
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
