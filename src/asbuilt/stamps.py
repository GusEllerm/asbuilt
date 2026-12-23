"""Stamps: the record that a note was verified against specific fingerprints.

The file holds the stamps still in use, normally one per note; a new stamp takes the place of the note's
earlier ones, which stay in git history. (Until 0.2.3 it was append-only: one adopter's reached 50 MB in
eight weeks, of which the latest stamps were 1%, and GitHub refuses files over 100 MB.) Order in the file
means nothing, because a union merge can put an old line after a newer one: `stamped` decides.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass, field, fields, asdict, replace
from datetime import datetime, timezone
from pathlib import Path

from . import names
from .mentions import frontmatter_end

try:
    import fcntl
except ImportError:  # Windows: no lock
    fcntl = None

INITIAL, UPDATE, ACK = "initial", "update", "ack"
FOUND = "bound as it was found: nobody checked it"  # the reason of a first stamp that no commit of the note made
MECHANICAL = ("ack", "pre-commit")  # who acks what can't have made a note wrong, without anybody reading it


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
    mentions: dict[str, list[list]]  # drift target → [[raw, line], …]
    unresolved: list[str]
    stamped: str
    by: str
    verdict: str
    reason: str = ""
    dangling: list[str] = field(default_factory=list)  # code-like mentions that resolve to nothing in src
    snapshot: bool = False  # P25: a dated record; binds nothing, never blocks
    ambiguous: list[str] = field(default_factory=list)  # names in several files, so bound to none until the note says which
    acks: int = 0  # times someone has said this text is still right, instead of editing it

    def meant(self) -> dict[str, dict[str, set[str]]]:
        """Mention → the files it was bound to → the names it can have meant there ("" is the whole file)."""
        out: dict[str, dict[str, set[str]]] = {}
        for target, raws in self.mentions.items():
            names_there = self.bindings[target].qualnames if target in self.bindings else ()
            for raw, _line in raws:
                out.setdefault(raw, {}).setdefault(target.split("#", 1)[0], set()).update(names_there)
        return out

    def paths(self) -> set[str]:
        """The files it binds."""
        return {t.split("#", 1)[0] for t in self.bindings}

    def to_json(self) -> str:
        """Stamp format v2. Every fingerprint carries a type tag (`drift:`, `ast:`) and members are
        stored as [qualname, fingerprint] pairs, never as a `"name": "<hex>"` mapping: a documented
        function called `get_access_token` next to a bare hex value reads to secret scanners as an
        access token (GitGuardian flagged exactly that on a user's repo, 2026-09-28)."""
        d = asdict(self)
        d["bindings"] = {t: _binding_out(b) for t, b in self.bindings.items()}
        for optional in ("ambiguous", "acks"):
            if not d[optional]:
                del d[optional]
        return json.dumps({"v": 2, **d}, separators=(",", ":"))

    @classmethod
    def from_json(cls, line: str) -> "Stamp":
        d = json.loads(line)
        d.pop("v", None)  # v1 lines have no version; both formats read the same way
        d["bindings"] = {k: _binding_in(v) for k, v in d["bindings"].items()}
        known = {f.name for f in fields(cls)}  # a later version may add fields
        return cls(**{k: v for k, v in d.items() if k in known})


def _tag(prefix: str, h: str) -> str:
    return f"{prefix}{h}" if h else ""


def _untag(h: str) -> str:
    return h.split(":", 1)[1] if ":" in h else h


def _binding_out(b: Binding) -> dict:
    return {"fp": _tag("drift:", b.sig), "deco": _tag("ast:", b.deco), "qualnames": b.qualnames,
            "members": [[q, h if ":" in h else _tag("ast:", h)] for q, h in b.members.items()]}


def _binding_in(v: dict) -> Binding:
    sig = _untag(v.get("fp", "")) or v.get("sig", "")  # v2 "fp", v1 "sig"
    members = v.get("members") or {}
    if isinstance(members, list):  # `ast:` is the 0.1 scheme, kept bare; newer schemes keep their tag
        members = {q: h[len("ast:"):] if h.startswith("ast:") else h for q, h in members}
    return Binding(sig=sig, deco=_untag(v.get("deco", "")), qualnames=list(v.get("qualnames", [])), members=dict(members))


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def _note_of(line: bytes) -> str:
    """The note a line is about, without parsing the rest of it."""
    m = _NOTE_FIELD.match(line)
    try:
        return json.loads(m.group(1)) if m else json.loads(line)["note"]
    except (ValueError, KeyError, TypeError):
        raise Unreadable(f"stamps.jsonl has a line that is no stamp: {line[:40].decode(errors='replace')!r}. If it has conflict markers, "
                         "delete those and keep the lines of both sides") from None


class Unreadable(RuntimeError):
    pass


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

    def standing(self, vault: Path, vault_rel: str, note: str, lock: dict[tuple[str, str], str]) -> Stamp | None:
        """What the note, as its file is now, was checked as (`vouched`). After a merge the newest stamp may be
        the other branch's, of another text: going by that one, until 0.5 the names and the code that this text
        has and the other hasn't were forgotten."""
        lines = self._lines.get(note, ())
        if len(lines) < 2 or not (vault / note).is_file():
            return self.latest(note)
        text_hash = note_hash((vault / note).read_text(encoding="utf-8"))
        own = [l for l in lines if text_hash.encode() in l] if len(lines) > MERGED else []  # the rest is history
        stamps = sorted(map(Stamp.from_json, own), key=lambda s: s.stamped) if own else self.for_note(note)
        return vouched(stamps, text_hash, lock, f"{vault_rel}/{note}")[0]

    def __iter__(self):
        return (s for n in self.notes() for s in self.for_note(n))


def load(vault: str | Path) -> Stamps:
    return Stamps(_lines(stamps_path(vault)))


LOCK_WAIT_S = 60
_held: set[str] = set()  # vaults this process has locked: stamping locks, and so does the write inside it


class Busy(RuntimeError):
    pass


@contextlib.contextmanager
def writing(vault: str | Path):
    """One writer at a time. An agent acks several notes with parallel commands; each rewrites the stamps
    file and drift.lock, and without this the last one wins (24 parallel `drift link`s left 8 bindings)."""
    p = stamps_path(vault).parent / "cache" / "write.lock"
    if fcntl is None or str(p) in _held:
        yield
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w") as f:
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise Busy(f"another asbuilt has been writing to {vault} for {LOCK_WAIT_S} s") from None
                time.sleep(0.05)
        _held.add(str(p))
        try:
            yield
        finally:
            _held.discard(str(p))  # closing the file releases the lock


def _write(p: Path, lines: list[bytes]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name, dir=p.parent)
    try:
        # A blank line between stamps: git then merges two branches that stamped neighbouring notes without
        # a conflict, on GitHub too, where a pull request ignores `merge=union`.
        with os.fdopen(fd, "wb") as f:
            f.write(b"\n".join(l + b"\n" for l in lines))
        os.chmod(tmp, p.stat().st_mode & 0o777 if p.exists() else 0o644)  # mkstemp makes it private
        os.replace(tmp, p)  # an interrupted write must not leave half a file
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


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
        kept = [l for l in lines if _note_of(l) != old]
        at = next((i for i, l in enumerate(kept) if _note_of(l) > new), len(kept))
        _write(p, kept[:at] + moved + kept[at:])


def compact(vault: str | Path, lock: dict[tuple[str, str], str], vault_rel: str, fits=None) -> tuple[int, int]:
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
            now, _odd = vouched(stamps, text_hash, lock, f"{vault_rel}/{note}" if vault_rel else note, fits)
            out.append(replace(now, acks=acked(stamps, now.note_hash)).to_json().encode())
        if before:
            _write(stamps_path(vault), out)
    return before, len(out)


def for_note(all_stamps: "Stamps | list[Stamp]", note: str) -> list[Stamp]:
    if isinstance(all_stamps, Stamps):
        return all_stamps.for_note(note)
    return [s for s in all_stamps if s.note == note]


MERGED = 3  # as many stamps as a merge leaves a note with; more come from a file written before 0.2.3


def vouched(stamps: list[Stamp], text_hash: str, lock: dict[tuple[str, str], str], doc: str,
            fits=None) -> tuple[Stamp, set[str]]:
    """What `stamps` (one note's, oldest first) vouch for, and the targets that drift.lock has otherwise.

    Normally that is the newest stamp of the note's text, with nothing left over. A merge can leave the note
    with a stamp from each branch, and drift.lock with some bindings of either. A binding then comes from
    the stamp the code fits best (`fits`: higher is better; without it, the lock decides), out of the newest one of this text and those
    that agree with the lock: one branch's ack counts for the other branch's edit, and what either branch's
    note named stays bound. (Until 0.2.3 a binding the lock had otherwise made the whole note `unknown`,
    and `unknown` passes.) When both branches edited the note, no stamp has its text, and they speak for it
    together: what any of them bound is bound, and a name waits for its code if any of them had it waiting.

    A file from before 0.2.3 holds every stamp the note ever had. Those of other texts are its past, not a
    branch's: one that happens to agree with the lock says nothing about this text."""
    ours = [s for s in reversed(stamps) if s.note_hash == text_hash]
    others = [s for s in reversed(stamps) if s.note_hash != text_hash]
    few = len(stamps) <= MERGED
    order = [*ours, *others] if few or not ours else ours
    base = order[0]
    agrees = lambda s, t: t in s.bindings and s.bindings[t].sig == lock.get((doc, t))
    fits = fits or (lambda t, b: b.sig == lock.get((doc, t)))
    # A conflict in drift.lock settled for one side drops the other's bindings: its stamp still has them.
    named = [t for t in dict.fromkeys(t for s in order for t in s.bindings)
             if t not in base.bindings and ((doc, t) in lock or few and not ours)]
    bindings, mentions = {}, dict(base.mentions)
    for t in [*base.bindings, *named]:
        own = base.bindings.get(t)
        found = [own] if own else []
        for s in order:
            if not agrees(s, t):
                continue
            b = s.bindings[t]
            if own:  # the members this text names: as the other stamp knows them, else as stamped here
                b = replace(b, qualnames=own.qualnames, members={q: b.members.get(q, h) for q, h in own.members.items()})
            if b not in found:
                found.append(b)
        found = found or [next(s for s in order if t in s.bindings).bindings[t]]
        bindings[t] = max(found, key=lambda b: fits(t, b)) if len(found) > 1 else found[0]
        if not own:
            mentions[t] = next(s for s in order if t in s.bindings).mentions.get(t, [])
    odd = {t for t, b in bindings.items() if lock.get((doc, t)) != b.sig}
    if len(order) == 1:
        return base, odd
    bound = {raw for raws in mentions.values() for raw, _line in raws}
    speak = [base] if ours else order
    left = lambda f: sorted({raw for s in speak for raw in getattr(s, f)} - bound)  # noqa: E731
    whole = replace(base, bindings=bindings, mentions=mentions, **{f: left(f) for f in ("unresolved", "ambiguous", "dangling")})
    return (base if whole == base else whole), odd


def latest(note_stamps: list[Stamp]) -> Stamp | None:
    return note_stamps[-1] if note_stamps else None
