"""`asbuilt stamp`: derive anchors from a note's mentions, bind them with drift, record a stamp."""

from __future__ import annotations

import functools
import hashlib
import os
import sys
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

from . import astdiff, config, configkeys, drift_io, gitx, mentions as mn, names, stamps as st, symbols as sy, ts


class StampError(RuntimeError):
    pass


def _code_like(m: mn.Mention) -> bool:
    """A mention that reads as a Python identifier the author expected to exist in this codebase:
    snake_case with an underscore, or a call. Bare CamelCase is excluded — it is usually an external
    name (an SSH option, a library class) and produced noise in the first gate run."""
    t = m.text
    if m.call:
        return True
    if m.kind == mn.DOTTED:
        return "_" in t
    if m.kind == mn.NAME:
        return "_" in t and t.islower()
    return False


def _dangling(ms: list[mn.Mention], unresolved: set[str], previous: st.Stamp | None) -> list[str]:
    """Stale names: mentions that resolve to nothing now but either look like local Python identifiers
    or resolved in the note's previous stamp (the strongest signal: it existed, and doesn't)."""
    previously_resolved = {raw for raws in previous.mentions.values() for raw, _ in raws} if previous else set()
    out = set()
    for m in ms:
        if m.raw not in unresolved:
            continue
        if m.raw in previously_resolved or _code_like(m):
            out.add(m.raw)
    return sorted(out)


PATH_ANCHOR_MAX_LINES = 600  # the user's choice (D18) from TS Run 1's threshold curve


def path_anchor_mode(repo: str | Path, file_anchors: bool = False):
    """`path_anchors` from config: "file" (every named file binds whole: 0.1's rule), "default-export"
    (only a module's default export binds by path), or a line count (the default): a named TS/JS/Astro
    module of at most that many lines binds whole, a larger one only its default export."""
    mode = config.load(repo).get("path_anchors", PATH_ANCHOR_MAX_LINES)
    if file_anchors or config.load(repo).get("file_anchors"):
        return "file"
    return mode


def binds(r: sy.Resolution, c: sy.Symbol, file_anchors: bool = False, *, mode=PATH_ANCHOR_MAX_LINES,
          idx: sy.SymbolIndex | None = None, vault_rel: str | None = None) -> bool:
    """Whether stamping binds candidate `c` of resolution `r` (coverage counts the same thing).

    Bare module mentions (`server`) are noisy whole-file anchors and stay opt-in. Explicit paths to
    non-code files (`pyproject.toml`, `wrangler.jsonc`) are cheap and catch config claims. A path to a
    Python file binds nothing by itself (since run 1). A path to a TS/JS/Astro module binds its default
    export, and the whole file when the module is small (P29): on gravity-works, whole-file anchors on
    every named module cost 931 hand reconciliations in 338 commits, half of them from one 1,600-line
    hub. At a 600-line limit the gate asked 362 times instead of 931 and still flagged 5 of the 6 sampled
    misses that a default-export-only rule let through (TS Run 1; the limit is D18). Constants
    bind the file too (drift can't hash them) but carry their own member hash."""
    if r.status in (sy.UNRESOLVED, sy.AMBIGUOUS):
        return False
    if c.kind != sy.FILE or r.mention.symbol == "*":  # a symbol, a key, or a file asked for whole
        return True
    if r.mention.kind != mn.PATH:
        return file_anchors or mode == "file"
    if not sy.is_code(c.path):
        if vault_rel and c.path.startswith(vault_rel.rstrip("/") + "/"):
            return False  # another note: a link, not a claim about code
        return sy.binds_by_path(c.path)  # config, styles, scripts, docs: yes; media, lockfiles: never
    if file_anchors or mode == "file":
        return True
    if isinstance(mode, int) and ts.is_ts(c.path) and idx is not None:
        return idx.lines.get(c.path, mode + 1) <= mode
    return False


def bindable(r: sy.Resolution, file_anchors: bool = False, **kw) -> bool:
    """Whether one of the candidates would bind if the mention meant it alone. `kw` as in `binds`."""
    return any(binds(sy.Resolution(r.mention, sy.RESOLVED, (c,), r.rule), c, file_anchors, **kw) for c in r.candidates)


def _hashable(path: str) -> bool:
    return sy.is_code(path) or configkeys.keyed(path)


@dataclass
class StampResult:
    stamp: st.Stamp
    linked: int
    failed: list[str]
    unchanged: bool = False  # only_if_changed: the note's latest stamp already says this, so nothing was written
    ambiguous: list[sy.Resolution] = field(default_factory=list)  # names in several files: not bound (P43)
    news: list[sy.Resolution] = field(default_factory=list)  # those of them the note's last stamp didn't have
    lost: list[tuple[str, int, str]] = field(default_factory=list)  # (mention, line, why) bound until now, and still in the note
    turned: list[tuple[str, int, str, str]] = field(default_factory=list)  # (mention, line, the files it meant, the ones it means now)
    left: dict[str, list[str]] = field(default_factory=dict)  # words that are names of code written after the note: not bound by `rebind`


