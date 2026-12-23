"""Symbol source at two versions of a file, and what kind of change happened.

Kinds: signature | decorator | body | comment-or-docstring-only | unchanged | removed | added

Every function takes the file's `path` as a keyword: TypeScript/JavaScript/Astro go to `ts`, JSON
config keys to `configkeys`, everything else (and a missing path) is Python, as before.
"""

from __future__ import annotations

import ast
import copy
import functools
import hashlib
from dataclasses import dataclass

from . import configkeys, ts

SIGNATURE, DECORATOR, BODY, COMMENT_ONLY, UNCHANGED, REMOVED, ADDED, UNPARSEABLE = (
    "signature", "decorator", "body", "comment-or-docstring-only", "unchanged", "removed", "added", "unparseable",
)


def _lang(path: str | None) -> str:
    if path and ts.is_ts(path):
        return "ts"
    if path and configkeys.keyed(path):
        return "config"
    return "py"


@functools.lru_cache(maxsize=128)
def _tree(source: str) -> ast.Module | None:
    """The parsed module, or None if it doesn't parse. Shared between callers, so never modified: checking
    a vault asks several questions of the same few files (117 notes came to 2,863 parses before this)."""
    try:
        return ast.parse(source.removeprefix("\ufeff"))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def parses(source: str | None, *, path: str | None = None) -> bool:
    lang = _lang(path)
    if lang == "ts":
        return ts.parses(path, source)
    if lang == "config":
        return configkeys.parses(source, path)
    return source is not None and _tree(source) is not None


def _defines(n: ast.stmt, name: str) -> bool:
    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return n.name == name
    if isinstance(n, ast.Assign):
        return any(isinstance(t, ast.Name) and t.id == name for t in n.targets)
    return isinstance(n, (ast.AnnAssign, ast.AugAssign)) and isinstance(n.target, ast.Name) and n.target.id == name


def _find_all(tree: ast.Module, qualname: str) -> list[ast.stmt]:
    """Every definition of a name in its scope: a property has a getter and a setter, an overloaded function
    its overloads and then the one that runs, and `NAMES += [...]` is part of what NAMES is."""
    *outer, name = qualname.split(".")
    scope: list[ast.stmt] = tree.body
    for part in outer:
        scope = [s for n in scope if isinstance(n, ast.ClassDef) and n.name == part for s in n.body]
    return [n for n in scope if _defines(n, name)]


def _find(tree: ast.Module, qualname: str) -> ast.AST | None:
    return next(iter(_find_all(tree, qualname)), None)


def definitions(source: str | None, qualname: str, *, path: str | None = None) -> int:
    """How many times a Python name is defined in its scope; 1 for other languages."""
    tree = _tree(source or "") if _lang(path) == "py" else None
    return len(_find_all(tree, qualname)) if tree else 1


def symbol_source(source: str, qualname: str, *, path: str | None = None) -> str | None:
    lang = _lang(path)
    if lang == "ts":
        return ts.symbol_source(path, source, qualname)
    if lang == "config":
        return configkeys.symbol_source(source, qualname, path)
    source = source.removeprefix("\ufeff")
    tree = _tree(source)
    segs = [_segment(source, n) for n in _find_all(tree, qualname)] if tree else []
    return "\n".join(s for s in segs if s is not None) or None


def _segment(source: str, node: ast.stmt) -> str | None:
    seg = ast.get_source_segment(source, node, padded=True)
    if seg is None:
        return None
    decos = getattr(node, "decorator_list", ())
    if decos:  # get_source_segment starts at `def`; include decorator lines
        lines = source.splitlines()
        start = min(d.lineno for d in decos) - 1
        end = (node.end_lineno or node.lineno)
        seg = "\n".join(lines[start:end])
    return seg


def decorator_hash(source: str, top_level_name: str, *, path: str | None = None) -> str:
    """Hash of a top-level symbol's decorators (empty string if none or unparseable)."""
    lang = _lang(path)
    if lang == "ts":
        return ts.decorator_hash(path, source, top_level_name)
    if lang == "config":
        return ""
    tree = _tree(source)
    node = _find(tree, top_level_name) if tree else None
    decos = getattr(node, "decorator_list", ()) if node is not None else ()
    if not decos:
        return ""
    return hashlib.sha256("\n".join(ast.unparse(d) for d in decos).encode()).hexdigest()[:16]


