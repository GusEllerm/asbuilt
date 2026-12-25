"""`asbuilt signatures`: exported API signatures that a commit changes, added or removed.

For a gate that treats a public API change as a decision (Baesian's `api:<qualname>` facts). Compares the
staged index with HEAD (`--cached`; the empty tree before the first commit) or a commit with its first
parent (`--rev`). Python and TypeScript/JavaScript/Astro, using the same parsers as the rest of asbuilt.

Exported:
  Python  names in `__all__` when the module defines it, else names without a leading underscore; public
          methods (and dunders such as `__init__`) and attributes of exported classes.
  TS/JS   declarations marked `export`, names in an `export { … }` clause, the default export under its
          own name; members of exported classes that are not `#private` or `private`, members of exported
          interfaces via the interface; what an exported namespace exports, as `Geo.area`. "Exported
          anywhere": re-export reachability from an entry point is not computed.
Signature:
  functions/methods  name, parameters with their defaults, return type, type parameters, async/generator
  a default export   that it is one: `import { f }` doesn't find it
  classes            name, type parameters, heritage (Python: bases and keywords)
  fields/attributes  name, modifiers and type (TS); the whole assignment (Python: a dataclass default is API)
  interfaces/types/enums  everything (they have no body)
  namespaces         the name: what is in one has signatures of its own
  constants          a declared type annotation only
Bodies, comments, formatting and decorators never count. A symbol that moves files is `removed` from one
path and `added` to the other.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from . import config, gitx, langs, symbols as sy


@dataclass
class Change:
    path: str
    qualname: str
    kind: str  # "signature" | "added" | "removed"
    was: str | None
    now: str | None


def api(path: str, source: str | None) -> dict[str, langs.ApiSignature]:
    b = langs.api_surface(path)
    return b.exported_api(path, source) if b and source is not None else {}


def compare(path: str, old: str | None, new: str | None) -> list[Change]:
    a, b = api(path, old), api(path, new)
    out: list[Change] = []
    for q in sorted(a.keys() | b.keys()):
        if q not in b:
            out.append(Change(path, q, "removed", a[q].text, None))
        elif q not in a:
            out.append(Change(path, q, "added", None, b[q].text))
        elif a[q].key != b[q].key:
            out.append(Change(path, q, "signature", a[q].text, b[q].text))
    return out


def _changed(repo: Path, args: list[str]) -> list[tuple[str, str]]:
    out = gitx.paths(repo, "diff", "--name-status", "--no-renames", *args)  # status, path, status, path, …
    return [(status[0], path) for status, path in zip(out[::2], out[1::2])]


def _index_blob(repo: Path, path: str) -> str | None:
    p = subprocess.run(["git", "-C", str(repo), "show", f":{path}"], capture_output=True, text=True, errors="replace")
    return p.stdout if p.returncode == 0 else None


def changes(repo: str | Path, *, rev: str | None = None) -> list[Change]:
    """`rev=None`: the staged index against HEAD (the empty tree before the first commit).
    `rev`: that commit against its first parent (the empty tree for a root commit)."""
    repo = Path(repo)
    if rev is None:
        base = "HEAD" if gitx.has_head(repo) else gitx.empty_tree(repo)
        files = _changed(repo, ["--cached", base])
        new_at: Callable[[str], str | None] = lambda p: _index_blob(repo, p)
    else:
        commit = gitx.run(repo, "rev-parse", "--verify", f"{rev}^{{commit}}").strip()
        parents = gitx.run(repo, "rev-list", "--parents", "-n", "1", commit).split()[1:]
        base = parents[0] if parents else gitx.empty_tree(repo)
        files = _changed(repo, [base, commit])
        new_at = lambda p: gitx.blob_at(repo, commit, p)
    cfg = config.load(repo)
    roots = sy.code_roots(repo)
    out: list[Change] = []
    for status, path in files:
        if not langs.is_code(path) or sy.is_excluded(path) or config.ignored(repo, path, cfg):
            continue
        if roots and not any(path.startswith(r) for r in roots):
            continue
        old = None if status == "A" else gitx.blob_at(repo, base, path)
        new = None if status == "D" else new_at(path)
        out += compare(path, old, new)
    return out


def to_json(cs: list[Change]) -> str:
    return json.dumps([asdict(c) for c in cs], indent=1)
