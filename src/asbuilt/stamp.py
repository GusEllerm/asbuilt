"""`asbuilt stamp`: derive anchors from a note's mentions, bind them with drift, record a stamp."""

from __future__ import annotations

import functools
import os
from collections import defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

from . import astdiff, config, configkeys, drift_io, mentions as mn, stamps as st, symbols as sy, ts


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


def _hashable(path: str) -> bool:
    return sy.is_code(path) or configkeys.keyed(path)


@dataclass
class StampResult:
    stamp: st.Stamp
    linked: int
    failed: list[str]
    unchanged: bool = False  # only_if_changed: the note's latest stamp already says this, so nothing was written
    ambiguous: list[sy.Resolution] = field(default_factory=list)  # names in several files: not bound (P43)
    news: list[sy.Resolution] = field(default_factory=list)  # those of them the note's last stamp didn't leave unbound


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
        s = st.load(vault).latest(old)
        st.forget(vault, old)
        st.put(vault, replace(s, note=new))


def compact(repo: str | Path, vault_rel: str) -> tuple[int, int]:
    """Drop superseded stamps, and the stamps and bindings of notes that are gone."""
    repo = Path(repo)
    vault, prefix = repo / vault_rel, f"{vault_rel}/"
    for note in sorted({d[len(prefix):] for d, _ in drift_io.lock(repo) if d.startswith(prefix)}):
        if not (vault / note).exists():
            for d, t in drift_io.lock(repo):
                if d == prefix + note:
                    drift_io.unlink(repo, d, t)
    from .check import _fits
    out = st.compact(vault, drift_io.lock(repo), vault_rel, functools.partial(_fits, repo))
    kept = st.load(vault)
    for d, t in drift_io.lock(repo):  # versions before 0.1.3 left bindings to code a note no longer names
        if d.startswith(prefix) and (s := kept.latest(d[len(prefix):])) and t not in s.bindings:
            drift_io.unlink(repo, d, t)
    return out


def _says_the_same(a: st.Stamp, b: st.Stamp) -> bool:
    return (a.note_hash, a.bindings, a.mentions, a.unresolved, a.dangling) == \
           (b.note_hash, b.bindings, b.mentions, b.unresolved, b.dangling)


def _previous(vault: Path, note: str, text_hash: str) -> st.Stamp | None:
    """The newest stamp of this text, else the newest of all: after a merge the newer one may be the other
    branch's, of the note as it was."""
    stamps = st.load(vault).for_note(note)
    return st.latest([s for s in stamps if s.note_hash == text_hash]) or st.latest(stamps)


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
          only_if_changed: bool = False) -> StampResult:
    repo = Path(repo)
    text = (repo / vault_rel / note).read_text(encoding="utf-8")
    if not config.is_snapshot(repo, note, text):
        current = st.note_hash(text)
        _refuse(_previous(repo / vault_rel, note, current), current, verdict, reason)
        idx = idx or sy.index(repo, "WORKTREE")  # the slow part: before the lock, so parallel acks share it
    with st.writing(repo / vault_rel):
        return _stamp(repo, vault_rel, note, by, verdict, reason, file_anchors, idx, only_if_changed)