def find_note(repo: str | Path, vault_rel: str, arg: str) -> str:
    """The vault-relative path of the note `arg` names. Agents and people write a note's path from the
    vault, from the repository root (as git prints it) or from the current directory, with or without
    `.md`; all of them mean the same note."""
    root = Path(repo).resolve()
    vault = root / vault_rel
    for base in (vault, root, Path.cwd()):
        for name in (arg, arg + ".md"):
            p = Path(os.path.normpath(base / name))  # not resolve(): a note may be a link to another file
            if not p.is_relative_to(vault):  # the repository reached through a link (/var on macOS)
                p = p.parent.resolve() / p.name
            if p.suffix == ".md" and p.is_file() and p.is_relative_to(vault):
                return p.relative_to(vault).as_posix()
    raise StampError(f"no note called {arg!r} in {vault_rel}/")


def forget(repo: str | Path, vault_rel: str, note: str) -> None:
    """Drop a deleted (or renamed) note's stamps and bindings."""
    repo = Path(repo)
    doc = f"{vault_rel}/{note}" if vault_rel else note
    with st.writing(repo / vault_rel):
        for d, t in drift_io.lock(repo):
            if d == doc:
                drift_io.unlink(repo, d, t)
        st.forget(repo / vault_rel, note)


def renamed(repo: str | Path, vault_rel: str, old: str, new: str) -> None:
    """Give a renamed note its records under its new name. A rename vouches for nothing: stamped as a new
    note, one whose code had changed came out verified."""
    repo = Path(repo)
    vault = repo / vault_rel
    line = lambda note: f'doc = "{vault_rel}/{note}"\n'
    with st.writing(vault):
        lock = repo / "drift.lock"
        if lock.exists():
            lock.write_text(lock.read_text(encoding="utf-8").replace(line(old), line(new)), encoding="utf-8")
        st.rename(vault, old, new)


def compact(repo: str | Path, vault_rel: str) -> tuple[int, int]:
    """Drop superseded stamps, and the stamps and bindings of notes that are gone."""
    repo = Path(repo)
    whole(repo)
    vault, prefix = repo / vault_rel, f"{vault_rel}/"
    for note in sorted({d[len(prefix):] for d, _ in drift_io.lock(repo) if d.startswith(prefix)}):
        if not (vault / note).exists():
            for d, t in drift_io.lock(repo):
                if d == prefix + note:
                    drift_io.unlink(repo, d, t)
    from .check import Now
    out = st.compact(vault, drift_io.lock(repo), vault_rel, Now(repo))
    kept = st.load(vault)
    for d, t in drift_io.lock(repo):  # versions before 0.1.3 left bindings to code a note no longer names
        s = kept.latest(d[len(prefix):]) if d.startswith(prefix) else None
        if s and t not in s.bindings and s.note_hash == st.note_hash((repo / d).read_text(encoding="utf-8")):
            drift_io.unlink(repo, d, t)
    return out


def _says_the_same(a: st.Stamp, b: st.Stamp, *, to_the_letter: bool = False) -> bool:
    """`to_the_letter`: a hash of an older scheme doesn't say the same, though the code is what it was."""
    tag = (lambda h: h) if to_the_letter else astdiff.current_tag
    hashes = lambda b: replace(b, members={q: tag(h) for q, h in b.members.items()}, qualnames=sorted(b.qualnames))  # noqa: E731
    said_in = lambda s: {t: {tuple(x) for x in raws} for t, raws in s.mentions.items()}  # noqa: E731
    says = lambda s: (s.note_hash, {t: hashes(b) for t, b in s.bindings.items()}, said_in(s), s.unresolved, s.ambiguous, s.dangling)  # noqa: E731
    return says(a) == says(b)


def _previous(repo: Path, vault_rel: str, note: str, text_hash: str) -> st.Stamp | None:
    """What this note was last checked as: the newest stamp of this text, else the newest of all, and after a
    merge what the branches' stamps say together."""
    from .check import Now
    stamps = st.load(repo / vault_rel).for_note(note)
    if len(stamps) < 2:
        return st.latest(stamps)
    doc = f"{vault_rel}/{note}" if vault_rel else note
    return st.vouched(stamps, text_hash, drift_io.lock(repo), doc, Now(repo))[0]


def _refuse(previous: st.Stamp | None, current: str, verdict: str | None, reason: str) -> None:
    if verdict == st.ACK:
        if previous is None:
            raise StampError("--ack needs an earlier stamp")
        if previous.note_hash != current:
            raise StampError("note body changed since the last stamp: that is an update, not an ack")
        if not reason:
            raise StampError("--ack requires --reason")
    elif verdict in (None, st.UPDATE) and previous is not None and previous.note_hash == current and not previous.snapshot:
        raise StampError("note body unchanged since the last stamp: use --ack --reason to re-verify without edits")


def stamp(repo: str | Path, vault_rel: str, note: str, *, by: str, verdict: str | None = None,
          reason: str = "", file_anchors: bool = False, idx: sy.SymbolIndex | None = None,
          only_if_changed: bool = False, rules: bool = False, git_repo: str | Path | None = None) -> StampResult:
    """`rules`: bind by the current rules, even where the note's last stamp has it otherwise (`rebind`).
    `git_repo`: the repository, when `repo` is a copy of what is staged."""
    repo = Path(repo)
    text = (repo / vault_rel / note).read_text(encoding="utf-8")
    if not config.is_snapshot(repo, note, text):
        current = st.note_hash(text)
        _refuse(_previous(repo, vault_rel, note, current), current, verdict, reason)
        idx = idx or sy.index(repo, "WORKTREE")  # the slow part: before the lock, so parallel acks share it
    with st.writing(repo / vault_rel):
        return _stamp(repo, vault_rel, note, by, verdict, reason, file_anchors, idx, only_if_changed, rules, Path(git_repo or repo))


