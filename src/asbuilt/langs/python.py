"""Python: symbols, member hashes, change classification and the exported API, from the standard `ast`.

What a member is (qualnames): a top-level function, class or constant; a class's methods and attributes
(`Store.flush`, a dataclass field). A name may have several definitions: a getter and a setter, overloads,
`NAMES += [...]`. A member is all of them.
"""

from __future__ import annotations

import ast
import copy
import functools
import hashlib
from collections.abc import Callable

from .base import (ATTRIBUTE, BODY, CLASS, COMMENT_ONLY, CONSTANT, DECORATOR, FUNCTION, METHOD, SIGNATURE, ApiSignature,
                   ApiSurfaceBackend, Change, ExtractedFile, Symbol, compare, excluded)

Function = ast.FunctionDef | ast.AsyncFunctionDef


def _parse(source: str) -> ast.Module | None:
    """The parsed module, or None if it doesn't parse (the last two errors: nested beyond what Python parses)."""
    try:
        return ast.parse(source.removeprefix("\ufeff"))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


@functools.lru_cache(maxsize=128)
def _tree(source: str) -> ast.Module | None:
    """`_parse`, shared between callers, so never modified: checking a vault asks several questions of the same few
    files (117 notes came to 2,863 parses before this)."""
    return _parse(source)


def _defines(n: ast.stmt, name: str) -> bool:
    if isinstance(n, Function | ast.ClassDef):
        return n.name == name
    if isinstance(n, ast.Assign):
        return any(isinstance(t, ast.Name) and t.id == name for t in n.targets)
    return isinstance(n, (ast.AnnAssign, ast.AugAssign)) and isinstance(n.target, ast.Name) and n.target.id == name


def _find_all(tree: ast.Module | None, qualname: str) -> list[ast.stmt]:
    """Every definition of a name in its scope: a property has a getter and a setter, an overloaded function
    its overloads and then the one that runs, and `NAMES += [...]` is part of what NAMES is."""
    *outer, name = qualname.split(".")
    scope: list[ast.stmt] = tree.body if tree else []
    for part in outer:
        scope = [s for n in scope if isinstance(n, ast.ClassDef) and n.name == part for s in n.body]
    return [n for n in scope if _defines(n, name)]


def definitions(source: str | None, qualname: str) -> int:
    """How many times a name is defined in its scope; 1 if the source doesn't parse."""
    tree = _tree(source or "")
    return len(_find_all(tree, qualname)) if tree else 1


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


def _decorators(n: ast.AST) -> list[str]:
    return [ast.unparse(d) for d in getattr(n, "decorator_list", ())]


def _is_docstring(n: ast.stmt) -> bool:
    return isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)


def _code_body(body: list[ast.stmt]) -> list[ast.stmt]:
    """A block without its docstring."""
    return (body[1:] or [ast.Pass()]) if body and _is_docstring(body[0]) else body


def _strip_docstrings(node: ast.AST) -> ast.AST:
    """A copy without docstrings (parsed trees are shared)."""
    node = copy.deepcopy(node)
    for n in ast.walk(node):
        if isinstance(body := getattr(n, "body", None), list):
            n.body = _code_body(body)  # type: ignore[attr-defined]
    return node


def _dump(node: ast.AST) -> str:
    return ast.dump(node, include_attributes=False)


# Fields newer Pythons added to nodes that Python 3.12 already had. Unset, they say nothing, and printing
# them would give the same code a different hash on that Python: 3.15's `is_lazy=0` on every import made a
# function with an import inside it read as changed between 3.12 and 3.15. Set, they are a real difference.
_ADDED_FIELDS = frozenset({"is_lazy"})


def _stable_dump(node: object, *, code_only: bool = False, lazy_zero: bool = False) -> str:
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


def _dump_0_1(node: object, py: int) -> str:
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
    if isinstance(node, Function):
        # sync→async is a signature change: callers must await it
        return type(node).__name__ + node.name + _dump(node.args) + (_dump(node.returns) if node.returns else "")
    if isinstance(node, ast.ClassDef):
        return node.name + "".join(_dump(b) for b in node.bases) + "".join(_dump(k) for k in node.keywords)
    return ""


# --- member hashes -----------------------------------------------------------

# The tag is stored with the hash, so a stamp is always compared with the function that made it: bare hex
# (stored `ast:`) is the 0.1 hash, which depends on the CPython minor.
PY = "py3:"  # every definition of the name
PY_FIRST = "py2:"  # until 0.5: the first definition only. The same hash as `py3:` for a name that has one
_SCHEMES_0_1 = {"0.1 on 3.12": 12, "0.1 on 3.13": 13, "0.1 on 3.15": 15}  # one per spelling of ast.dump