def _is_docstring(n) -> bool:
    return isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)


def _code_body(body: list) -> list:
    """A block without its docstring."""
    return (body[1:] or [ast.Pass()]) if body and _is_docstring(body[0]) else body


def _strip_docstrings(node: ast.AST) -> ast.AST:
    """A copy without docstrings (parsed trees are shared)."""
    node = copy.deepcopy(node)
    for n in ast.walk(node):
        if isinstance(getattr(n, "body", None), list):
            n.body = _code_body(n.body)
    return node


def _dump(node: ast.AST) -> str:
    return ast.dump(node, include_attributes=False)


# Fields newer Pythons added to nodes that Python 3.12 already had. Unset, they say nothing, and printing
# them would give the same code a different hash on that Python: 3.15's `is_lazy=0` on every import made a
# function with an import inside it read as changed between 3.12 and 3.15. Set, they are a real difference.
_ADDED_FIELDS = frozenset({"is_lazy"})


def _stable_dump(node, *, code_only: bool = False, lazy_zero: bool = False) -> str:
    """ast.dump without empty fields. ast.dump's own output differs across CPython minors (3.12 prints
    `type_params=[]`, `posonlyargs=[]`; 3.13 omits them), so a member hash stamped on one Python read as
    changed on another: scheduler-dojo re-stamped "under Python 3.12 so member hashes match CI".
    `code_only` leaves docstrings out. `lazy_zero` writes imports the way livedocs 0.2.0 to 0.2.2 did on
    Python 3.15 (see member_matches)."""
    if isinstance(node, ast.AST):
        parts = []
        for k, v in ast.iter_fields(node):
            if v is None or v == [] or (k in _ADDED_FIELDS and not v):
                continue
            if code_only and k == "body" and isinstance(v, list):
                v = _code_body(v)
            parts.append(f"{k}={_stable_dump(v, code_only=code_only, lazy_zero=lazy_zero)}")
        if lazy_zero and isinstance(node, (ast.Import, ast.ImportFrom)) and not getattr(node, "is_lazy", 0):
            parts.append("is_lazy=0")
        return f"{type(node).__name__}({', '.join(parts)})"
    if isinstance(node, list):
        return "[" + ", ".join(_stable_dump(x, code_only=code_only, lazy_zero=lazy_zero) for x in node) + "]"
    return repr(node)


def _dump_0_1(node, py: int) -> str:
    """What `ast.dump` prints on Python 3.`py` (12, 13 or 15; 3.14 prints what 3.13 does), on any Python.
    0.1 hashed that. 3.12 prints empty lists; 3.13 leaves them out; 3.15 also leaves out `ctx=Load()`, and
    adds `is_lazy=0` to imports."""
    if isinstance(node, ast.AST):
        parts = []
        for k, v in ast.iter_fields(node):
            if (v is None and getattr(type(node), k, ...) is None) or (k in _ADDED_FIELDS and not v) \
                    or (v == [] and py >= 13) or (isinstance(v, ast.Load) and py >= 15):
                continue
            parts.append(f"{k}={_dump_0_1(v, py)}")
        if py >= 15 and isinstance(node, (ast.Import, ast.ImportFrom)) and not getattr(node, "is_lazy", 0):
            parts.append("is_lazy=0")
        return f"{type(node).__name__}({', '.join(parts)})"
    if isinstance(node, list):
        return "[" + ", ".join(_dump_0_1(x, py) for x in node) + "]"
    return repr(node)


def _sig_dump(node: ast.AST) -> str:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        # sync→async is a signature change: callers must await it
        return type(node).__name__ + node.name + _dump(node.args) + (_dump(node.returns) if node.returns else "")
    if isinstance(node, ast.ClassDef):
        return node.name + "".join(_dump(b) for b in node.bases) + "".join(_dump(k) for k in node.keywords)
    return ""


@dataclass(frozen=True)
class Change:
    kind: str
    was: str | None
    now: str | None


