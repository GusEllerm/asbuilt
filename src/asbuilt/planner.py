"""What a note's text binds, worked out from the files as they are, before anything is recorded.

`stamp` writes down what comes of it; `checker`, `arrivals` and `coverage` only want to know. Reads only.
"""

from __future__ import annotations

import functools
import sys
from collections import defaultdict
from collections.abc import Set
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from . import astdiff, gitx, langs, mentions as mn, stamps as st, symbols as sy
from .moves import CodeView, moves
from .workspace import Workspace


@dataclass
class Plan:
    """What a note's text binds, before drift has seen it."""
    quals: dict[str, list[str]]  # drift target → the names under it that the note mentions; "" is the whole file
    raws: dict[str, list[list[Any]]]  # drift target → [[mention, line], …]
    unresolved: list[str]
    ambiguous: list[sy.Resolution]  # names in several files that would bind if one of them were meant
    lost: list[tuple[str, int, str]]  # mentions that were bound, are still in the note, and bind nothing now; and why
    left: dict[str, list[str]]  # words that would bind, but only to code that was written after the note → what to write for that code
    dangling: list[str]
    carried: dict[str, st.Binding]  # target → what it was: its file doesn't parse now
    moved_to: dict[str, set[str]]  # mention → the files that the code it is bound to moved to, unchanged
    turned: list[tuple[str, int, str, str]]  # as in `StampResult`, for names that mean other code in the same file

    @property
    def bound(self) -> set[str]:
        return {raw for raws in self.raws.values() for raw, _line in raws}


def plan(ws: Workspace, note: str, text: str, idx: sy.SymbolIndex, previous: st.Stamp | None, *, file_anchors: bool = False,
         ack: bool = False, unseen: bool = False, rules: bool = False, code: CodeView | None = None) -> Plan:
    """What `text` binds, given what the note bound before. A mention that meant code in one file still means
    that code: another file or function that has the name by now is not what it was about. In an `ack` the
    whole text is the one that was stamped, so whatever it bound stays bound where the code still is; a
    comment-only commit must not drop a binding because a rule changed. `unseen`: an ack that nobody made who has
    read the note, so a name whose file can't be read stays bound to that. `rules`: bind by the rules alone.
    `code`: from whoever plans more than one note."""
    code = code or CodeView(ws)
    repo, git_repo, vault_rel, doc = ws.files_root, ws.git_root, ws.vault_rel, ws.doc(note)
    mode = "file" if file_anchors else ws.config.path_anchors
    ms = mn.mentions(text)
    awaited = mn.awaited(text)
    before = previous.meant() if previous else {}
    bindings = {t: b for t, b in previous.bindings.items() if not previous.strayed(t)} if previous else {}
    mentioned = previous.mentions if previous else {}

    @functools.cache
    def broken(path: str) -> bool:
        return langs.backend_for(path) is not None and (src := idx.read(path)) is not None and not astdiff.parses(src, path=path)

    moved_to: dict[str, set[str]] = defaultdict(set)
    for t, b in bindings.items():
        path = t.split("#", 1)[0]
        gone = {q for q in b.members if not broken(path) and not idx.at(path, q) and not astdiff.member_hash(idx.read(path), q, path=path)}
        dests = {dest for top, dest in (moves(code, doc, t, b, lambda: idx).items() if gone else ())
                 if dest and any(q == top or q.startswith(top + ".") for q in gone)}
        for raw, _line in mentioned.get(t, []) if dests else ():
            moved_to[raw] |= dests
            before[raw].update({dest: set(b.qualnames) for dest in dests})
    whole = {(raw, t) for t, b in bindings.items() if "#" not in t and "" in b.qualnames
             for raw, _ in mentioned.get(t, [])} if ack else set()

    # Mentions of code in a file that can't be read now. That another file has the name says nothing.
    unread = {raw for raw, files in before.items() if any(map(broken, files))} if unseen else set()

    out = Plan(defaultdict(list), defaultdict(list), [], [], [], {}, [], {}, moved_to, [])
    means: dict[tuple[str, str], set[str]] = defaultdict(set)  # (mention of a name, file) → what it is there
    unresolved: dict[str, mn.Mention] = {}
    was_text = None if ack or rules or previous is None else gitx.blob_at(git_repo, "HEAD", doc)

    def could_bind(r: sy.Resolution) -> bool:
        return sy.bindable(r, file_anchors, mode=mode, idx=idx, vault_rel=vault_rel)

    files = file_anchors or mode == "file"
    rs = sy.resolve_note(doc, text, idx, ms, before, keep=sys.maxsize if ack else 1, files=files, was_text=was_text)
    as_written = _AsWritten(git_repo, doc, text, idx, [r for r in rs if not sy.names_code(r.mention) and could_bind(r)
                                                       and r.mention.raw not in {*before, *awaited}]) if rules and previous is not None else None
    if as_written:
        rs = sy.resolve_note(doc, text, idx, ms, before, keep=1, files=files, weigh=as_written)
    for r in rs:
        raw = r.mention.raw
        if as_written and (later := as_written.newer.get(id(r.mention))) and not could_bind(r):
            unresolved[raw] = r.mention
            out.left[raw] = sorted({f"{c.path}#{c.qualname}" for c in later.candidates})
        elif r.status == sy.UNRESOLVED or raw in unread and not {c.path for c in r.candidates} <= before[raw].keys():
            unresolved[raw] = r.mention
        elif ack and previous and raw not in before and not sy.names_code(r.mention) and not (raw in awaited and sy.expired(r)):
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
                if not sy.binds(r, c, file_anchors, mode=mode, idx=idx, vault_rel=vault_rel) and (raw, c.drift_target) not in whole:
                    continue
                t = c.drift_target
                # "" marks a whole-file anchor, so a symbol mentioned in the same file can't narrow it
                q = c.qualname if c.kind != langs.FILE else ""
                if q not in out.quals[t]:
                    out.quals[t].append(q)
                out.raws[t].append([raw, r.mention.line])
                if r.mention.kind != mn.PATH:  # a path means the file, whatever that exports
                    means[raw, c.path].add(q)
    for t, b in bindings.items():
        # A file that doesn't parse defines nothing: what was bound to it stays, as it was when it did.
        mine = [[m.raw, m.line] for m in ms if m.raw in {*unresolved, *unread} and any(m.raw == r for r, _ in mentioned.get(t, []))]
        if (mine or t in out.quals) and broken(t.split("#", 1)[0]):
            out.quals[t] += [q for q in b.qualnames if mine and q not in out.quals[t]]
            out.raws[t] += [x for x in mine if x not in out.raws[t]]
            out.carried[t] = b
    bound = out.bound
    out.unresolved = sorted(unresolved.keys() - bound)
    told = {r.mention.raw for r in out.ambiguous}
    first = {m.raw: m for m in reversed(ms)}
    was, hints = previous.meant() if previous else {}, sy.module_hints(doc, text)  # not where its code moved to since
    out.lost = [(raw, first[raw].line, _why_lost(repo, first[raw], was.get(raw, before[raw]), idx, mode, hints, rules)) for raw in sorted(before)
                if raw in first and raw not in bound | told]
    out.turned = _turned_inside(was, means, first, idx)
    there = {*out.left} | {raw for raw, _, why in out.lost if why != GONE}
    out.dangling = _dangling(ms, set(out.unresolved) - there, previous)
    return out


