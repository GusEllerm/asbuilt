"""`asbuilt stamp`: bind with drift what a note's text names (`planner`), and record a stamp.

What writes the records, and what has to be said about it. Whether a note still holds is `checker`'s question.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import astdiff, config, drift_io, gitx, langs, mentions as mn, stamps as st, symbols as sy
from .moves import CodeView
from .planner import Plan, plan
from .workspace import RecordStore


class StampError(RuntimeError):
    pass


@dataclass
class StampResult:
    stamp: st.Stamp
    linked: int
    failed: list[str]
    unchanged: bool = False  # only_if_changed: the note's latest stamp already says this, so nothing was written
    ambiguous: list[sy.Resolution] = field(default_factory=list)  # names in several files: not bound (P43)
    news: list[sy.Resolution] = field(default_factory=list)  # those of them the note's last stamp didn't have
    lost: list[tuple[str, int, str]] = field(default_factory=list)  # (mention, line, why) bound until now, and still in the note
    turned: list[tuple[str, int, str, str]] = field(default_factory=list)  # (mention, line, what it meant, what it means now): files, or names in one
    left: dict[str, list[str]] = field(default_factory=dict)  # words that are names of code written after the note: not bound by `rebind`
    unread: list[tuple[str, int, str]] = field(default_factory=list)  # (mention, line, its file, which doesn't parse): still as last checked

    def dropped(self) -> dict[str, str]:
        """What nothing checks any more since this stamp: why → the mentions."""
        return {why: ", ".join(f"`{raw}` (line {line})" for raw, line, w in self.lost if w == why) for why in dict.fromkeys(w for *_, w in self.lost)}


def find_note(repo: str | Path, vault_rel: str, arg: str) -> str:
    """The vault-relative path of the note `arg` names. Agents and people write a note's path from the
    vault, from the repository root (as git prints it) or from the current directory, with or without
    `.md`; all of them mean the same note."""
    root = Path(repo).resolve()
    vault = root / vault_rel
    for base in (vault, root, Path.cwd()):
        for name in (arg, arg + ".md"):
            p = Path(os.path.normpath(base / name))  # not resolve(): a note may be a link to another file
            if p.suffix != ".md" or not p.is_file():
                continue
            if note := config.inside(vault, p) or config.inside(vault, p.parent.resolve() / p.name):  # or through a link to a folder in it
                return gitx.spelled(repo, vault_rel, [note])[note]
    raise StampError(f"no note called {arg!r} in {vault_rel}/")


def compact(repo: str | Path, vault_rel: str) -> tuple[int, int]:
    """Drop superseded stamps, and the stamps and bindings of notes that are gone."""
    whole(repo)
    records = RecordStore.at(repo, vault_rel)
    return records.compact(CodeView(records.ws))


def _says_the_same(a: st.Stamp, b: st.Stamp) -> bool:
    def says(s: st.Stamp) -> tuple[object, ...]:
        said_in = {t: {tuple(x) for x in raws} for t, raws in s.mentions.items()}
        return s.note_hash, {t: replace(b, qualnames=sorted(b.qualnames)) for t, b in s.bindings.items()}, said_in, s.unresolved, s.ambiguous, s.dangling

    return says(a) == says(b)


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
          only_if_changed: bool = False, rules: bool = False, records: RecordStore | None = None, code: CodeView | None = None) -> StampResult:
    """`rules`: bind by the current rules, even where the note's last stamp has it otherwise (`rebind`).
    `records`, `code`: those of this tree, from whoever stamps more than one note or in a copy of what is staged."""
    records = records or RecordStore.at(repo, vault_rel)
    ws = records.ws
    code = code or CodeView(ws)
    text = st.read_note(ws.vault, note)
    if not ws.is_snapshot(note, text):
        current = st.note_hash(text)
        with records.writing():  # drift writes drift.lock in place: read while another command stamps, it can be half a file
            _refuse(records.previous(note, current, code), current, verdict, reason)
        idx = idx or sy.index_worktree(ws.files_root)  # the slow part: before the lock, so that others get theirs
    with records.all_or_nothing():
        return _stamp(records, code, note, by, verdict, reason, file_anchors, idx, only_if_changed, rules)


def vouch(records: RecordStore, note: str, *, by: str, reason: str, idx: sy.SymbolIndex, only_if_changed: bool = False,
          code: CodeView | None = None) -> StampResult:
    """An ack, or the first stamp of this text: whoever says a note is right shouldn't have to know which."""
    ws = records.ws
    text_hash = st.note_hash(st.read_note(ws.vault, note))
    known = any(s.note_hash == text_hash for s in records.stamps.for_note(note))
    return stamp(ws.files_root, ws.vault_rel, note, by=by, verdict=st.ACK if known else None, reason=reason, idx=idx,
                 only_if_changed=only_if_changed, records=records, code=code)