@dataclass
class Plan:
    """What a note's text binds, before drift has seen it."""
    quals: dict[str, list[str]]  # drift target → the names under it that the note mentions; "" is the whole file
    raws: dict[str, list[list]]  # drift target → [[mention, line], …]
    unresolved: list[str]
    ambiguous: list[sy.Resolution]  # names in several files that would bind if one of them were meant
    lost: list[tuple[str, int, str]]  # mentions that were bound, are still in the note, and bind nothing now; and why
    left: dict[str, list[str]]  # words that would bind, but only to code that was written after the note → what to write for that code
    dangling: list[str]
    carried: dict[str, st.Binding]  # target → what it was: its file doesn't parse now
    followed: dict[str, set[str]]  # mention → the files that the code it is bound to moved to, unchanged
    narrowed: set[str] = field(default_factory=set)  # words that were bound to newer code too, and now to the older alone

    @property
    def bound(self) -> set[str]:
        return {raw for raws in self.raws.values() for raw, _line in raws}


def vouch(repo: Path, vault_rel: str, note: str, *, by: str, reason: str, idx: sy.SymbolIndex, only_if_changed: bool = False,
          git_repo: Path | None = None) -> StampResult:
    """An ack, or the first stamp of this text: whoever says a note is right shouldn't have to know which."""
    text_hash = st.note_hash((repo / vault_rel / note).read_text(encoding="utf-8"))
    known = any(s.note_hash == text_hash for s in st.load(repo / vault_rel).for_note(note))
    return stamp(repo, vault_rel, note, by=by, verdict=st.ACK if known else None, reason=reason, idx=idx,
                 only_if_changed=only_if_changed, git_repo=git_repo)


def _names_code(m: mn.Mention) -> bool:
    """Whether a mention can only be about code. `result` and `status` are words as well: they bind when
    somebody writes the note, not when some later commit happens to define one."""
    return m.kind in (mn.PATH, mn.CAPS) or m.call or m.jsx or any(ch.isupper() or ch in "._" for ch in m.text)


def _still_there(raw: str, files: dict[str, set[str]], idx: sy.SymbolIndex) -> list[tuple[str, str]]:
    """The code that a mention by name was bound to and that is where it was: (file, full name). One that writes the
    path says itself where that is."""
    if any(m.kind == mn.PATH for m in mn.mentions(f"`{raw}`")):
        return []
    return [(f, q) for f in sorted(files) for q in sorted(files[f]) if q.rsplit(".", 1)[-1] in _last_names(raw) and idx.at(f, q)]


def _last_names(raw: str) -> set[str]:
    """`flush` of `flush()`, `Store.flush` and `store.py#Store.flush`."""
    return {(m.symbol or m.text).rsplit(".", 1)[-1] for m in mn.mentions(f"`{raw}`")}


def when_written(git_repo: Path, doc: str, text: str, words: set[str]) -> dict[str, dict[str, set[str]]] | None:
    """Word → the files that had it as a name when the note was last written → its names there in full (`Store.flush`).
    None if nothing says so: without the history to look in, or while an edit of the note isn't committed. That is
    written now."""
    out: dict[str, dict[str, set[str]]] = {w: defaultdict(set) for w in words}
    try:
        head = gitx.blob_at(git_repo, "HEAD", doc)
        if head is None or st.note_hash(head) != st.note_hash(text):
            return None
        written = gitx.run(git_repo, "rev-list", "-1", "HEAD", "--", doc).strip()
        hits = [h for h in gitx.grep(git_repo, "-w", "-F", *(x for w in sorted(words) for x in ("-e", w)), written) if _hashable(h.split(":", 1)[1])]
        for h, src in gitx.blobs(git_repo, hits).items():
            path = h.split(":", 1)[1]
            for q in _quals(path, src):
                if (w := q.rsplit(".", 1)[-1]) in words:
                    out[w][path].add(q)
    except gitx.GitError:
        return None
    return out


_QUALS: dict[tuple[str, str], set[str]] = {}


def _quals(path: str, src: str | None) -> set[str]:
    """`arrivals.quals`, once for each version of a file: the notes of a vault share most of their history."""
    from . import arrivals
    key = path, hashlib.sha256((src or "").encode("utf-8", "replace")).hexdigest()
    if key not in _QUALS:
        _QUALS[key] = arrivals.quals(path, src)
    return _QUALS[key]