def _dangling(ms: list[mn.Mention], unresolved: set[str], previous: st.Stamp | None) -> list[str]:
    """Stale names: mentions that resolve to nothing now but either look like local Python identifiers
    or resolved in the note's previous stamp (the strongest signal: it existed, and doesn't)."""
    previously_resolved = previous.meant().keys() if previous else set()
    out = set()
    for m in ms:
        if m.raw not in unresolved:
            continue
        if m.raw in previously_resolved or sy.code_like(m):
            out.add(m.raw)
    return sorted(out)


GONE = ", because the code it named is gone. Correct the note if it still says so"
_BY_NAME = "Name the code the sentence is about, as `path/to/file#name`"


def _why_lost(repo: Path, m: mn.Mention, files: dict[str, set[str]], idx: sy.SymbolIndex, mode: str | int, hints: list[str], rules: bool) -> str:
    """The end of "nothing checks `m` any more": why a mention that was bound to these names in these files binds nothing
    now, and what to do about it."""
    left_out = sy.left_out(repo)
    by_name = m.symbol != "*" and (m.symbol or m.kind != mn.PATH)
    here = [f for f in sorted(files) if (repo / f).is_file()]
    for f in here:
        if m.symbol and f in idx.all_files and langs.keyed(f):
            continue  # a key that is written with its file is found in any that isn't ignored
        why = left_out(f) or ("git doesn't track it" if f not in idx.all_files else "can't be parsed here" if langs.is_code(f) and f not in idx.files else "")
        if why:
            return f": {why}" + (f" ({f})" if by_name else "")
    if not here:
        return GONE
    if m.kind == mn.PATH and not (here := [f for f in here if f in idx.files_matching(m.text, whole=not by_name)]):
        return ": the path doesn't lead there any more. Write it from the root of the repository"
    if by_name:
        means = sy.among(m, idx, {f: files[f] for f in here}, hints)
        if means.rule.startswith("name:member:weak"):
            return ": such a short name says too little by itself. Write it with its class, as `Class.name`"
        # An edit or an ack may be about a name that is gone, unless it was the file that was bound.
        if (rules or any(files[f] == {""} for f in here)) and means.candidates and all(c.kind == langs.FILE for c in means.candidates):
            return f": by itself it is only the name of a file ({here[0]}), which binds nothing. {_BY_NAME}"
        return GONE  # its file is here, but the name in it isn't
    f = here[0]
    if f.endswith(".py"):
        return f": a path to a Python file binds nothing by itself. {_BY_NAME}"
    if langs.linking(f):
        return f": a path to a module{f' of over {mode} lines' if isinstance(mode, int) else ''} binds only its default export. {_BY_NAME}"
    return ": a path to such a file binds nothing"