def current_tag(h: str) -> str:
    """`h` with today's tag, to compare hashes by: a `py2:` one is the same as the `py3:` one if there is one definition."""
    return PY + h.removeprefix(PY_FIRST) if h.startswith(PY_FIRST) else h


def covers_first_only(stored: str, source: str | None, qualname: str) -> bool:
    """Whether `stored` can't say if the name changed: it is the hash of its first definition, as every stamp from
    before 0.5 has it, and there are several."""
    return (":" not in stored or stored.startswith(PY_FIRST)) and definitions(source, qualname) > 1


def member_matches(stored: str, source: str | None, qualname: str, *, first: bool = False) -> bool:
    """Whether the member is unchanged since `stored` was taken, using the scheme that took it. `first`: whether
    its first definition is, where the hash covers no more than that."""
    if not first and covers_first_only(stored, source, qualname):
        return False
    if ":" not in stored:
        # A 0.1 hash, spelt the way the Python that made it prints a tree. Read all of them: which
        # Python the tool runs on now (a reinstall picks a newer one) says nothing about the code.
        return any(_member_hash(source, qualname, s) == stored for s in _SCHEMES_0_1)
    prefix, h = stored[:len(PY)], stored[len(PY):]  # `h` is never None, which is the hash of a member that is gone
    if prefix == PY:
        return _member_hash(source, qualname, "all") == h
    # 0.2.0 to 0.2.2 running on Python 3.15 hashed `is_lazy=0` into every import: the same code, spelt
    # differently. Read those stamps as what they mean instead of asking about each note once.
    return prefix == PY_FIRST and h in (_member_hash(source, qualname), _member_hash(source, qualname, "lazy"))


@functools.lru_cache(maxsize=8192)
def _member_hash(source: str | None, qualname: str, scheme: str = "stable") -> str | None:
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
    dump: Callable[[ast.AST], str]
    code: Callable[[ast.AST], str]
    if scheme in _SCHEMES_0_1:
        dump = functools.partial(_dump_0_1, py=_SCHEMES_0_1[scheme])
        code = lambda n: dump(_strip_docstrings(n))
    elif scheme not in ("stable", "all", "lazy"):
        raise ValueError(f"unknown hash scheme: {scheme!r}")
    else:
        dump = functools.partial(_stable_dump, lazy_zero=scheme == "lazy")
        code = functools.partial(_stable_dump, lazy_zero=scheme == "lazy", code_only=True)
    if isinstance(node, ast.ClassDef):
        parts = [
            "class", node.name,
            *(ast.unparse(b) for b in node.bases), *(ast.unparse(k) for k in node.keywords),
            *(ast.unparse(d) for d in node.decorator_list),
        ]
        for n in node.body:
            if isinstance(n, Function):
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


# --- the exported API --------------------------------------------------------


def _all(tree: ast.Module) -> set[str] | None:
    """The names in `__all__`, if the module has it."""
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets):
            if isinstance(node.value, (ast.List, ast.Tuple)):
                return {e.value for e in node.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
    return None


def _function_api(n: Function) -> ApiSignature:
    key = type(n).__name__ + n.name + _stable_dump(n.args) + (_stable_dump(n.returns) if n.returns else "")
    text = f"{'async ' if isinstance(n, ast.AsyncFunctionDef) else ''}def {n.name}({ast.unparse(n.args)})"
    return ApiSignature(key, text + (f" -> {ast.unparse(n.returns)}" if n.returns else ""))


def _class_api(n: ast.ClassDef) -> ApiSignature:
    head = [*n.bases, *n.keywords]
    names = ", ".join(ast.unparse(x) for x in head)
    return ApiSignature(n.name + "".join(_stable_dump(x) for x in head), f"class {n.name}" + (f"({names})" if names else ""))


def _targets(n: ast.Assign | ast.AnnAssign) -> list[str]:
    return [t.id for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)]


# --- the backend -------------------------------------------------------------