def classify(old_source: str | None, new_source: str | None, qualname: str, *, path: str | None = None) -> Change:
    if _lang(path) != "py":
        return _classify_other(old_source, new_source, qualname, path)
    if new_source is not None and not parses(new_source):
        return Change(UNPARSEABLE, symbol_source(old_source, qualname) if old_source else None, None)
    old = symbol_source(old_source, qualname) if old_source is not None else None
    new = symbol_source(new_source, qualname) if new_source is not None else None
    if old is None and new is None:
        return Change(REMOVED, None, None)
    if old is None:
        return Change(ADDED, None, new)
    if new is None:
        return Change(REMOVED, old, None)
    if old == new:
        return Change(UNCHANGED, old, new)
    was, now = _find_all(_tree(old_source), qualname), _find_all(_tree(new_source), qualname)
    decorators = lambda ns: [[ast.unparse(d) for d in getattr(n, "decorator_list", ())] for n in ns]  # noqa: E731
    if [_sig_dump(n) for n in was] != [_sig_dump(n) for n in now]:
        return Change(SIGNATURE, old, new)
    if decorators(was) != decorators(now):
        return Change(DECORATOR, old, new)
    if [_dump(_strip_docstrings(n)) for n in was] == [_dump(_strip_docstrings(n)) for n in now]:
        return Change(COMMENT_ONLY, old, new)
    return Change(BODY, old, new)


def _classify_other(old_source: str | None, new_source: str | None, qualname: str, path: str) -> Change:
    """The same kinds for TS/Astro (tree-sitter) and config keys (values)."""
    if new_source is not None and not parses(new_source, path=path):
        return Change(UNPARSEABLE, symbol_source(old_source, qualname, path=path) if old_source else None, None)
    old = symbol_source(old_source, qualname, path=path) if old_source is not None else None
    new = symbol_source(new_source, qualname, path=path) if new_source is not None else None
    if old is None and new is None:
        return Change(REMOVED, None, None)
    if old is None:
        return Change(ADDED, None, new)
    if new is None:
        return Change(REMOVED, old, None)
    if old == new:
        return Change(UNCHANGED, old, new)
    if _lang(path) == "config":
        same = configkeys.member_hash(old_source, qualname, path) == configkeys.member_hash(new_source, qualname, path)
        return Change(COMMENT_ONLY if same else BODY, old, new)
    if ts.signature_hash(path, old_source, qualname) != ts.signature_hash(path, new_source, qualname):
        return Change(SIGNATURE, old, new)
    if ts.decorator_hash(path, old_source, qualname) != ts.decorator_hash(path, new_source, qualname):
        return Change(DECORATOR, old, new)
    if ts.full_hash(path, old_source, qualname) == ts.full_hash(path, new_source, qualname):
        return Change(COMMENT_ONLY, old, new)
    return Change(BODY, old, new)


# Member hash schemes. The tag is stored with the hash, so a stamp is always compared with the function
# that made it: bare hex (stored `ast:`) is the 0.1 Python hash, which depends on the CPython minor.
PY, TS, JSON = "py3:", "ts1:", "json1:"  # Python: every definition of the name
PY_FIRST = "py2:"  # until 0.5: the first definition only. The same hash as `py3:` for a name that has one
_SCHEMES_0_1 = {"0.1 on 3.12": 12, "0.1 on 3.13": 13, "0.1 on 3.15": 15}  # one per spelling of ast.dump


def member_hash(source: str | None, qualname: str, *, path: str | None = None) -> str | None:
    """The current scheme's member hash, tagged: `py3:…` (Python), `ts1:…` (TS/JS/Astro), `json1:…`."""
    lang = _lang(path)
    if lang == "ts":
        h = ts.member_hash(path, source, qualname)
        return TS + h if h else None
    if lang == "config":
        h = configkeys.member_hash(source, qualname, path)
        return JSON + h if h else None
    h = _py_member_hash(source, qualname, "all")
    return PY + h if h else None


def current_tag(h: str) -> str:
    """`h` with today's tag, to compare hashes by: a `py2:` one is the same as the `py3:` one if there is one definition."""
    return PY + h.removeprefix(PY_FIRST) if h.startswith(PY_FIRST) else h


