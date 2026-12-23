"""Names a note used before the code had them (P44).

Notes are often written first: a plan, a design, a session log. Their mentions resolve to nothing, so
nothing is bound, and until 0.4 nothing was bound when the code arrived either, unless somebody happened
to edit the note. The commit that adds the code now binds it, and says so: the note may describe it as it
was planned, not as it was built.
"""

from __future__ import annotations

import posixpath
from pathlib import Path

from . import configkeys, gitx, mentions as mn, stamps as st, symbols as sy, ts


def _last(name: str) -> str:
    return name.rsplit(".", 1)[-1]


def _names(path: str, source: str | None) -> set[str]:
    """The names `source` defines, each by its last part, as far as a mention could mean them."""
    if source is None:
        return set()
    if path.endswith(".py"):
        return {s.name for s in sy._symbols_in_source(path, source)}
    if ts.is_ts(path):
        try:
            fs = ts.file_symbols(path, source)
        except ts.Unavailable:
            return set()
        return {_last(q) for q, *_ in fs.symbols} | set(fs.aliases) | ({ts.default_alias(path) or ""} if fs.default else set())
    if configkeys.keyed(path):
        return {_last(q) for q, _ in configkeys.keys(path, source)}
    return set()


def _file_names(path: str) -> set[str]:
    return {posixpath.basename(path), sy._strip_ext(posixpath.basename(path))}


def new_names(repo: Path, staged: list[str]) -> set[str]:
    """What the staged files define that they did not at HEAD, new files' own names included."""
    out: set[str] = set()
    for path in staged:
        now = gitx.blob_at(repo, "", path) if sy.is_code(path) or configkeys.keyed(path) else None
        was = gitx.blob_at(repo, "HEAD", path)
        out |= _names(path, now) - _names(path, was)
        if was is None:
            out |= _file_names(path)
    return out - {""}


def _means(raw: str) -> set[str]:
    out: set[str] = set()
    for m in mn.mentions(f"`{raw}`"):
        if m.symbol:
            out.add(_last(m.symbol))
        elif m.kind == mn.PATH:
            out |= _file_names(m.text)
        else:
            out.add(_last(m.text))
    return out


def notes(repo: Path, staged: list[str], load) -> dict[str, list[str]]:
    """Notes with a mention that resolved to nothing and may resolve now, with those mentions. A guess by
    name, made before anything slow runs; resolving the note decides. `load` returns the vault's stamps."""
    new = new_names(repo, staged)
    if not new:
        return {}
    out: dict[str, list[str]] = {}
    all_stamps: st.Stamps = load()
    for note in all_stamps.notes():
        s = all_stamps.latest(note)
        hits = [raw for raw in s.unresolved if _means(raw) & new] if s and not s.snapshot else []
        if hits:
            out[note] = hits
    return out