def _unbind(records: RecordStore, note: str, targets: list[str]) -> None:
    """A binding that drift can't drop stays. But a drift that wasn't there or didn't get to an answer stops the stamp, as when it binds."""
    for t in targets:
        try:
            records.unlink(note, t)
        except (drift_io.DriftMissing, drift_io.DriftStopped):
            raise
        except drift_io.DriftError:
            pass


def _asks_unparsed(target: str) -> bool:
    lang = langs.backend_for(target.split("#", 1)[0])
    return lang is not None and lang.unparseable_is_changed


def _stamp(records: RecordStore, code: CodeView, note: str, by: str, verdict: str | None, reason: str, file_anchors: bool,
           idx: sy.SymbolIndex | None, only_if_changed: bool, rules: bool) -> StampResult:
    ws = records.ws
    repo = ws.files_root
    text = st.read_note(ws.vault, note)
    current = st.note_hash(text)
    previous = records.previous(note, current, code)

    if verdict is None:
        verdict = st.INITIAL if previous is None else st.UPDATE
    if ws.is_snapshot(note, text):
        # Snapshot notes bind nothing: drop any bindings an earlier stamp made and record the fact.
        # Declaring a snapshot is always a valid re-stamp, so this precedes the update/ack rules.
        _unbind(records, note, records.targets(note))
        s = st.Stamp(note=note, note_hash=current, bindings={}, mentions={}, unresolved=[],
                     stamped=st.now_iso(), by=by, verdict=verdict, reason=reason or "snapshot", snapshot=True)
        records.put(s)
        return StampResult(s, 0, [])
    _refuse(previous, current, verdict, reason)
    if previous is not None and previous.reason == st.FOUND and verdict == st.ACK and (rules or by in st.MECHANICAL):
        reason = st.FOUND  # still nobody has

    # A dated record binds nothing, so acking a note that was one binds it for the first time.
    ack = verdict == st.ACK and not rules and not (previous and previous.snapshot)
    p = plan(ws, note, text, idx or sy.index_worktree(repo), previous, file_anchors=file_anchors, ack=ack, rules=rules, code=code)
    quals, raws = p.quals, p.raws
    # The bindings to a file that doesn't parse stay as they were, whoever stamps. drift has a fingerprint for many such files, and with
    # that the note would pass for checked against them. But the check asks about every change of a config file that doesn't parse, so a
    # person has to be able to answer for one as it is now. The keys in it that the note names stay as they were all the same.
    held = {t: b for t, b in p.carried.items() if not _asks_unparsed(t)}
    unread = [(raw, line, t.split("#", 1)[0]) for t in sorted(held) for raw, line in raws[t]]
    sigs = {t: b.sig for t, b in held.items()}
    failed: list[str] = []
    fallback: list[str] = []
    for target in sorted((quals.keys() | raws.keys()) - held.keys()):
        try:
            sigs[target] = records.link(note, target)
        except (drift_io.DriftMissing, drift_io.DriftStopped):
            raise  # it says nothing about this target: never record a stamp that is unbound because of that
        except drift_io.DriftError as e:
            path = target.split("#", 1)[0]
            if "#" in target and langs.whole_file(path) and "cannot compute fingerprint" in str(e):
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
            sigs[path] = records.link(note, path)
        except (drift_io.DriftMissing, drift_io.DriftStopped):
            raise
        except drift_io.DriftError as e:
            failed.append(f"{path}: {e}")

    bindings: dict[str, st.Binding] = {}
    for target, sig in sorted(sigs.items()):
        if target in held:
            bindings[target] = replace(held[target], qualnames=quals[target])  # an edit may name more of it
            continue
        deco = ""
        members: dict[str, str] = {}
        path = target.split("#", 1)[0]
        was = p.carried.get(target)
        if langs.backend_for(path) and (repo / path).exists():
            src = (repo / path).read_text(encoding="utf-8", errors="replace")
            if "#" in target:
                deco = astdiff.decorator_hash(src, target.split("#", 1)[1], path=path)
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
    _unbind(records, note, [t for t in records.targets(note) if t not in bindings])

    s = st.Stamp(note=note, note_hash=current, bindings=bindings, mentions={t: raws[t] for t in bindings},
                 unresolved=p.unresolved, stamped=st.now_iso(), by=by, verdict=verdict, reason=reason,
                 dangling=p.dangling, ambiguous=sorted({r.mention.raw for r in p.ambiguous}))
    first_look = previous is not None and previous.reason == st.FOUND != reason
    if only_if_changed and previous is not None and _says_the_same(previous, s) and not first_look:
        return StampResult(previous, len(bindings), failed, True, p.ambiguous, left=p.left, unread=unread)
    for old in records.former_names(note):
        records.forget(old)
    records.put(s)
    told = set(previous.ambiguous) if previous else set()  # said once, when it was written; coverage keeps listing it
    return StampResult(s, len(bindings), failed, False, p.ambiguous, [r for r in p.ambiguous if r.mention.raw not in told], p.lost,
                       _turned(previous, s, p), p.left, unread)