class _AsWritten:
    """What a plain word (`check`, `flush`) in an unedited note means, for `rebind`. Until 0.5.1 the rules alone said so:
    `rebind` bound field names of a data format to variables in unrelated scripts, and took `flush` from `Store` when another
    module got a `flush`.

    A word that is bound to one place stays with it while that code is there. That goes for newer code too: somebody's ack may
    have followed the code there. Any other can't mean code that was written after
    the note, however few files define it. (Where some code that had the name then has gone, it may be what is elsewhere now,
    so nothing counts as written later. In "until `flush` is there" the word waits for just that.)"""

    def __init__(self, git_repo: Path, doc: str, text: str, idx: sy.SymbolIndex, before: dict[str, dict[str, set[str]]],
                 rs: list[sy.Resolution], awaited: Collection[str], could_bind: Callable[[sy.Resolution], bool]):
        self.repo, self.idx, self.before, self.hints = git_repo, idx, before, sy.module_hints(doc, text)
        self._there = functools.cache(self._now)
        rs = [r for r in rs if not _names_code(r.mention)]
        self.kept = {id(r.mention): own for r in rs if (own := self._keeps(r.mention)) and could_bind(own)}
        # A file's own name (`server`), or an alias that comes from it, is not a word in the code.
        self.words = {id(r.mention): r.mention.text for r in rs if id(r.mention) not in self.kept
                      and r.mention.raw not in awaited and could_bind(r) and all(c.name == r.mention.text for c in r.candidates)}
        self.then = when_written(git_repo, doc, text, {*self.words.values()}) if self.words else None
        self.newer: dict[int, sy.Resolution] = {}  # mention (by id) → what it would mean with the code that was written later
        self.narrowed: set[str] = set()  # mentions that were bound to such code too, and are bound to the older alone now

    def _now(self, path: str) -> set[str]:
        p = self.repo / path
        return _quals(path, p.read_text(encoding="utf-8", errors="replace")) if p.is_file() else set()

    def _still(self, names: dict[str, set[str]]) -> dict[str, set[str]]:
        return {f: here for f, qs in names.items() if (here := qs & self._there(f))}

    def _bound(self, m: mn.Mention) -> dict[str, set[str]]:
        """What it is bound to that is still there. (What a stamp has for a file is what all of the note's mentions mean there.)"""
        return self._still({f: {q for q in qs if q.rsplit(".", 1)[-1] == m.text} for f, qs in self.before.get(m.raw, {}).items() if f in self.idx.all_files})

    def _keeps(self, m: mn.Mention) -> sy.Resolution | None:
        if len(bound := self._bound(m)) == 1:
            return sy.exactly(m, self.idx, bound)
        # Else the name of a file, for all of it or for its default export, or an alias: what it can mean there, of what it was bound to.
        files = {f: qs for f, qs in self.before.get(m.raw, {}).items() if f in self.idx.all_files}
        own = sy.among(m, self.idx, files, self.hints) if not bound and len(files) == 1 else None
        return replace(own, rule=own.rule + sy.KEPT) if own and own.status != sy.UNRESOLVED else None

    def __call__(self, r: sy.Resolution) -> sy.Resolution:
        if own := self.kept.get(id(r.mention)):
            return own
        if self.then is None or id(r.mention) not in self.words:
            return r
        then = self.then[r.mention.text]
        still = self._still(then)
        if still != then or all(c.qualname in still.get(c.path, ()) for c in r.candidates):
            return r
        files = lambda x: {c.path for c in x.candidates}  # noqa: E731
        old = sy.among(r.mention, self.idx, still, self.hints)
        if r.mention.raw not in self.before:  # nobody said that it is about code: that newer code has the name too is no reason to think so
            if old.candidates and len(files(r)) > 1:
                return r  # as ambiguous as it was
            if len(files(old)) == 1:
                old = replace(old, status=sy.UNRESOLVED, candidates=())
        elif len(files(old)) == 1 and self._bound(r.mention).keys() - files(old):
            self.narrowed.add(r.mention.raw)
        self.newer[id(r.mention)] = r
        return old

GONE = ", because the code it named is gone. Correct the note if it still says so"
NEWER = ", because it was code written after the note that they were bound to. `asbuilt coverage` says what to write if a note means that code"
_BY_NAME = "Name the code the sentence is about, as `path/to/file#name`"


def _why_lost(repo: Path, raw: str, files: dict[str, set[str]], idx: sy.SymbolIndex, mode, newer: bool) -> str:
    """The end of "nothing checks `raw` any more": why a mention that was bound to code in `files` binds nothing now,
    and what to do about it. `newer`: only code that was written after the note has the name."""
    left_out = sy.left_out(repo)
    by_name = all(m.symbol != "*" and (m.symbol or m.kind != mn.PATH) for m in mn.mentions(f"`{raw}`"))
    here = [f for f in sorted(files) if (repo / f).is_file()]
    for f in here:
        why = left_out(f) or ("git doesn't track it" if f not in idx.all_files else "can't be parsed here" if sy.is_code(f) and f not in idx.files else "")
        if why:
            return f": {why}" + (f" ({f})" if by_name else "")
    if there := _still_there(raw, files, idx):
        return NEWER if newer else ": such a short name says too little by itself. Write it with its class, as `Class.name`" \
            if raw.isidentifier() and len(raw) < 8 and all("." in q for _, q in there) else f": the name alone no longer says that it is the one in {there[0][0]}. {_BY_NAME}"
    if by_name and "/" not in raw and any("" in files[f] for f in here):
        return f": a file's name alone no longer binds the file. Write its path, as `{here[0]}#*`"
    if by_name or not here:
        return GONE  # its file may be here, but the name in it isn't
    f = here[0]
    if f.endswith(".py"):
        return f": a path to a Python file binds nothing by itself. {_BY_NAME}"
    if ts.is_ts(f):
        return f": a path to a module{f' of over {mode} lines' if isinstance(mode, int) else ''} binds only its default export. {_BY_NAME}"
    return ": a path to such a file binds nothing"