def _turned_inside(was: dict[str, dict[str, set[str]]], means: dict[tuple[str, str], set[str]], first: dict[str, mn.Mention],
                   idx: sy.SymbolIndex) -> list[tuple[str, int, str, str]]:
    """Mentions that mean other code in the same file than they did. Members of a class that only has another name now
    are not said: that is what the note was asked about."""
    def last(name: str) -> str:
        return name.rsplit(".", 1)[-1]

    def of_class(f: str, q: str) -> bool:
        return "." in q and not idx.at(f, q.rsplit(".", 1)[0])

    def said(names: set[str]) -> str:
        return ", ".join(f"`{q}`" if q else "the whole file" for q in sorted(names))

    out = []
    for (raw, f), now in sorted(means.items()):
        old = was.get(raw, {}).get(f, set())
        if not old or old & now:
            continue
        named = {q for q in old if last(q) == last(first[raw].text)} or old
        if first[raw].text == f.rsplit("/", 1)[-1].split(".", 1)[0]:  # the file's own name can have meant its default export
            named |= {q for q in old if "." not in q}
        if all(of_class(f, q) for q in named) and all("." in q for q in now):
            continue
        # A stamp may hold all that the note names in a file together. Which of several things this name meant, nothing says.
        several = "another name there" + (", or to the whole file" if "" in old else "")
        out.append((raw, first[raw].line, said(old) if len(old) == 1 else several,
                    f"{said(now)} in {f}" if now != {""} else f"`{f}` as a whole"))
    return out


def when_written(git_repo: Path, doc: str, text: str, words: set[str]) -> dict[str, dict[str, set[str]]] | None:
    """Word → the files that had it as a name when the note was last written → its names there in full (`Store.flush`).
    None if nothing says so: without the history to look in, or while an edit of the note isn't committed. That is
    written now."""
    out: dict[str, dict[str, set[str]]] = {w: defaultdict(set) for w in words}
    try:
        head = gitx.blob_at(git_repo, "HEAD", doc)
        if head is None or st.note_hash(head) != st.note_hash(text):
            return None
        written = gitx.last_written(git_repo, doc)
        hits = [h for h in gitx.grep(git_repo, "-w", "-F", *(x for w in sorted(words) for x in ("-e", w)), written) if langs.backend_for(h.split(":", 1)[1])]
        for h, src in gitx.blobs(git_repo, hits).items():
            path = h.split(":", 1)[1]
            for q in sy.quals(path, src):
                if (w := q.rsplit(".", 1)[-1]) in words:
                    out[w][path].add(q)
    except gitx.GitError:
        return None
    return out


class _AsWritten:
    """For `rebind`: whether a plain word (`check`, `flush`) that is bound to nothing, in an unedited note, can mean the code
    that has that name now. Not where that was written after the note. (Until 0.5.1 `rebind` bound field names of a data format
    to variables in unrelated scripts, written later.) Where some code that had the name then has gone, it may be what is
    elsewhere now, so nothing counts as written later."""

    def __init__(self, git_repo: Path, doc: str, text: str, idx: sy.SymbolIndex, rs: list[sy.Resolution]):
        self.idx, self.hints = idx, sy.module_hints(doc, text)
        # The bare name of a file is no word in the code.
        self.words = {id(r.mention): r.mention.text for r in rs if all(c.kind != langs.FILE for c in r.candidates)}
        self.then = when_written(git_repo, doc, text, {*self.words.values()}) if self.words else None
        self.newer: dict[int, sy.Resolution] = {}  # mention (by id) → what it would mean with the code that was written later
        self._there = functools.cache(self._now)

    def _now(self, path: str) -> Set[str]:
        return sy.quals(path, self.idx.read(path))

    def __call__(self, r: sy.Resolution) -> sy.Resolution:
        if self.then is None or id(r.mention) not in self.words:
            return r
        word, then = r.mention.text, self.then[r.mention.text]
        still = {f: here for f, qs in then.items() if (here := qs & self._there(f))}
        # Code that has the word as an alias goes by another name itself.
        if still != then or all((c.qualname if c.name == word else word) in still.get(c.path, ()) for c in r.candidates):
            return r
        old = sy.among(r.mention, self.idx, {f: qs if any(self.idx.at(f, q) for q in qs) else None for f, qs in still.items()}, self.hints)
        if old.candidates and len({c.path for c in r.candidates}) > 1:
            return r  # as ambiguous as it was
        self.newer[id(r.mention)] = r
        # Nobody said that the word is about the older code, and that newer code has the name too is no reason to think so.
        return replace(old, status=sy.UNRESOLVED, candidates=()) if len({c.path for c in old.candidates}) == 1 else old