def _stamp(repo: Path, vault_rel: str, note: str, by: str, verdict: str | None, reason: str, file_anchors: bool,
           idx: sy.SymbolIndex | None, only_if_changed: bool) -> StampResult:
    vault = repo / vault_rel
    doc = f"{vault_rel}/{note}" if vault_rel else note
    text = (vault / note).read_text(encoding="utf-8")
    current = st.note_hash(text)
    previous = _previous(vault, note, current)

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

    mode = path_anchor_mode(repo, file_anchors)
    ms = mn.mentions(text)
    resolutions = sy.resolve_note(doc, text, idx, ms, previous.meant() if previous else None)

    # drift target → qualnames mentioned under it, and the raw mentions with lines
    quals: dict[str, list[str]] = defaultdict(list)
    raws: dict[str, list[list]] = defaultdict(list)
    unresolved: list[str] = []
    ambiguous = [r for r in resolutions if r.status == sy.AMBIGUOUS]
    for r in resolutions:
        if r.status in (sy.UNRESOLVED, sy.AMBIGUOUS):
            unresolved.append(r.mention.raw)
            continue
        for c in r.candidates:
            if not binds(r, c, file_anchors, mode=mode, idx=idx, vault_rel=vault_rel):
                continue
            t = c.drift_target
            # "" marks a whole-file anchor, so a symbol mentioned in the same file can't narrow it
            q = c.qualname if c.kind != sy.FILE else ""
            if q not in quals[t]:
                quals[t].append(q)
            raws[t].append([r.mention.raw, r.mention.line])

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
        if _hashable(path) and (repo / path).exists():
            src = (repo / path).read_text(encoding="utf-8", errors="replace")
            if "#" in target:
                deco = astdiff.decorator_hash(src, target.split("#", 1)[1], path=path)
            for q in quals.get(target, []):
                if not q:
                    continue
                h = astdiff.member_hash(src, q, path=path)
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

    unresolved_set = set(unresolved)
    s = st.Stamp(note=note, note_hash=current, bindings=bindings,
                 mentions={t: raws[t] for t in bindings}, unresolved=sorted(unresolved_set),
                 stamped=st.now_iso(), by=by, verdict=verdict, reason=reason,
                 dangling=_dangling(ms, unresolved_set - {r.mention.raw for r in ambiguous}, previous))
    if only_if_changed and previous is not None and _says_the_same(previous, s):
        return StampResult(previous, len(bindings), failed, True, ambiguous)
    st.put(vault, s)
    told = set(previous.unresolved) if previous else set()  # said once, when it was written; coverage keeps listing it
    return StampResult(s, len(bindings), failed, False, ambiguous, [r for r in ambiguous if r.mention.raw not in told])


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


class Rebound(NamedTuple):
    done: list[str]
    edited: list[str]  # since their stamp: left for the commit that contains the edit
    changed: list[str]  # code they name changed and nobody has looked: left for a person
    unchanged: int  # already bind what they would bind
    ambiguous: dict[str, int]  # note → names that several files define, so that nothing checks


def rebind(repo: str | Path, vault_rel: str, *, reason: str, by: str = "human") -> Rebound:
    """Re-stamp every note whose text is what its latest stamp vouched for, under the current binding
    rules (an ack: the note is unchanged, only what it binds is). For upgrades that change resolution,
    e.g. 0.2's TypeScript symbols replacing whole-file anchors. A new stamp vouches for the code as it is
    now, so a note whose code changed since its stamp is not touched: until 0.2.3 an upgrade marked those
    as verified. A note that already binds what it would bind gets no new stamp (1,027 of one adopter's
    1,043 rebind stamps said nothing new)."""
    from . import affected as af, check as ck
    repo = Path(repo)
    vault = repo / vault_rel
    reports = {r.note: r for r in af.verify(repo, vault_rel)}
    if any(x.startswith(ck.CHECKER_ERROR) for r in reports.values() for x in r.reasons):
        raise StampError("drift could not check the notes, so nothing says which of them are up to date")
    idx = sy.index(repo, "WORKTREE")
    out = Rebound([], [], [], 0, {})
    for note in st.load(vault).notes():
        p = vault / note
        if not p.exists():
            continue
        text_hash = st.note_hash(p.read_text(encoding="utf-8"))
        latest = _previous(vault, note, text_hash)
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
        r = stamp(repo, vault_rel, note, by=by, verdict=st.ACK, reason=reason, idx=idx, only_if_changed=True)
        if r.ambiguous:
            out.ambiguous[note] = len({x.mention.raw for x in r.ambiguous})
        if r.unchanged:
            out = out._replace(unchanged=out.unchanged + 1)
        else:
            out.done.append(note)
    return out