def plan(repo: Path, doc: str, text: str, idx: sy.SymbolIndex, previous: st.Stamp | None, *, vault_rel: str | None = None,
         file_anchors: bool = False, ack: bool = False, rules: bool = False, git_repo: Path | None = None) -> Plan:
    """What `text` binds, given what the note bound before. A mention that meant code in one file still means
    that code: another file or function that has the name by now is not what it was about. In an `ack` the
    whole text is the one that was stamped, so whatever it bound stays bound where the code still is; a
    comment-only commit must not drop a binding because a rule changed. `rules`: bind by the rules alone."""
    from . import check as ck
    git_repo = git_repo or repo
    mode = path_anchor_mode(repo, file_anchors)
    ms = mn.mentions(text)
    awaited = mn.awaited(text)
    before = previous.meant() if previous else {}
    bindings = previous.bindings if previous else {}
    broken = functools.cache(lambda path: _hashable(path) and (src := idx.read(path)) is not None and not astdiff.parses(src, path=path))
    followed: dict[str, set[str]] = defaultdict(set)
    for t, b in bindings.items():
        path = t.split("#", 1)[0]
        gone = {q for q in b.members if not broken(path) and not idx.at(path, q) and not astdiff.member_hash(idx.read(path), q, path=path)}
        dests = {dest for top, dest in (ck.moves(git_repo, doc, t, b, lambda: idx).items() if gone else ())
                 if dest and any(q == top or q.startswith(top + ".") for q in gone)}
        for raw, _line in previous.mentions.get(t, []) if dests else ():
            followed[raw] |= dests
            before[raw].update({dest: set(b.qualnames) for dest in dests})
    whole = {(raw, t) for t, b in bindings.items() if "#" not in t and "" in b.qualnames
             for raw, _ in previous.mentions.get(t, [])} if ack else set()

    out = Plan(defaultdict(list), defaultdict(list), [], [], [], {}, [], {}, followed)
    unresolved: dict[str, mn.Mention] = {}
    was_text = None if ack or rules or previous is None else gitx.blob_at(git_repo, "HEAD", doc)
    could_bind = lambda r: bindable(r, file_anchors, mode=mode, idx=idx, vault_rel=vault_rel)  # noqa: E731
    rs = sy.resolve_note(doc, text, idx, ms, before, keep=sys.maxsize if ack else 0 if rules else 1, was_text=was_text)
    as_written = _AsWritten(git_repo, doc, text, idx, before, rs, awaited, could_bind) if rules and previous is not None else None
    if as_written:
        rs = sy.resolve_note(doc, text, idx, ms, before, weigh=as_written)
        out.narrowed = as_written.narrowed
    for r in rs:
        raw = r.mention.raw
        if as_written and (later := as_written.newer.get(id(r.mention))) and not could_bind(r):
            unresolved[raw] = r.mention
            out.left[raw] = sorted({f"{c.path}#{c.qualname}" for c in later.candidates})
        elif r.status == sy.UNRESOLVED:
            unresolved[raw] = r.mention
        elif ack and raw not in before and not _names_code(r.mention) and not (raw in awaited and ck.expired(r)):
            # A word, and code that came later has it: it waits as before, if it did.
            if raw in previous.unresolved:
                unresolved[raw] = r.mention
            elif raw in previous.ambiguous and r.status == sy.AMBIGUOUS:
                out.ambiguous.append(r)
        elif r.status == sy.AMBIGUOUS:
            if could_bind(r):
                out.ambiguous.append(r)
        else:
            for c in r.candidates:
                if not binds(r, c, file_anchors, mode=mode, idx=idx, vault_rel=vault_rel) and (raw, c.drift_target) not in whole:
                    continue
                t = c.drift_target
                # "" marks a whole-file anchor, so a symbol mentioned in the same file can't narrow it
                q = c.qualname if c.kind != sy.FILE else ""
                if q not in out.quals[t]:
                    out.quals[t].append(q)
                out.raws[t].append([raw, r.mention.line])
    for t, b in bindings.items():
        # A file that doesn't parse defines nothing: what was bound to it stays, as it was when it did.
        mine = [[m.raw, m.line] for m in ms if m.raw in unresolved and any(m.raw == r for r, _ in previous.mentions.get(t, []))]
        if (mine or t in out.quals) and broken(t.split("#", 1)[0]):
            out.quals[t] += [q for q in b.qualnames if mine and q not in out.quals[t]]
            out.raws[t] += mine
            out.carried[t] = b
    bound = out.bound
    out.unresolved = sorted(unresolved.keys() - bound)
    told = {r.mention.raw for r in out.ambiguous}
    first = {m.raw: m.line for m in reversed(ms)}
    for raw in sorted(raw for raw in before if raw in first and raw not in bound):
        if raw not in told:
            out.lost.append((raw, first[raw], _why_lost(repo, raw, before[raw], idx, mode, raw in out.left)))
        elif rules and len(before[raw]) == 1 and (there := _still_there(raw, before[raw], idx)):  # an ack keeps it, and a commit lists the ambiguous ones
            out.lost.append((raw, first[raw], ", because several files define that name now. If the note still means this one, write it so: "
                             + ", ".join(f"`{f}#{q}`" for f, q in there)))
    there = {*out.left} | {raw for raw, _, why in out.lost if why != GONE}
    out.dangling = _dangling(ms, set(out.unresolved) - there, previous)
    return out


