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
from collections.abc import Callable, Mapping
from pathlib import Path

from . import gitx, langs, mentions as mn, stamps as st, symbols as sy
from .config import Config
from .moves import CodeView
from .planner import plan
from .workspace import RecordStore


def _last(name: str) -> str:
    return name.rsplit(".", 1)[-1]


def defined(path: str, source: str | None) -> set[str]:
    """The names `source` defines, each by its last part, as far as a mention could mean them."""
    return {_last(q) for q in sy.quals(path, source)}


def _file_names(path: str) -> set[str]:
    """What a note may call a file by: `Header.tsx`, `Header`, and the folder of an `index.ts`."""
    base = posixpath.basename(path)
    stem = langs.strip_ext(base)
    return {base, stem} | ({posixpath.basename(posixpath.dirname(path))} if stem == "index" else set()) - {""}


class _Wanted:
    """The mentions, over all notes, that are bound to nothing: by the last part of the name each needs."""

    def __init__(self, repo: Path, vault_rel: str, all_stamps: st.Stamps, lock: Mapping[tuple[str, str], str]):
        self.names: dict[str, set[tuple[str, str, bool]]] = {}  # name → (note, mention, whether several files have it)
        self.keys: dict[str, set[tuple[str, str, str]]] = {}  # a file's name → (note, mention, key path in that file)
        for note, s in all_stamps.all_standing(repo / vault_rel, vault_rel, lock):
            waits = [] if s.snapshot else [*((r, False) for r in s.unresolved), *((r, True) for r in s.ambiguous)]
            mentions = [(raw, several, m) for raw, several in waits for m in mn.mentions(f"`{raw}`")]
            p = repo / vault_rel / note
            words = not all(sy.names_code(m) for *_, m in mentions) and p.is_file()  # a word counts in "until `word`"
            awaited = mn.awaited(st.read_note(repo / vault_rel, note)) if words else ()
            for raw, several, m in mentions:
                if not sy.names_code(m) and raw not in awaited:
                    continue
                if m.symbol and m.symbol != "*":
                    self.names.setdefault(_last(m.symbol), set()).add((note, raw, several))
                    if langs.keyed(m.text):
                        self.keys.setdefault(posixpath.basename(m.text), set()).add((note, raw, m.symbol))
                else:
                    for name in _file_names(m.text) if m.kind == mn.PATH else {_last(m.text)}:
                        self.names.setdefault(name, set()).add((note, raw, several))


_WORD = re.compile(r"[A-Za-z_$][\w$]*")


def notes(repo: Path, vault_rel: str, staged: list[str], all_stamps: st.Stamps, lock: Mapping[tuple[str, str], str],
          cfg: Config | None = None) -> dict[str, list[str]]:
    """Notes with a mention that nothing was bound to and that this commit may settle, with those mentions. A
    guess by name, made before anything slow runs; resolving the note decides. `cfg`: the settings that are staged."""
    wanted = _Wanted(repo, vault_rel, all_stamps, lock)
    if not wanted.names:
        return {}
    status = gitx.staged_status(repo)
    roots = sy.code_roots(repo, cfg)
    files = [p for p in staged if langs.keyed(p) or langs.is_code(p) and (p.startswith(roots) if roots else not sy.is_excluded(p))]
    now = gitx.blobs(repo, [f":{p}" for p in files if status.get(p) != "D"])
    was = gitx.blobs(repo, [f"HEAD:{p}" for p in files if status.get(p) != "A"])
    hits: set[tuple[str, str]] = set()
    for p in staged:
        if (s := status.get(p)) in ("A", "D"):  # with one of two files gone, a name means the other
            hits |= {(n, raw) for name in _file_names(p) for n, raw, several in wanted.names.get(name, ()) if several or s == "A"}
    for p in files:
        a, b = was.get(f"HEAD:{p}"), now.get(f":{p}")
        for note, raw, key in wanted.keys.get(posixpath.basename(p), ()):
            if (config_file := langs.keyed(p)) and config_file.has_key(p, b, key) and not config_file.has_key(p, a, key):
                hits.add((note, raw))
        # Parsing is what costs here, so only a file with one of the words in it is parsed.
        if not (langs.is_code(p) or not sy.is_excluded(p)) or not wanted.names.keys() & {*_WORD.findall(a or ""), *_WORD.findall(b or ""), *_file_names(p)}:
            continue
        before, after = defined(p, a), defined(p, b)
        for name in before ^ after:
            hits |= {(n, raw) for n, raw, several in wanted.names.get(name, ()) if several or name in after}
    out: dict[str, list[str]] = {}
    for note, raw in sorted(hits):
        out.setdefault(note, []).append(raw)
    return out


def unbound(records: RecordStore, idx: Callable[[], sy.SymbolIndex], only: set[str] | None = None,
            code: CodeView | None = None) -> dict[str, list[str]]:
    """Notes that name code nothing is bound to yet, with the mentions: what a merge brought together. An ack
    binds them. `idx`: a function that makes the index, called only if some note waits for a name. `code`: that of
    whoever checked the same notes."""
    out: dict[str, list[str]] = {}
    ws = records.ws
    code = code or CodeView(ws)
    for note, s in records.all_standing(code=code):
        p = ws.vault / note
        if s.snapshot or not (s.unresolved or s.ambiguous) or (only is not None and note not in only) or not p.exists():
            continue
        text = st.read_note(ws.vault, note)
        if st.note_hash(text) != s.note_hash or ws.is_snapshot(note, text):
            continue
        waits = {*s.unresolved, *s.ambiguous}
        if not any(_may_exist(raw, idx()) for raw in waits):
            continue
        now = plan(ws, note, text, idx(), s, ack=True, code=code).bound & waits
        if now:
            out[note] = sorted(now)
    return out


def _may_exist(raw: str, idx: sy.SymbolIndex) -> bool:
    for m in mn.mentions(f"`{raw}`"):
        if sy.names_code(m) and (m.kind == mn.PATH and idx.files_matching(m.text) or idx.by_name(_last(m.symbol or m.text))
                                   or idx.by_qualname(m.text)):
            return True
    return False


def line(late: dict[str, list[str]], notes: int = 12, names: int = 5) -> str:
    def some(xs: list[str], n: int) -> list[str]:
        return [*xs[:n], f"and {len(xs) - n} more"] if len(xs) > n else xs

    return "; ".join(some([f"{note} ({', '.join(some([f'`{raw}`' for raw in raws], names))})" for note, raws in sorted(late.items())], notes))
