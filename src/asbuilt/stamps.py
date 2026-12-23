"""Stamps: the record that a note was verified against specific fingerprints.

The file holds the stamps still in use, normally one per note; a new stamp takes the place of the note's
earlier ones, which stay in git history. (Until 0.2.3 it was append-only: one adopter's reached 50 MB in
eight weeks, of which the latest stamps were 1%, and GitHub refuses files over 100 MB.) Order in the file
means nothing, because a union merge can put an old line after a newer one: `stamped` decides.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path

from . import names
from .mentions import frontmatter_end

INITIAL, UPDATE, ACK = "initial", "update", "ack"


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

    def to_json(self) -> str:
        """Stamp format v2. Every fingerprint carries a type tag (`drift:`, `ast:`) and members are
        stored as [qualname, fingerprint] pairs, never as a `"name": "<hex>"` mapping: a documented
        function called `get_access_token` next to a bare hex value reads to secret scanners as an
        access token (GitGuardian flagged exactly that on a user's repo, 2026-09-28)."""
        d = asdict(self)
        d["bindings"] = {t: _binding_out(b) for t, b in self.bindings.items()}
        return json.dumps({"v": 2, **d}, separators=(",", ":"))

    @classmethod
    def from_json(cls, line: str) -> "Stamp":
        d = json.loads(line)
        d.pop("v", None)  # v1 lines have no version; both formats read the same way
        d["bindings"] = {k: _binding_in(v) for k, v in d["bindings"].items()}
        return cls(**d)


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


_NOTE_FIELD = re.compile(rb'^\{(?:"v":\d+,)?"note":("(?:[^"\\]|\\.)*")')


def _note_of(line: bytes) -> str:
    """The note a line is about, without parsing the rest of it."""
    m = _NOTE_FIELD.match(line)
    return json.loads(m.group(1)) if m else json.loads(line)["note"]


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

    def notes(self) -> list[str]:
        return sorted(self._lines)

    def for_note(self, note: str) -> list[Stamp]:
        if note not in self._parsed:
            stamps = [Stamp.from_json(l) for l in self._lines.get(note, ())]
            self._parsed[note] = sorted(stamps, key=lambda s: s.stamped)  # stable: a tie keeps file order
        return self._parsed[note]

    def latest(self, note: str) -> Stamp | None:
        return latest(self.for_note(note))

    def __iter__(self):
        return (s for n in self.notes() for s in self.for_note(n))


def load(vault: str | Path) -> Stamps:
    return Stamps(_lines(stamps_path(vault)))


def _write(p: Path, lines: list[bytes]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    # A blank line between stamps: git then merges two branches that stamped neighbouring notes without a
    # conflict, on GitHub too, where a pull request ignores `merge=union`.
    tmp.write_bytes(b"\n".join(l + b"\n" for l in lines))
    os.replace(tmp, p)  # an interrupted write must not leave half a file


def put(vault: str | Path, stamp: Stamp) -> None:
    """Record `stamp` in place of the note's earlier ones. Other notes' lines keep their place, and a new
    note goes in note order rather than at the end, so branches that stamp different notes rarely touch
    the same lines."""
    p = stamps_path(vault)
    lines = _lines(p)
    notes = [_note_of(l) for l in lines]
    at = next((i for i, n in enumerate(notes) if n == stamp.note), None)
    if at is None:
        at = next((i for i, n in enumerate(notes) if n > stamp.note), len(lines))
    new = stamp.to_json().encode()
    _write(p, [l for l, n in zip(lines[:at], notes) if n != stamp.note] + [new]
           + [l for l, n in zip(lines[at:], notes[at:]) if n != stamp.note])


def forget(vault: str | Path, note: str) -> None:
    """Drop a deleted note's stamps."""
    p = stamps_path(vault)
    lines = _lines(p)
    kept = [l for l in lines if _note_of(l) != note]
    if len(kept) != len(lines):
        _write(p, kept)


def compact(vault: str | Path, lock: dict[tuple[str, str], str], vault_rel: str) -> tuple[int, int]:
    """Keep each existing note's latest stamp, and the one drift.lock matches if that is another (after a
    merge); drop the rest. Returns (stamps before, stamps kept)."""
    vault = Path(vault)
    all_stamps = load(vault)
    before = sum(len(v) for v in all_stamps._lines.values())
    out: list[bytes] = []
    for note in all_stamps.notes():
        f = vault / note
        if not f.exists():
            continue
        stamps = all_stamps.for_note(note)
        current = matching(stamps, note_hash(f.read_text(encoding="utf-8")), lock, f"{vault_rel}/{note}" if vault_rel else note)
        keep = [stamps[-1]] if current is None or current is stamps[-1] else [current, stamps[-1]]
        out += [s.to_json().encode() for s in keep]
    if before:
        _write(stamps_path(vault), out)
    return before, len(out)


def for_note(all_stamps: "Stamps | list[Stamp]", note: str) -> list[Stamp]:
    if isinstance(all_stamps, Stamps):
        return all_stamps.for_note(note)
    return [s for s in all_stamps if s.note == note]


def matching(note_stamps: list[Stamp], current_hash: str, lock: dict[tuple[str, str], str], doc: str) -> Stamp | None:
    """Newest stamp whose note_hash matches and whose bindings are all in drift.lock with the same sig."""
    for s in reversed(note_stamps):
        if s.note_hash != current_hash:
            continue
        if all(lock.get((doc, t)) == b.sig for t, b in s.bindings.items()):
            return s
    return None


def latest(note_stamps: list[Stamp]) -> Stamp | None:
    return note_stamps[-1] if note_stamps else None