def _stamp(repo: Path, vault_rel: str, note: str, by: str, verdict: str | None, reason: str, file_anchors: bool,
           idx: sy.SymbolIndex | None, only_if_changed: bool, rules: bool, git_repo: Path) -> StampResult:
    vault = repo / vault_rel
    doc = f"{vault_rel}/{note}" if vault_rel else note
    text = (vault / note).read_text(encoding="utf-8")
    current = st.note_hash(text)
    previous = _previous(repo, vault_rel, note, current)

    if verdict is None:
        verdict = st.INITIAL if previous is None else st.UPDATE
    if config.is_snapshot(repo, note, text):
        # Snapshot notes bind nothing: drop any bindings an earlier stamp made and record the fact.
        # Declaring a snapshot is always a valid re-stamp, so this precedes the update/ack rules.
        for (d, t), _sig in drift_io.lock(repo).items():
            if d == doc:
                try:
                    drift_io.unlink(repo, d, t)
                except drift_io.DriftError:
                    pass
        s = st.Stamp(note=note, note_hash=current, bindings={}, mentions={}, unresolved=[],
                     stamped=st.now_iso(), by=by, verdict=verdict, reason=reason or "snapshot", snapshot=True)
        st.put(vault, s)
        return StampResult(s, 0, [])
    _refuse(previous, current, verdict, reason)
    if previous is not None and previous.reason == st.FOUND and verdict == st.ACK and (rules or by in st.MECHANICAL):
        reason = st.FOUND  # still nobody has

    # A dated record binds nothing, so acking a note that was one binds it for the first time.
    ack = verdict == st.ACK and not rules and not (previous and previous.snapshot)
    p = plan(repo, doc, text, idx, previous, vault_rel=vault_rel, file_anchors=file_anchors, ack=ack, rules=rules, git_repo=git_repo)
    quals, raws = p.quals, p.raws
    sigs: dict[str, str] = {}
    failed: list[str] = []
    fallback: list[str] = []
    for target in sorted(quals.keys() | raws.keys()):
        try:
            sigs[target] = drift_io.link(repo, doc, target)
        except drift_io.DriftMissing:
            raise  # nothing can bind: never record a silently unbound stamp
        except drift_io.DriftError as e:
            path = target.split("#", 1)[0]
            if target in p.carried:
                sigs[target] = p.carried[target].sig  # which drift.lock still has
                continue
            if "#" in target and not path.endswith(".py") and "cannot compute fingerprint" in str(e):
                # drift can't fingerprint this symbol (JSX in a .js file, a declaration form it doesn't
                # parse): bind the file and let the member hashes carry the substance (P24's pattern).
                for q in quals.pop(target, []):
                    if q not in quals[path]:
                        quals[path].append(q)
                raws[path].extend(raws.pop(target, []))
                fallback.append(path)
                continue
            failed.append(f"{target}: {e}")
    for path in sorted(set(fallback) - sigs.keys()):
        try:
            sigs[path] = drift_io.link(repo, doc, path)
        except drift_io.DriftMissing:
            raise
        except drift_io.DriftError as e:
            failed.append(f"{path}: {e}")

    bindings: dict[str, st.Binding] = {}
    for target, sig in sorted(sigs.items()):
        deco = ""
        members: dict[str, str] = {}
        path = target.split("#", 1)[0]
        was = p.carried.get(target)
        if _hashable(path) and (repo / path).exists():
            src = (repo / path).read_text(encoding="utf-8", errors="replace")
            if "#" in target:
                deco = was.deco if was else astdiff.decorator_hash(src, target.split("#", 1)[1], path=path)
            for q in quals.get(target, []):
                if not q:
                    continue
                h = astdiff.member_hash(src, q, path=path) or (was and was.members.get(q))
                if h:
                    members[q] = h
        bindings[target] = st.Binding(sig=sig, deco=deco, qualnames=quals.get(target, []), members=members)

    # The lock holds what the note mentions now: drop bindings to code it no longer names (an edit
    # removed the mention, or a rule changed what binds). Orphans cost drift time and list the note
    # in `affected` for changes it doesn't depend on.
    for (d, t), _sig in drift_io.lock(repo).items():
        if d == doc and t not in bindings:
            try:
                drift_io.unlink(repo, d, t)
            except drift_io.DriftError:
                pass

    s = st.Stamp(note=note, note_hash=current, bindings=bindings, mentions={t: raws[t] for t in bindings},
                 unresolved=p.unresolved, stamped=st.now_iso(), by=by, verdict=verdict, reason=reason,
                 dangling=p.dangling, ambiguous=sorted({r.mention.raw for r in p.ambiguous}))
    first_look = previous is not None and previous.reason == st.FOUND != reason
    if only_if_changed and previous is not None and _says_the_same(previous, s, to_the_letter=rules) and not first_look:
        return StampResult(previous, len(bindings), failed, True, p.ambiguous, left=p.left)
    for old in st.former_names(vault, note):
        forget(repo, vault_rel, old)
    st.put(vault, s)
    told = set(previous.ambiguous) if previous else set()  # said once, when it was written; coverage keeps listing it
    return StampResult(s, len(bindings), failed, False, p.ambiguous, [r for r in p.ambiguous if r.mention.raw not in told], p.lost,
                       _turned(previous, s, p, idx), p.left)