class PythonBackend(ApiSurfaceBackend):
    name = "python"
    extensions: tuple[str, ...] = (".py",)
    is_code = True
    unparseable_is_changed = False

    def is_excluded(self, path: str) -> bool:
        return excluded(path)

    def should_index(self, path: str) -> bool:
        return True

    def drift_target(self, s: Symbol) -> str:
        # drift binds top-level functions and classes; it can't fingerprint a constant, so one binds the whole file.
        return s.path if s.kind == CONSTANT else f"{s.path}#{s.top_level_name}"

    def parses(self, path: str, source: str | None) -> bool:
        return source is not None and _tree(source) is not None

    def extract_file(self, path: str, source: str) -> ExtractedFile:
        tree = _parse(source)  # not `_tree`: an index reads every file once, and would push out the few that a check asks about
        out: list[Symbol] = []

        def add(n: ast.stmt, qualname: str, kind: str) -> None:
            out.append(Symbol(path, qualname, kind, n.lineno, n.end_lineno or 0, tuple(_decorators(n))))

        for node in tree.body if tree else ():
            if isinstance(node, Function):
                add(node, node.name, FUNCTION)
            elif isinstance(node, ast.ClassDef):
                add(node, node.name, CLASS)
                for sub in node.body:
                    if isinstance(sub, Function):
                        add(sub, f"{node.name}.{sub.name}", METHOD)
                    elif isinstance(sub, (ast.Assign, ast.AnnAssign)):  # dataclass fields, class attrs
                        for t in _targets(sub):
                            add(sub, f"{node.name}.{t}", ATTRIBUTE)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                for t in _targets(node):
                    add(node, t, CONSTANT)
        return ExtractedFile(tuple(out))

    def symbol_source(self, path: str, source: str | None, qualname: str) -> str | None:
        source = (source or "").removeprefix("\ufeff")
        segs = [_segment(source, n) for n in _find_all(_tree(source), qualname)]
        return "\n".join(s for s in segs if s is not None) or None

    def member_hash(self, path: str, source: str | None, qualname: str) -> str | None:
        h = _member_hash(source, qualname, "all")
        return PY + h if h else None

    def decorator_hash(self, path: str, source: str | None, top_level_name: str) -> str:
        decorators = [d for n in _find_all(_tree(source or ""), top_level_name)[:1] for d in _decorators(n)]
        return hashlib.sha256("\n".join(decorators).encode()).hexdigest()[:16] if decorators else ""

    def classify(self, path: str, old: str | None, new: str | None, qualname: str) -> Change:
        def kind() -> str:
            was, now = _find_all(_tree(old or ""), qualname), _find_all(_tree(new or ""), qualname)
            same: Callable[[Callable[[ast.AST], object]], bool] = lambda f: [f(n) for n in was] == [f(n) for n in now]
            if not same(_sig_dump):
                return SIGNATURE
            if not same(_decorators):
                return DECORATOR
            return COMMENT_ONLY if same(lambda n: _dump(_strip_docstrings(n))) else BODY

        return compare(self, path, old, new, qualname, kind)

    def exported_api(self, path: str, source: str) -> dict[str, ApiSignature]:
        try:
            tree = ast.parse(source.removeprefix("\ufeff"))
        except (SyntaxError, ValueError):
            return {}  # but one that is nested too deeply is an error: nobody can say what changed there
        explicit = _all(tree)
        public: Callable[[str], bool] = (lambda n: n in explicit) if explicit is not None else (lambda n: not n.startswith("_"))
        member: Callable[[str], bool] = lambda n: not n.startswith("_") or (n.startswith("__") and n.endswith("__"))
        out: dict[str, ApiSignature] = {}
        for node in tree.body:
            if isinstance(node, Function) and public(node.name):
                out[node.name] = _function_api(node)
            elif isinstance(node, ast.ClassDef) and public(node.name):
                out[node.name] = _class_api(node)
                for sub in node.body:
                    if isinstance(sub, Function) and member(sub.name):
                        out[f"{node.name}.{sub.name}"] = _function_api(sub)
                    elif isinstance(sub, (ast.Assign, ast.AnnAssign)):  # a dataclass default is API
                        for t in filter(member, _targets(sub)):
                            out[f"{node.name}.{t}"] = ApiSignature(_stable_dump(sub), ast.unparse(sub))
            elif isinstance(node, ast.AnnAssign):
                for t in filter(public, _targets(node)):
                    out[t] = ApiSignature("const:" + _stable_dump(node.annotation), f"{t}: {ast.unparse(node.annotation)}")
            elif isinstance(node, ast.Assign):
                for t in filter(public, _targets(node)):
                    if t != "__all__":
                        out[t] = ApiSignature("const:", t)  # untyped constant: only added/removed count
        return out


BACKEND = PythonBackend()
