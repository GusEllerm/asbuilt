"""Names a note used before the code had them (P44).

Notes are often written first: a plan, a design, a session log. Their mentions resolve to nothing, so
nothing is bound, and until 0.4 nothing was bound when the code arrived either, unless somebody happened
to edit the note. The commit that adds the code now binds it, and says so: the note may describe it as it
was planned, not as it was built. The same goes for a name in several files, once one file is left.

A merge runs no gate, so what it brings together is found by `verify`, and bound by `ack` without notes.
"""

from __future__ import annotations

import posixpath
import re
from pathlib import Path

from . import config, configkeys, drift_io, gitx, mentions as mn, stamp as stp, stamps as st, symbols as sy, ts


def _last(name: str) -> str:
    return name.rsplit(".", 1)[-1]


def defined(path: str, source: str | None) -> set[str]:
    """The names `source` defines, each by its last part, as far as a mention could mean them."""
    return {_last(q) for q in quals(path, source)}


def quals(path: str, source: str | None) -> set[str]:
    """The same names in full: `Store.flush`."""
    if source is None:
        return set()
    if path.endswith(".py"):
        return {s.qualname for s in sy._symbols_in_source(path, source)}
    if ts.is_ts(path):
        try:
            fs = ts.file_symbols(path, source)
        except ts.Unavailable:
            return set()
        return ({q for q, *_ in fs.symbols} | set(fs.aliases) | {alias for alias, *_ in fs.reexports}
                | ({ts.default_alias(path) or ""} if fs.default else set()))
    if configkeys.keyed(path):
        return {q for q, _ in configkeys.keys(path, source)}
    return set()


def _file_names(path: str) -> set[str]:
    """What a note may call a file by: `Header.tsx`, `Header`, and the folder of an `index.ts`."""
    base = posixpath.basename(path)
    stem = sy._strip_ext(base)
    return {base, stem} | ({posixpath.basename(posixpath.dirname(path))} if stem == "index" else set()) - {""}


class _Wanted:
    """The mentions, over all notes, that are bound to nothing: by the last part of the name each needs."""

    def __init__(self, repo: Path, vault_rel: str, all_stamps: st.Stamps, lock: dict):
        self.names: dict[str, set[tuple[str, str, bool]]] = {}  # name → (note, mention, whether several files have it)
        self.keys: dict[str, set[tuple[str, str, str]]] = {}  # a file's name → (note, mention, key path in that file)
        for note in all_stamps.notes():
            s = all_stamps.standing(repo / vault_rel, vault_rel, note, lock)
            waits = [] if s.snapshot else [*((r, False) for r in s.unresolved), *((r, True) for r in s.ambiguous)]
            mentions = [(raw, several, m) for raw, several in waits for m in mn.mentions(f"`{raw}`")]
            p = repo / vault_rel / note
            words = not all(stp._names_code(m) for *_, m in mentions) and p.is_file()  # a word counts in "until `word`"
            awaited = mn.awaited(p.read_text(encoding="utf-8")) if words else ()
            for raw, several, m in mentions:
                if not stp._names_code(m) and raw not in awaited:
                    continue
                if m.symbol and m.symbol != "*":
                    self.names.setdefault(_last(m.symbol), set()).add((note, raw, several))
                    if configkeys.keyed(m.text):
                        self.keys.setdefault(posixpath.basename(m.text), set()).add((note, raw, m.symbol))
                else:
                    for name in _file_names(m.text) if m.kind == mn.PATH else {_last(m.text)}:
                        self.names.setdefault(name, set()).add((note, raw, several))


_WORD = re.compile(r"[A-Za-z_$][\w$]*")


def notes(repo: Path, vault_rel: str, staged: list[str], all_stamps: st.Stamps, lock: dict) -> dict[str, list[str]]:
    """Notes with a mention that nothing was bound to and that this commit may settle, with those mentions. A
    guess by name, made before anything slow runs; resolving the note decides."""
    wanted = _Wanted(repo, vault_rel, all_stamps, lock)
    if not wanted.names:
        return {}
    status = gitx.staged_status(repo)
    roots = sy.code_roots(repo)
    is_code = lambda p: any(p.startswith(r) for r in roots) if roots else not sy.is_excluded(p)  # noqa: E731
    files = [p for p in staged if (sy.is_code(p) and is_code(p)) or configkeys.keyed(p)]
    now = gitx.blobs(repo, [f":{p}" for p in files if status.get(p) != "D"])
    was = gitx.blobs(repo, [f"HEAD:{p}" for p in files if status.get(p) != "A"])
    hits: set[tuple[str, str]] = set()
    for p in staged:
        if (s := status.get(p)) in ("A", "D"):  # with one of two files gone, a name means the other
            hits |= {(n, raw) for name in _file_names(p) for n, raw, several in wanted.names.get(name, ()) if several or s == "A"}
    for p in files:
        a, b = was.get(f"HEAD:{p}"), now.get(f":{p}")
        for note, raw, key in wanted.keys.get(posixpath.basename(p), ()):
            if configkeys.member_hash(b, key, p) and not configkeys.member_hash(a, key, p):
                hits.add((note, raw))
        # Parsing is what costs here, so only a file with one of the words in it is parsed.
        if not (sy.is_code(p) or not sy.is_excluded(p)) or not wanted.names.keys() & {*_WORD.findall(a or ""), *_WORD.findall(b or ""), *_file_names(p)}:
            continue
        before, after = defined(p, a), defined(p, b)
        for name in before ^ after:
            hits |= {(n, raw) for n, raw, several in wanted.names.get(name, ()) if several or name in after}
    out: dict[str, list[str]] = {}
    for note, raw in sorted(hits):
        out.setdefault(note, []).append(raw)
    return out


def unbound(repo: Path, vault_rel: str, all_stamps: st.Stamps, idx, only: set[str] | None = None) -> dict[str, list[str]]:
    """Notes that name code nothing is bound to yet, with the mentions: what a merge brought together. An ack
    binds them. `idx`: a function that makes the index, called only if some note waits for a name."""
    out: dict[str, list[str]] = {}
    lock = drift_io.lock(repo)
    for note in all_stamps.notes():
        p, s = repo / vault_rel / note, all_stamps.standing(repo / vault_rel, vault_rel, note, lock)
        if s.snapshot or not (s.unresolved or s.ambiguous) or (only is not None and note not in only) or not p.exists():
            continue
        text = p.read_text(encoding="utf-8")
        if st.note_hash(text) != s.note_hash or config.is_snapshot(repo, note, text):
            continue
        waits = {*s.unresolved, *s.ambiguous}
        if not any(_may_exist(raw, idx()) for raw in waits):
            continue
        now = stp.plan(repo, f"{vault_rel}/{note}", text, idx(), s, vault_rel=vault_rel, ack=True).bound & waits
        if now:
            out[note] = sorted(now)
    return out


def _may_exist(raw: str, idx: sy.SymbolIndex) -> bool:
    for m in mn.mentions(f"`{raw}`"):
        if stp._names_code(m) and (m.kind == mn.PATH and idx.files_matching(m.text) or idx.by_name(_last(m.symbol or m.text))
                                   or idx.by_qualname(m.text)):
            return True
    return False


def line(late: dict[str, list[str]], notes: int = 12, names: int = 5) -> str:
    some = lambda xs, n: [*xs[:n], f"and {len(xs) - n} more"] if len(xs) > n else xs  # noqa: E731
    return "; ".join(some([f"{note} ({', '.join(some([f'`{raw}`' for raw in raws], names))})" for note, raws in sorted(late.items())], notes))