def _turned(before: st.Stamp | None, now: st.Stamp, p: Plan, idx: sy.SymbolIndex) -> list[tuple[str, int, str, str]]:
    """Mentions that mean other code than they did, in another file or in the same one, though the code they meant is there:
    not those that followed it."""
    was, means = before.meant() if before else {}, now.meant()
    first = {raw: line for raws in now.mentions.values() for raw, line in reversed(raws)}
    out = []
    for raw in sorted(was.keys() & means.keys()):
        a, b = was[raw], means[raw]
        if not a.keys() & b.keys() or raw in p.narrowed:
            if not b.keys() & p.followed.get(raw, set()):
                out.append((raw, first[raw], *(", ".join(sorted(files)) for files in (a, b))))
        elif len(a) == len(b) == 1:
            path = next(iter(a))
            x, y = ({q for q in names[path] if q.rsplit(".", 1)[-1] in _last_names(raw)} for names in (a, b))
            y = y or b[path] - {""}  # an alias, which a stamp has by the name of what it stands for
            if y and not x & y and any(idx.at(path, q) for q in x):
                out.append((raw, first[raw], *(", ".join(f"{path}#{q}" for q in sorted(qs)) for qs in (x, y))))
    return out

def said(r: StampResult) -> list[str]:
    """What whoever makes or causes a stamp has to be told about it, as whole lines."""
    out = ambiguous_lines(r.stamp.note, r.news)
    out += [f"{r.stamp.note}: `{raw}` (line {line}) means the one in {now} from here on; it was bound to {was}. If that is wrong, write the "
            "path with it" for raw, line, was, now in r.turned]
    out += [f"{r.stamp.note}: nothing checks {those} any more{why}" for why, those in _dropped(r).items()]
    out += [f"{r.stamp.note}: drift could not bind {f}" for f in r.failed]
    return out


def _dropped(r: StampResult) -> dict[str, str]:
    """What nothing checks any more since this stamp: why → the mentions."""
    return {why: ", ".join(f"`{raw}` (line {line})" for raw, line, w in r.lost if w == why) for why in dict.fromkeys(w for *_, w in r.lost)}


def ambiguous_lines(note: str, ambiguous: list[sy.Resolution], limit: int = 8) -> list[str]:
    """What a commit says about names it could not tie to one file: each once, with what to write."""
    seen: dict[str, sy.Resolution] = {}
    for r in ambiguous:
        seen.setdefault(r.mention.raw, r)
    if not seen:
        return []
    out = [f"{note}: {len(seen)} name{'s are' if len(seen) > 1 else ' is'} defined in several files, so nothing "
           "checks them. Write the one you mean:" if len(seen) > 1 else
           f"{note}: a name is defined in several files, so nothing checks it. Write the one you mean:"]
    for raw, r in list(seen.items())[:limit]:
        ways = sorted({c.path + (f"#{c.qualname}" if c.qualname else "") for c in r.candidates})
        out.append(f"  line {r.mention.line} `{raw}`: " + ", ".join(f"`{w}`" for w in ways[:3])
                   + (f" or {len(ways) - 3} more" if len(ways) > 3 else ""))
    if len(seen) > limit:
        out.append(f"  and {len(seen) - limit} more (asbuilt coverage lists them)")
    return out


def whole(repo: str | Path) -> None:
    """Refuse a sparse checkout: a stamp made from these files would say that the code left out is gone, and `compact`
    would drop the stamps of the notes left out. The gate, `ack` and `verify` read git's index instead, which has it all."""
    if gitx.sparse(repo):
        raise StampError("this checkout is sparse, so notes and code that aren't here would be recorded as gone. Commits and "
                         "`asbuilt ack` work here; for this, run `git sparse-checkout disable` first")


def never_stamped(notes: list[str]) -> str:
    many = len(notes) > 1
    return (f"{len(notes)} note{'s were' if many else ' was'} committed without the gate, so nothing checks {'them' if many else 'it'} yet: "
            f"`asbuilt stamp --all` binds {'them' if many else 'it'}")