def covers_first_only(stored: str, source: str | None, qualname: str, *, path: str | None = None) -> bool:
    """Whether `stored` can't say if the name changed: it is the hash of its first definition, as every stamp from
    before 0.5 has it, and there are several."""
    return (":" not in stored or stored.startswith(PY_FIRST)) and definitions(source, qualname, path=path) > 1


def member_matches(stored: str, source: str | None, qualname: str, *, path: str | None = None, first: bool = False) -> bool:
    """Whether the member is unchanged since `stored` was taken, using the scheme that took it. `first`: whether
    its first definition is, where the hash covers no more than that."""
    if not first and covers_first_only(stored, source, qualname, path=path):
        return False
    if ":" not in stored:
        # A 0.1 Python hash, spelt the way the Python that made it prints a tree. Read all of them: which
        # Python the tool runs on now (a reinstall picks a newer one) says nothing about the code.
        return any(_py_member_hash(source, qualname, s) == stored for s in _SCHEMES_0_1)
    if member_hash(source, qualname, path=path) == stored:
        return True
    if not stored.startswith(PY_FIRST):
        return False
    if stored == PY_FIRST + (_py_member_hash(source, qualname) or ""):
        return True
    # 0.2.0 to 0.2.2 running on Python 3.15 hashed `is_lazy=0` into every import: the same code, spelt
    # differently. Read those stamps as what they mean instead of asking about each note once.
    return stored == PY_FIRST + (_py_member_hash(source, qualname, "lazy") or "")


@functools.lru_cache(maxsize=8192)
def _py_member_hash(source: str | None, qualname: str, scheme: str = "stable") -> str | None:
    """Content hash of what a note mentions, insensitive to comments, docstrings and formatting.

    function/method: the whole node (args, returns, decorators, body) with docstrings stripped.
    class: its shell — bases, keywords, decorators, member names, and field/attribute definitions —
           but not method bodies (a note that mentions the class, not the method, doesn't depend on them).
    attribute/constant: the assignment node.
    None if the source doesn't parse or the symbol isn't there.
    `scheme` is "stable" (current), "all" (the same, of every definition of the name), "lazy" (0.2.0 to 0.2.2
    on Python 3.15) or one of _SCHEMES_0_1.
    """
    tree = _tree(source) if source is not None else None
    nodes = _find_all(tree, qualname) if tree else []
    if not nodes:
        return None
    payload = "\n\n".join(_payload(n, scheme) for n in (nodes if scheme == "all" else nodes[:1]))
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _payload(node: ast.stmt, scheme: str) -> str:
    if scheme in _SCHEMES_0_1:
        dump = functools.partial(_dump_0_1, py=_SCHEMES_0_1[scheme])
        code = lambda n: dump(_strip_docstrings(n))  # noqa: E731
    elif scheme not in ("stable", "all", "lazy"):
        raise ValueError(f"unknown hash scheme: {scheme!r}")
    else:
        dump = functools.partial(_stable_dump, lazy_zero=scheme == "lazy")
        code = functools.partial(dump, code_only=True)
    if isinstance(node, ast.ClassDef):
        parts = [
            "class", node.name,
            *(ast.unparse(b) for b in node.bases), *(ast.unparse(k) for k in node.keywords),
            *(ast.unparse(d) for d in node.decorator_list),
        ]
        for n in node.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                parts.append(f"def {n.name}")
            elif isinstance(n, ast.ClassDef):
                parts.append(f"class {n.name}")
            elif isinstance(n, (ast.Assign, ast.AnnAssign)) or scheme == "all" and isinstance(n, ast.AugAssign):
                parts.append(dump(n))
        payload = "\n".join(parts)
    else:
        payload = code(node)
        decos = getattr(node, "decorator_list", ())
        if decos:
            payload += "\n" + "\n".join(ast.unparse(d) for d in decos)
    return payload


def first_line(src: str | None) -> str:
    """The def/class line (after decorators and leading comments), for compact was/now output."""
    if not src:
        return ""
    for l in src.splitlines():
        s = l.strip()
        if s and not s.startswith(("@", "//", "/*", "* ", "*/", "---")):
            return s
    return src.splitlines()[0].strip()