def _turned(before: st.Stamp | None, now: st.Stamp, p: Plan) -> list[tuple[str, int, str, str]]:
    """Mentions that mean other code than they did: in another file, other than by following it there, or in the same."""
    was, means = before.meant() if before else {}, now.meant()
    first = {raw: line for raws in now.mentions.values() for raw, line in reversed(raws)}
    return p.turned + [(raw, first[raw], ", ".join(sorted(was[raw])), ", ".join(sorted(means[raw]))) for raw in sorted(was.keys() & means.keys())
                       if not was[raw].keys() & means[raw].keys() and not means[raw].keys() & p.moved_to.get(raw, set())]


def said(r: StampResult) -> list[str]:
    """What whoever makes or causes a stamp has to be told about it, as whole lines."""
    out = ambiguous_lines(r.stamp.note, r.news)
    out += [f"{r.stamp.note}: `{raw}` (line {line}) means {'' if '`' in now else 'the one in '}{now} from here on; it was bound to {was}. If that is wrong, write the "
            "path with it" for raw, line, was, now in r.turned]
    out += [f"{r.stamp.note}: nothing checks {those} any more{why}" for why, those in r.dropped().items()]
    out += [f"{r.stamp.note}: drift could not bind {f}" for f in r.failed]
    return out


def unread_lines(r: StampResult) -> list[str]:
    """What a stamp doesn't say, for whoever asked for it. The gate and a bare `ack` say it of every note that they looked at."""
    names: dict[str, list[str]] = {}
    for raw, line, path in r.unread:
        names.setdefault(path, []).append(f"`{raw}` (line {line})")
    return [f"{r.stamp.note}: {path} can't be parsed, so this doesn't cover {', '.join(dict.fromkeys(those))}. That stays bound as it was "
            "last checked: put the file right, and the gate asks if it changed" for path, those in names.items()]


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


def unstamped(repo: str | Path, vault_rel: str, records: RecordStore | None = None) -> list[str]:
    """Committed notes that nothing was ever recorded for: they were there before asbuilt, or came in past the
    gate. A commit stamps the notes it adds or edits, so no commit gets to these, and until 0.5 an existing
    vault was checked only as far as people happened to edit it. A note with an edit in progress is left
    out: the commit that contains the edit stamps it."""
    if not gitx.has_head(repo):
        return []
    records = records or RecordStore.at(repo, vault_rel)
    ws, prefix = records.ws, f"{vault_rel}/"
    known = {*gitx.spelled(repo, vault_rel, {*records.stamps.notes(), *records.bound_notes()}).values()}
    editing = set(gitx.changed_files(repo))
    notes = [p[len(prefix):] for p in gitx.paths(repo, "ls-files", "--", prefix) if p.endswith(".md") and p not in editing]
    return sorted(n for n in notes if n not in known and not config.in_hidden(n) and (ws.vault / n).is_file()
                  and not ws.is_snapshot(n, (ws.vault / n).read_text(encoding="utf-8", errors="replace")))


def unchecked(repo: str | Path, vault_rel: str, records: RecordStore | None = None) -> list[str]:
    """Those of them with something in backticks. Prose that names nothing has nothing to check."""
    records = records or RecordStore.at(repo, vault_rel)
    return [n for n in unstamped(repo, vault_rel, records)
            if mn.mentions((records.ws.vault / n).read_text(encoding="utf-8", errors="replace"))]


def stamp_all(repo: str | Path, vault_rel: str, *, by: str = "human") -> list[StampResult]:
    """Bind every unstamped note to the code it names, as both are now. That says nothing about whether the note
    is right, and the stamp records so: from here on, a change to that code asks about it."""
    records = RecordStore.at(repo, vault_rel)
    with records.writing():  # from the list on: a note that another command stamps meanwhile would stop this one halfway
        notes = unstamped(repo, vault_rel, records)
        if not notes:
            return []
        whole(repo)
        records.one_name()
        idx, code = sy.index_worktree(repo), CodeView(records.ws)
        return [stamp(repo, vault_rel, n, by=by, reason=st.FOUND, idx=idx, records=records, code=code) for n in notes]