def unstamped(repo: str | Path, vault_rel: str) -> list[str]:
    """Committed notes that nothing was ever recorded for: they were there before asbuilt, or came in past the
    gate. A commit stamps the notes it adds or edits, so no commit gets to these, and until 0.5 an existing
    vault was checked only as far as people happened to edit it. A note with an edit in progress is left
    out: the commit that contains the edit stamps it."""
    repo = Path(repo)
    if not gitx.has_head(repo):
        return []
    prefix = f"{vault_rel}/"
    known = {*st.load(repo / vault_rel).notes(), *(d[len(prefix):] for d, _ in drift_io.lock(repo) if d.startswith(prefix))}
    editing = set(gitx.changed_files(repo))
    notes = [p[len(prefix):] for p in gitx.paths(repo, "ls-files", "--", prefix) if p.endswith(".md") and p not in editing]
    return sorted(n for n in notes if n not in known and not names.in_hidden(n) and (repo / vault_rel / n).is_file()
                  and not config.is_snapshot(repo, n, (repo / vault_rel / n).read_text(encoding="utf-8", errors="replace")))


def unchecked(repo: str | Path, vault_rel: str) -> list[str]:
    """Those of them with something in backticks. Prose that names nothing has nothing to check."""
    return [n for n in unstamped(repo, vault_rel)
            if mn.mentions((Path(repo) / vault_rel / n).read_text(encoding="utf-8", errors="replace"))]


def stamp_all(repo: str | Path, vault_rel: str, *, by: str = "human") -> list[StampResult]:
    """Bind every unstamped note to the code it names, as both are now. That says nothing about whether the note
    is right, and the stamp records so: from here on, a change to that code asks about it."""
    repo = Path(repo)
    notes = unstamped(repo, vault_rel)
    if not notes:
        return []
    whole(repo)
    idx = sy.index(repo, "WORKTREE")
    with st.writing(repo / vault_rel):
        return [stamp(repo, vault_rel, n, by=by, reason=st.FOUND, idx=idx) for n in notes]


class Rebound(NamedTuple):
    done: list[str]
    edited: list[str]  # since their stamp: left for the commit that contains the edit
    changed: list[str]  # code they name changed and nobody has looked: left for a person
    unchanged: int  # already bind what they would bind
    ambiguous: dict[str, int]  # note → names that several files define, so that nothing checks
    turned: list[str]  # what a mention means now, where that is other code than before
    left: dict[str, int]  # note → words that are names of code written after it, so they stay unbound
    lost: dict[str, list[str]]  # what nothing checks any more: why → the mentions, note by note
    failed: list[str]  # what drift could not bind


def rebind(repo: str | Path, vault_rel: str, *, reason: str, by: str = "human") -> Rebound:
    """Re-stamp every note whose text is what its latest stamp vouched for, under the current binding
    rules (an ack: the note is unchanged, only what it binds is). For upgrades that change resolution,
    e.g. 0.2's TypeScript symbols replacing whole-file anchors. A new stamp vouches for the code as it is
    now, so a note whose code changed since its stamp is not touched: until 0.2.3 an upgrade marked those
    as verified. A note that already binds what it would bind gets no new stamp (1,027 of one adopter's
    1,043 rebind stamps said nothing new), unless its hashes are of an older scheme, which can miss a second
    definition that a merge brings."""
    from . import affected as af, check as ck
    repo = Path(repo)
    vault = repo / vault_rel
    whole(repo)
    reports = {r.note: r for r in af.verify(repo, vault_rel)}
    if any(x.startswith(ck.CHECKER_ERROR) for r in reports.values() for x in r.reasons):
        raise StampError("drift could not check the notes, so nothing says which of them are up to date")
    idx = sy.index(repo, "WORKTREE")
    out = Rebound([], [], [], 0, {}, [], {}, {}, [])
    committed = st.committed(repo, vault_rel)
    for note in st.load(vault).notes():
        p = vault / note
        if not p.exists():
            continue
        text_hash = st.note_hash(p.read_text(encoding="utf-8"))
        latest = _previous(repo, vault_rel, note, text_hash)
        if latest is None or latest.snapshot:
            continue
        if any(x.startswith("parse-error") for x in reports[note].reasons):
            out.changed.append(note)  # a file that doesn't parse defines nothing, so its bindings would go
            continue
        if latest.note_hash != text_hash:
            out.edited.append(note)
            continue
        if reports[note].state in (ck.CHANGED, ck.BROKEN) and not ck.mechanically_benign(reports[note]):
            out.changed.append(note)
            continue
        # An ack that isn't committed yet has its reason only in the stamp that this one takes the place of.
        mine = latest.reason and all((s.stamped, s.by, s.reason) != (latest.stamped, latest.by, latest.reason) for s in committed.for_note(note))
        r = stamp(repo, vault_rel, note, by=latest.by if mine else by, verdict=st.ACK, reason=latest.reason if mine else reason, idx=idx,
                  only_if_changed=True, rules=True)
        if r.ambiguous:
            out.ambiguous[note] = len({x.mention.raw for x in r.ambiguous})
        if r.left:
            out.left[note] = len(r.left)
        if r.unchanged:
            out = out._replace(unchanged=out.unchanged + 1)
        else:
            out.done.append(note)
            out.turned.extend(f"{note}: `{raw}` (line {line}): {now}, was {was}" for raw, line, was, now in r.turned)
            out.failed.extend(f"{note}: {f}" for f in r.failed)
            for why, those in _dropped(r).items():
                out.lost.setdefault(why, []).append(f"{note}: {those}")
    return out
