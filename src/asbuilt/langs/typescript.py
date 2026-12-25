"""TypeScript, JavaScript and Astro: symbols, member hashes and change classification (tree-sitter).

drift v0.10.1 fingerprints top-level symbols in `.ts` and `.js` files only: nothing in a `.tsx` file that
contains JSX, nothing in `.jsx`/`.mjs`/`.cjs`/`.mts`, `.astro` only as a whole file, never methods, keys
or `default`. So for these languages asbuilt parses the code itself. Every mentioned member carries a
comment- and formatting-insensitive hash; drift is the trigger where it can fingerprint the symbol and
binds the whole file where it can't (the P24 constant pattern, `drift_target`).

What a member is (qualnames):
  top level    function, class, interface, type, enum, namespace, const/let/var (an arrow function or
               function expression is a function; anything else a constant); an anonymous default
               export is `default`
  class        methods, fields, accessors, constructor parameter properties: `Box.area`
  interface    property and method signatures: `Props.title`; also `type P = { … }`
  enum         members: `Color.Red`
  object keys  of a top-level object literal, through `as`/`satisfies` and the first argument of a call
               (`defineConfig({…})`, `z.object({…}).strict()`): `SET_TOKENS.kitchen.background`
  closures     functions declared directly in a top-level function's body: `boot.probeStep`
  .astro       the component (`default`, aliased by the file name) and the frontmatter's declarations
"""

from __future__ import annotations

import functools
import hashlib
import posixpath
import re
import threading
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from .base import (ATTRIBUTE, BODY, CLASS, COMMENT_ONLY, COMPONENT, CONSTANT, DECORATOR, ENUM, FUNCTION, INTERFACE, KEY, LOCAL, METHOD,
                   NAMESPACE, SIGNATURE, TYPE, Aliases, ApiSignature, ApiSurfaceBackend, Change, ExtractedFile, ModuleLinkingBackend, Symbol,
                   Unavailable, WholeFileBackend, compare, excluded)
from .configkeys import jsonc_loads

if TYPE_CHECKING:
    from tree_sitter import Language, Node, Parser

TS_EXTS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
ASTRO_EXTS = (".astro",)
EXTS = TS_EXTS + ASTRO_EXTS
# Where drift v0.10.1 can fingerprint a top-level symbol. `.tsx` works only while the file has no JSX,
# which a component file nearly always has, so it is never relied on.
DRIFT_SYMBOL_EXTS = (".ts", ".js")

MAX_KEY_DEPTH = 4  # SET_TOKENS.a.b.c.d
MAX_KEYS = 300  # per top-level constant: a data table is not a config


@functools.cache
def _language(grammar: str) -> Language:
    try:
        import tree_sitter_typescript as tst
        from tree_sitter import Language
    except ImportError as e:  # pragma: no cover - the wheels are dependencies
        raise Unavailable("TypeScript support needs the tree-sitter and tree-sitter-typescript packages") from e
    return Language(tst.language_typescript() if grammar == "ts" else tst.language_tsx())


class _Parsers(threading.local):
    """This thread's parsers. One parser holds the state of the parse it is in, so two threads can't use it at once: from
    version 0.27 on, tree-sitter lets other threads run while it reads 16,384 bytes or more, and a parser that is in use then
    raises an error. (0.26 lets none run.) A language never changes: threads share it."""

    def __init__(self) -> None:
        self.by_grammar: dict[str, Parser] = {}


_PARSERS = _Parsers()


def _parser(grammar: str) -> Parser:
    if (found := _PARSERS.by_grammar.get(grammar)) is None:
        language = _language(grammar)
        from tree_sitter import Parser
        found = _PARSERS.by_grammar[grammar] = Parser(language)
    return found


def available() -> bool:
    try:
        _language("ts")
        return True
    except Unavailable:
        return False


def _grammar(path: str) -> str:
    # `<T>x` is a cast in .ts and a JSX tag in .tsx; JS may contain JSX, so it parses as TSX.
    return "ts" if path.endswith((".ts", ".mts", ".cts", ".astro")) else "tsx"


# --- the parsed module -------------------------------------------------------


@dataclass
class Decl:
    qualname: str
    kind: str
    nodes: list[Node]  # whose canonical form is this member's substance (overloads and merged declarations add more)
    span: tuple[int, int]  # byte range shown as was/now
    lineno: int
    end_lineno: int
    prefix: tuple[str, ...] = ()  # tokens outside the nodes that belong to it: export, default, const
    decorators: list[Node] = field(default_factory=list)  # decorator nodes
    sig_nodes: list[Node] = field(default_factory=list)  # signature-bearing nodes (function-likes, class heads)
    shell: bool = False  # class-like: the hash covers the shell, not member bodies
    extra: tuple[str, ...] = ()  # .astro component: the normalised template


@dataclass
class Space:
    """One declaration of a namespace, for `exported_api`; a namespace can have several."""
    name: str  # `A.B` of `namespace A.B { … }`: B, which A exports
    node: Node
    exported: bool
    ambient: bool  # `declare`d: what is in it is exported without saying so


@dataclass
class Module:
    ok: bool  # parsed without syntax errors
    source: bytes  # what was parsed (for .astro: the frontmatter, line-aligned)
    full: str = ""  # the whole file (an Astro component's source is frontmatter plus template)
    decls: dict[str, Decl] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)  # exported name → local qualname (`export { a as b }`)
    reexports: list[tuple[str, str, str]] = field(default_factory=list)  # (exported name, specifier, imported name)
    default: str | None = None  # qualname of the default export
    exported: set[str] = field(default_factory=set)  # names that an `export { … }` clause exports as they are
    as_types: set[str] = field(default_factory=set)  # exported names that `export type { … }` or `export { type … }` has
    # With `apart`, for `exported_api`:
    parts: dict[tuple[str, str, bool], Decl] = field(default_factory=dict)  # `decls`, but by name, kind and whether it says `export`
    spaces: list[Space] = field(default_factory=list)  # the namespaces, and `decls` has nothing of them
    others: dict[str, ApiSignature] = field(default_factory=dict)  # exports that `decls` has no entry for
    linked: bool = False  # there is an `import` or an `export` in it, or it is no module
    listed: bool = False  # an `export` that declares nothing says what is exported, if only `export {}`


def module(path: str, source: str | None, *, apart: bool = False) -> Module | None:
    """`apart`: with each declaration by itself, for `exported_api`. What notes bind goes by the other form, where everything of one name
    is one symbol, and so is a namespace beside each thing in it."""
    if source is None:
        return None
    return _module(_grammar(path), path.endswith(ASTRO_EXTS), source, apart)


@functools.lru_cache(maxsize=256)
def _module(grammar: str, astro: bool, source: str, apart: bool) -> Module:
    source = source.removeprefix("\ufeff")  # a byte-order mark is not code
    template = ""
    if astro:
        fm, template, tline = split_astro(source)
        code = fm
    else:
        code = source
    data = code.encode("utf-8")
    tree = _parser(grammar).parse(data)
    m = Module(ok=not tree.root_node.has_error, source=data, full=source)
    _Walker(m, apart).program(tree.root_node)
    if astro:
        root = tree.root_node
        props = m.decls.get("Props")
        nlines = source.count("\n") + 1
        m.decls["default"] = m.parts["default", COMPONENT, False] = Decl(
            "default", COMPONENT, [root], (0, len(data)), tline + 1, nlines, sig_nodes=list(props.nodes) if props else [],
            extra=tuple(normalise_template(template).split(" ")))
        m.default = "default"
    return m


_FENCE = re.compile(r"^---\s*$")


def split_astro(source: str) -> tuple[str, str, int]:
    """(frontmatter as a line-aligned TS source, template, 0-based line where the template starts)."""
    lines = source.split("\n")
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines) and _FENCE.match(lines[i]):
        for j in range(i + 1, len(lines)):
            if _FENCE.match(lines[j]):
                fm = "\n" * (i + 1) + "\n".join(lines[i + 1:j])  # keeps line numbers aligned with the file
                return fm, "\n".join(lines[j + 1:]), j + 1
    return "", source, 0


_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_JSX_COMMENT = re.compile(r"\{\s*/\*.*?\*/\s*\}", re.S)
_SCRIPT = re.compile(r"(<script\b[^>]*>)(.*?)(</script\s*>)", re.S | re.I)
_STYLE = re.compile(r"(<style\b[^>]*>)(.*?)(</style\s*>)", re.S | re.I)
_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)


def _script_canon(code: str) -> str:
    tree = _parser("ts").parse(code.encode("utf-8"))
    if tree.root_node.has_error:  # not TS (JSON-LD, a template language): compare it as text
        return code
    return "\x1e".join(tokens([tree.root_node]))


def normalise_template(t: str) -> str:
    """An Astro template without comments, whitespace collapsed: formatting-insensitive, not a parse.
    `<script>` bodies compare as TS tokens and `<style>` bodies without CSS comments."""
    t = _SCRIPT.sub(lambda m: f"{m.group(1)} {_script_canon(m.group(2))} {m.group(3)}", t or "")
    t = _STYLE.sub(lambda m: m.group(1) + _CSS_COMMENT.sub(" ", m.group(2)) + m.group(3), t)
    t = _HTML_COMMENT.sub(" ", t)
    t = _JSX_COMMENT.sub(" ", t)
    return " ".join(t.split())


def _text(n: Node | None) -> str:
    return (n.text or b"").decode("utf-8", "replace") if n is not None else ""


def _string_value(n: Node) -> str:
    return "".join(_text(c) for c in n.children if c.type not in ('"', "'"))


_IDENT = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
FUNC_VALUES = frozenset({"arrow_function", "function_expression", "function", "generator_function"})
_WRAPPERS = frozenset({"as_expression", "satisfies_expression", "non_null_expression", "parenthesized_expression"})
_DECLS = frozenset({
    "function_declaration", "generator_function_declaration", "function_signature", "class_declaration",
    "abstract_class_declaration", "interface_declaration", "type_alias_declaration", "enum_declaration",
    "lexical_declaration", "variable_declaration", "internal_module", "module", "ambient_declaration",
})


def _unwrap(n: Node | None) -> Node | None:
    while n is not None and n.type in _WRAPPERS:
        inner = [c for c in n.named_children if c.type != "comment"]
        if not inner:
            break
        n = inner[0]
    return n


def _name(n: Node, any_letter: bool = False) -> str | None:
    """`any_letter`: `größe` too, which a mention in a note can't be yet."""
    nm = n.child_by_field_name("name")
    if nm is None:
        return None
    s = _string_value(nm) if nm.type == "string" else _text(nm).lstrip("#")
    if not (_IDENT.match(s) or any_letter and s.replace("$", "_").isidentifier()):
        return None
    return s if nm.type == "string" else _text(nm)


def _merge[K](into: dict[K, Decl], key: K, d: Decl) -> None:
    """Overload signatures, declaration merging and get/set pairs are one."""
    if (was := into.get(key)) is None:
        into[key] = d
        return
    was.nodes += d.nodes
    was.span = (min(was.span[0], d.span[0]), max(was.span[1], d.span[1]))
    was.end_lineno = max(was.end_lineno, d.end_lineno)
    was.decorators += d.decorators
    was.sig_nodes += d.sig_nodes


class _Walker:
    def __init__(self, m: Module, apart: bool = False):
        self.m, self.apart = m, apart

    def add(self, qualname: str, kind: str, node: Node, *, show: Node | None = None, prefix: Sequence[str] = (),
            decorators: Sequence[Node] = (), sig: Sequence[Node] = (), shell: bool = False) -> None:
        show = show if show is not None else node
        new: Callable[[], Decl] = lambda: Decl(qualname, kind, [node], (show.start_byte, show.end_byte), show.start_point[0] + 1,
                           show.end_point[0] + 1, tuple(prefix), list(decorators), list(sig), shell)
        _merge(self.m.decls, qualname, new())
        if self.apart:
            _merge(self.m.parts, (qualname, kind, "export" in prefix), new())

    def name(self, n: Node) -> str | None:
        return _name(n, any_letter=self.apart)

    # statements ------------------------------------------------------------

    def program(self, root: Node) -> None:
        for st in root.named_children:
            self.statement(st)
            self.m.linked |= st.type in ("import_statement", "export_statement")
            self.m.listed |= (st.type == "export_statement" and st.child_by_field_name("declaration") is None
                              and not any(c.type == "as" for c in st.children))  # `export as namespace X` is for who has no modules

    def statement(self, st: Node) -> None:
        t = st.type
        if t == "export_statement":
            self.export(st)
        elif t in _DECLS:
            self.declaration(st, wrapper=None, default=False, decorators=[])
        elif t == "expression_statement":
            inner = st.named_children[0] if st.named_children else None
            if self.apart and inner is not None and inner.type == "internal_module":  # one that isn't exported here, which a clause may do
                self.declaration(inner, wrapper=None, default=False, decorators=[])
            else:
                self.commonjs(st)

    def export(self, st: Node) -> None:
        decos = [c for c in st.children if c.type == "decorator"]
        is_default = any(c.type == "default" for c in st.children)
        decl = st.child_by_field_name("declaration")
        if decl is not None:
            self.declaration(decl, wrapper=st, default=is_default, decorators=decos)
            if self.apart:
                self.m.others |= _others(decl)
                if (alias := _import_alias(decl)) and alias[1].type == "identifier":  # of what may be declared here
                    self.m.aliases[_text(alias[0])] = _text(alias[1])
            return
        val = st.child_by_field_name("value")
        if is_default and val is not None:
            v = _unwrap(val) or val
            if v.type == "identifier":  # export default Header
                self.m.default = _text(v)
                return
            kind = FUNCTION if v.type in FUNC_VALUES else CLASS if v.type == "class" else CONSTANT
            self.add("default", kind, st, prefix=(), sig=[v] if kind != CONSTANT else [], shell=kind == CLASS)
            if kind == CONSTANT:
                self.keys(v, "default", 1, [0])
            elif kind == CLASS:
                self.class_body(v.child_by_field_name("body"), "default")
            self.m.default = "default"
            return
        source = st.child_by_field_name("source")
        types = any(c.type == "type" for c in st.children)
        for clause in (c for c in st.named_children if c.type == "export_clause"):
            for spec in clause.named_children:
                if spec.type != "export_specifier":
                    continue
                n = _text(spec.child_by_field_name("name"))
                alias_node = spec.child_by_field_name("alias")
                a = _text(alias_node) if alias_node is not None else n
                if source is None and (types or any(c.type == "type" for c in spec.children)):
                    self.m.as_types.add(a)
                if source is not None:
                    if a != n or n == "default":  # renames only: same-name re-exports resolve to the definition
                        self.m.reexports.append((a, _string_value(source), n))
                elif a == "default":
                    self.m.default = n
                elif a == n:
                    self.m.exported.add(n)
                else:
                    self.m.aliases[a] = n

    def commonjs(self, st: Node) -> None:
        # module.exports = { … } is a CommonJS config file's default export
        e = st.named_children[0] if st.named_children else None
        if e is None or e.type != "assignment_expression":
            return
        left = e.child_by_field_name("left")
        if left is not None and _text(left).replace(" ", "") == "module.exports":
            right = _unwrap(e.child_by_field_name("right"))
            kind = FUNCTION if right is not None and right.type in FUNC_VALUES else CONSTANT
            self.add("default", kind, st)
            if right is not None and kind == CONSTANT:
                self.keys(right, "default", 1, [0])
            self.m.default = "default"

    def declaration(self, decl: Node, *, wrapper: Node | None, default: bool, decorators: list[Node], scope: str = "") -> None:
        t = decl.type
        prefix = (("export",) if wrapper is not None else ()) + (("default",) if default else ())
        show = wrapper if wrapper is not None else decl
        q: Callable[[str], str] = lambda n: f"{scope}{n}"
        if t == "ambient_declaration":
            for inner in decl.named_children:
                if inner.type in _DECLS and (self.apart or inner.type not in ("internal_module", "module")):
                    self.declaration(inner, wrapper=wrapper, default=default, decorators=decorators, scope=scope)
            return
        name = self.name(decl)
        if t in ("function_declaration", "generator_function_declaration", "function_signature"):
            if name:
                self.add(q(name), FUNCTION, decl, show=show, prefix=prefix, decorators=decorators, sig=[decl])
                if not scope:
                    self.locals(decl.child_by_field_name("body"), name)
                if default and not scope:
                    self.m.default = name
        elif t in ("class_declaration", "abstract_class_declaration"):
            if name:
                decos = decorators + [c for c in decl.children if c.type == "decorator"]
                self.add(q(name), CLASS, decl, show=show, prefix=prefix, decorators=decos, sig=[decl], shell=True)
                self.class_body(decl.child_by_field_name("body"), q(name))
                if default and not scope:
                    self.m.default = name
        elif t == "interface_declaration":
            if name:
                self.add(q(name), INTERFACE, decl, show=show, prefix=prefix)
                self.type_members(decl.child_by_field_name("body"), q(name))
        elif t == "type_alias_declaration":
            if name:
                self.add(q(name), TYPE, decl, show=show, prefix=prefix)
                v = decl.child_by_field_name("value")
                if v is not None and v.type == "object_type":
                    self.type_members(v, q(name))
        elif t == "enum_declaration":
            if name:
                self.add(q(name), ENUM, decl, show=show, prefix=prefix)
                body = decl.child_by_field_name("body")
                for c in (body.named_children if body is not None else ()):
                    n = self.name(c) if c.type == "enum_assignment" else (_text(c) if c.type == "property_identifier" else None)
                    if n:
                        self.add(f"{q(name)}.{n}", ATTRIBUTE, c)
        elif t in ("lexical_declaration", "variable_declaration"):
            kind_tok = _text(decl.child_by_field_name("kind")) if decl.child_by_field_name("kind") is not None else "var"
            for d in decl.named_children:
                if d.type != "variable_declarator":
                    continue
                nm = d.child_by_field_name("name")
                if nm is None or nm.type != "identifier":
                    continue  # destructuring binds no single symbol
                n = _text(nm)
                v = _unwrap(d.child_by_field_name("value"))
                if v is not None and v.type in FUNC_VALUES:
                    self.add(q(n), FUNCTION, d, show=show, prefix=prefix + (kind_tok,), sig=[d, v])
                    if not scope:
                        self.locals(v.child_by_field_name("body"), q(n))
                elif v is not None and v.type == "class":
                    self.add(q(n), CLASS, d, show=show, prefix=prefix + (kind_tok,), sig=[v], shell=True)
                    self.class_body(v.child_by_field_name("body"), q(n))
                else:
                    self.add(q(n), CONSTANT, d, show=show, prefix=prefix + (kind_tok,))
                    if v is not None:
                        self.keys(v, q(n), 1, [0])
        elif t in ("internal_module", "module") and self.apart:
            named = decl.child_by_field_name("name")
            if named is not None and named.type != "string":  # `declare module "x"` says what is in another module
                ambient = decl.parent is not None and decl.parent.type == "ambient_declaration"
                self.m.spaces.append(Space("".join(t for t in tokens([named]) if t[0] not in "()"), decl, wrapper is not None, ambient))
        elif t in ("internal_module", "module"):
            if name and not scope:
                self.add(name, NAMESPACE, decl, show=show, prefix=prefix)
                body = decl.child_by_field_name("body")
                for st in (body.named_children if body is not None else ()):
                    member = st.child_by_field_name("declaration") if st.type == "export_statement" else st
                    if member is not None and member.type in _DECLS:
                        self.declaration(member, wrapper=None, default=False, decorators=[], scope=f"{name}.")

    # members ---------------------------------------------------------------

    def locals(self, body: Node | None, owner: str) -> None:
        """Closures: functions declared directly in a top-level function's body (one level)."""
        if body is None or body.type != "statement_block":
            return
        for st in body.named_children:
            if st.type in ("function_declaration", "generator_function_declaration"):
                n = self.name(st)
                if n:
                    self.add(f"{owner}.{n}", LOCAL, st, sig=[st])
            elif st.type == "lexical_declaration":
                kt = _text(st.child_by_field_name("kind")) if st.child_by_field_name("kind") is not None else "const"
                for d in st.named_children:
                    nm = d.child_by_field_name("name") if d.type == "variable_declarator" else None
                    v = _unwrap(d.child_by_field_name("value")) if nm is not None else None
                    if nm is not None and nm.type == "identifier" and v is not None and v.type in FUNC_VALUES:
                        self.add(f"{owner}.{_text(nm)}", LOCAL, d, prefix=(kt,), sig=[d, v])

    def class_body(self, body: Node | None, cls: str) -> None:
        if body is None:
            return
        pending: list[Node] = []
        for c in body.named_children:
            t = c.type
            if t == "decorator":
                pending.append(c)
                continue
            if t in ("method_definition", "method_signature", "abstract_method_signature"):
                n = self.name(c)
                if n:
                    # a get/set accessor is a property to its readers, so it is an attribute
                    accessor = any(x.type in ("get", "set") for x in c.children)
                    self.add(f"{cls}.{n}", ATTRIBUTE if accessor else METHOD, c, decorators=pending, sig=[c])
                    if n == "constructor":
                        self.parameter_properties(c, cls)
            elif t == "public_field_definition":
                n = self.name(c)
                if n:
                    self.add(f"{cls}.{n}", ATTRIBUTE, c, decorators=pending + [d for d in c.children if d.type == "decorator"])
            pending = []

    def parameter_properties(self, ctor: Node, cls: str) -> None:
        params = ctor.child_by_field_name("parameters")
        for p in (params.named_children if params is not None else ()):
            if p.type not in ("required_parameter", "optional_parameter"):
                continue
            if not any(c.type in ("accessibility_modifier", "readonly", "override_modifier") for c in p.children):
                continue
            pat = p.child_by_field_name("pattern")
            if pat is not None and pat.type == "identifier":
                self.add(f"{cls}.{_text(pat)}", ATTRIBUTE, p)

    def type_members(self, body: Node | None, owner: str) -> None:
        if self.apart:
            return  # part of the signature of the whole, also beside a class or a constant of that name
        for c in (body.named_children if body is not None else ()):
            if c.type in ("property_signature", "method_signature"):
                n = self.name(c)
                if n:
                    self.add(f"{owner}.{n}", ATTRIBUTE if c.type == "property_signature" else METHOD, c,
                             sig=[c] if c.type == "method_signature" else [])

    def keys(self, value: Node | None, prefix: str, depth: int, budget: list[int]) -> None:
        obj = _object_of(value)
        if obj is None:
            return
        for c in obj.named_children:
            if budget[0] >= MAX_KEYS:
                return
            if c.type == "pair":
                k = c.child_by_field_name("key")
                if k is None:
                    continue
                kt = _string_value(k) if k.type == "string" else _text(k) if k.type == "property_identifier" else None
                if not kt or not _IDENT.match(kt):
                    continue
                budget[0] += 1
                self.add(f"{prefix}.{kt}", KEY, c)
                if depth < MAX_KEY_DEPTH:
                    self.keys(c.child_by_field_name("value"), f"{prefix}.{kt}", depth + 1, budget)
            elif c.type in ("method_definition", "shorthand_property_identifier"):
                n = self.name(c) if c.type == "method_definition" else _text(c)
                if n and _IDENT.match(n):
                    budget[0] += 1
                    self.add(f"{prefix}.{n}", KEY, c, sig=[c] if c.type == "method_definition" else [])


def _import_alias(decl: Node) -> tuple[Node, Node] | None:
    """`S` and `Other.S` of `import S = Other.S`."""
    parts = [c for c in decl.named_children if c.type != "comment"] if decl.type == "import_alias" else []
    return (parts[0], parts[-1]) if len(parts) > 1 else None


def _others(decl: Node) -> dict[str, ApiSignature]:
    """What an `export` says that isn't a symbol to notes: `export import S = Other.S`, and `a` and `c` of `export const { a, b: c } = d`."""
    if alias := _import_alias(decl):
        return {_text(alias[0]): ApiSignature("|".join(tokens([decl])), _collapse(_text(decl)))}
    out: dict[str, ApiSignature] = {}
    for d in decl.named_children:
        pattern = d.child_by_field_name("name") if d.type == "variable_declarator" else None
        if pattern is not None and pattern.type != "identifier":
            out |= {n: ApiSignature(_const_key(d), f"{_text(decl.children[0])} {n}, of {_collapse(_text(pattern))}") for n in _bound(pattern)}
    return out


def _bound(pattern: Node) -> Iterator[str]:
    """The names that a destructuring pattern binds."""
    if pattern.type in ("identifier", "shorthand_property_identifier_pattern"):
        yield _text(pattern)
    elif pattern.type in ("assignment_pattern", "object_assignment_pattern"):
        yield from _bound(pattern.child_by_field_name("left") or pattern.named_children[0])
    elif pattern.type == "pair_pattern":
        yield from _bound(pattern.child_by_field_name("value") or pattern.named_children[-1])
    elif pattern.type in ("object_pattern", "array_pattern", "rest_pattern"):
        for c in pattern.named_children:
            yield from _bound(c)


def _object_of(n: Node | None) -> Node | None:
    """The object literal a value is, or configures: `{…}`, `{…} as const satisfies X`, `defineConfig({…})`,
    `z.object({…}).strict()` (the innermost call in a chain whose first argument is an object)."""
    n = _unwrap(n)
    for _ in range(8):
        if n is None:
            return None
        if n.type == "object":
            return n
        if n.type != "call_expression":
            return None
        args = n.child_by_field_name("arguments")
        first = next((a for a in (args.named_children if args is not None else ()) if a.type != "comment"), None)
        first = _unwrap(first)
        if first is not None and first.type == "object":
            return first
        fn = n.child_by_field_name("function")
        n = _unwrap(fn.child_by_field_name("object")) if fn is not None and fn.type == "member_expression" else None
    return None


# --- canonical form ----------------------------------------------------------

_QUOTES = frozenset({'"', "'"})
_CLOSERS = frozenset({")", "]", "}", ">"})


def _next_real(kids: Sequence[Node], i: int) -> Node | None:
    for j in range(i + 1, len(kids)):
        if kids[j].type != "comment":
            return kids[j]
    return None


def tokens(nodes: Iterable[Node]) -> list[str]:
    """The structure and tokens of `nodes`, insensitive to comments, whitespace, quote style, optional
    semicolons, trailing commas and redundant parentheses. Grouping survives: the inner expression is a
    subtree of its own, so `(a + b) * c` and `a + b * c` stay different."""
    out: list[str] = []
    stack: list[Node | str] = list(reversed(list(nodes)))
    while stack:
        n = stack.pop()
        if isinstance(n, str):
            out.append(n)
            continue
        t = n.type
        if t == "comment":
            continue
        if t == "parenthesized_expression":
            inner = [c for c in n.named_children if c.type != "comment"]
            if len(inner) == 1:
                stack.append(inner[0])
                continue
        if t == "jsx_expression" and all(c.type == "comment" for c in n.named_children):
            continue  # {/* a JSX comment */}
        if n.child_count == 0:
            if t in _QUOTES or t == ";":
                continue
            s = _text(n)
            if t == "jsx_text":
                s = _jsx_text(s)
                if not s:
                    continue
            out.append(s)
            continue
        if t == "string":
            out.append("S:" + _string_value(n))
            continue
        out.append("(" + t)
        stack.append(")")
        kids = n.children
        keep = [c for i, c in enumerate(kids)
                if not (c.type == "," and ((nx := _next_real(kids, i)) is None or nx.type in _CLOSERS))]
        stack.extend(reversed(keep))
    return out


def _jsx_text(s: str) -> str:
    """JSX text as React renders it: whitespace that contains a line break disappears (lines are trimmed
    and joined with one space), other runs become one space. So reflowing text is formatting, but
    `<b>x</b> y` and `<b>x</b>y` stay different."""
    lines = s.split("\n")
    kept = []
    for i, line in enumerate(lines):
        if i > 0:
            line = line.lstrip()
        if i < len(lines) - 1:
            line = line.rstrip()
        if line:
            kept.append(line)
    return re.sub(r"[ \t]+", " ", " ".join(kept))


def _digest(parts: list[str]) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


def _fields_except(n: Node, skip_fields: frozenset[str] = frozenset({"body"}),
                   skip_types: frozenset[str] = frozenset({"decorator", "comment"})) -> list[Node]:
    out = []
    for i, c in enumerate(n.children):
        if n.field_name_for_child(i) in skip_fields or c.type in skip_types:
            continue
        out.append(c)
    return out


def _signature(d: Decl) -> list[str]:
    """Signature tokens: name, type parameters, parameters, return type, modifiers; a class's head; an
    Astro component's Props. Bodies are excluded."""
    parts: list[str] = []
    for n in d.sig_nodes:
        if n.type == "variable_declarator":  # const f: FC<P> = …  — the annotation is part of the signature
            ann = n.child_by_field_name("type")
            parts += ["T"] + (tokens([ann]) if ann is not None else [])
        elif n.type in ("class_declaration", "abstract_class_declaration", "class"):
            parts += tokens(_fields_except(n))
        elif d.kind == COMPONENT:
            parts += tokens([n])
        else:
            parts += tokens(_fields_except(n))
    return parts


def _shell(d: Decl) -> list[str]:
    """A class's shell: head, decorators, fields with their types and initialisers, method names and
    modifiers — not method bodies or parameters (a note that names the class, not the method, doesn't
    depend on them; same rule as the Python class shell)."""
    parts = list(d.prefix) + [p for dn in d.decorators for p in tokens([dn])] + _signature(d)
    # The class node is a signature node (a declaration, or the `class` expression of a const or of an
    # anonymous default export); its body holds the members.
    classes = [n for n in d.sig_nodes if n.type in ("class_declaration", "abstract_class_declaration", "class")]
    for node in classes:
        body = node.child_by_field_name("body")
        for c in (body.named_children if body is not None else ()):
            t = c.type
            if t in ("method_definition", "method_signature", "abstract_method_signature"):
                parts += ["M"] + tokens(_fields_except(c, frozenset({"body", "parameters", "return_type", "type_parameters"})))
                if _name(c) == "constructor":
                    params = c.child_by_field_name("parameters")
                    for p in (params.named_children if params is not None else ()):
                        if any(x.type in ("accessibility_modifier", "readonly", "override_modifier") for x in p.children):
                            parts += tokens([p])
            elif t in ("public_field_definition", "class_static_block", "index_signature", "decorator"):
                parts += tokens([c])
    return parts


def _payload(d: Decl, full: bool) -> list[str]:
    if d.shell and not full:
        return _shell(d)
    return list(d.prefix) + [p for dn in d.decorators for p in tokens([dn])] + tokens(d.nodes) + list(d.extra)


def find(path: str, source: str | None, qualname: str) -> Decl | None:
    m = module(path, source)
    if m is None or not m.ok:
        return None
    d = m.decls.get(qualname)
    if d is None and qualname in m.aliases:
        d = m.decls.get(m.aliases[qualname])
    return d


def _member(path: str, source: str | None, qualname: str, *, full: bool = False) -> str | None:
    """`full`: with what is inside a class's methods, which a mention of the class doesn't depend on."""
    d = find(path, source, qualname)
    return _digest(_payload(d, full)) if d is not None else None


def _signature_hash(path: str, source: str | None, qualname: str) -> str:
    d = find(path, source, qualname)
    return _digest(_signature(d)) if d is not None and d.sig_nodes else ""


# --- the exported API --------------------------------------------------------

_NO_BODY = (INTERFACE, TYPE, ENUM)
_DECLARATION_FILE = re.compile(r"\.d(\.\w+)?\.[cm]?ts$")


def _is_private(d: Decl) -> bool:
    return any(c.type == "accessibility_modifier" and _text(c) == "private" for c in d.nodes[0].children)


def _api_key(d: Decl) -> str:
    if d.kind in _NO_BODY:
        return "|".join(_payload(d, full=True))
    if d.kind == COMPONENT:  # an Astro component's API is its Props
        return "|".join(_signature(d))
    if d.kind == ATTRIBUTE:  # a field: name, modifiers, type; not its initial value
        return "|".join(tokens(_fields_except(d.nodes[0], frozenset({"value"}))))
    if d.kind == CONSTANT:
        return _const_key(d.nodes[0])
    return "|".join(list(d.prefix) + _signature(d))


def _const_key(n: Node) -> str:
    ann = n.child_by_field_name("type") if n.type == "variable_declarator" else None
    return "const:" + ("|".join(tokens([ann])) if ann is not None else "")


def _api_text(m: Module, d: Decl) -> str:
    """The signature as written, whitespace collapsed: the declaration up to its body or initial value."""
    if d.kind == COMPONENT:
        props = m.decls.get("Props")
        return "Props " + _collapse(_text(props.nodes[0])) if props else "(no Props)"
    node = d.nodes[-1]
    stop = None
    if d.kind not in _NO_BODY:
        target = node
        if node.type == "variable_declarator":
            v = _unwrap(node.child_by_field_name("value"))
            if d.kind == FUNCTION and v is not None and v.type in FUNC_VALUES:
                target = v
            else:
                stop = node.child_by_field_name("value")
        body = target.child_by_field_name("body") if stop is None else None
        stop = body if body is not None else stop
        if stop is None and d.kind == ATTRIBUTE:
            stop = node.child_by_field_name("value")
    end = stop.start_byte if stop is not None else node.end_byte
    text = m.source[node.start_byte:end].decode("utf-8", "replace").rstrip(" =\n\t")
    if node.type == "variable_declarator":
        text = " ".join(t for t in d.prefix if t in ("const", "let", "var")) + " " + text
    return _collapse(text)


def _surface(m: Module, ambient: bool, inside: bool = False) -> dict[str, ApiSignature]:
    """What a module exports, or a namespace (`inside`), by the name it has there. Where nothing runs (`ambient`) that is all of it, with
    the word `export` or without, unless a list says what is. (A file that is no module exports nothing: all of it is global.) A type, a
    value and a namespace can share a name. Each is exported or not by itself, but an `export { V }` or an `export default V` means all of
    them, and an `export type { V }` the types, if there is one."""
    every = ambient and not m.listed and (inside or m.linked)
    listed: dict[str, set[str]] = {}  # local name → those that a clause exports it under (`export { helper as util }` exports `util`)
    for local in m.exported:
        listed.setdefault(local, set()).add(local)
    for alias, local in m.aliases.items():
        listed.setdefault(local, set()).add(alias)
    inline = any("default" in d.prefix for (q, _, _), d in m.parts.items() if q == m.default)  # `export default function V`, which means only that
    by_default: set[str] = set()  # local names of what is only the default export

    def names(local: str, words: Collection[str]) -> dict[str, bool]:
        """The names that something is exported under, each with whether only its types are. `words`: those before its declaration."""
        by_name = (every or "export" in words) and "default" not in words
        out = {n: n in m.as_types for n in listed.get(local, ())} | ({local: False} if by_name else {})
        if local not in out and ("default" in words or local == m.default and not inline):
            by_default.add(local)
            out[local] = "default" in m.as_types
        return out

    out: dict[str, ApiSignature] = {}
    classes = {q: d.prefix for (q, kind, _), d in m.parts.items() if kind == CLASS and "." not in q}
    types = {*classes, *(q for q, kind, _ in m.parts if kind in _NO_BODY)}
    for (q, kind, _), d in m.parts.items():
        top, _, rest = q.partition(".")
        if kind in (LOCAL, KEY) or rest and (top not in classes or rest.startswith("#") or _is_private(d)):
            continue  # an enum's members are part of the enum's own signature
        sig = ApiSignature(_api_key(replace(d, prefix=tuple(p for p in d.prefix if p not in ("export", "default")))), _api_text(m, d))
        for name, as_type in names(top, classes[top] if rest else d.prefix).items():
            if as_type and kind in (FUNCTION, CONSTANT) and top in types:
                continue
            full = f"{name}.{rest}" if rest else name
            out[full] = _together(out.get(full), sig)
    for s in m.spaces:
        for name in names(s.name.partition(".")[0], ("export",) if s.exported else ()):
            for q, sig in _space(m, s, ambient or s.ambient).items():
                full = f"{name}.{q}" if q else name
                out[full] = _together(out.get(full), sig)
    # An `import { V }` finds no default export, so to become one is a change, however it is written.
    return out | {n: ApiSignature(f"default|{out[n].key}", f"default {out[n].text}") for n in by_default & out.keys() - {"default"}}


def _space(m: Module, s: Space, ambient: bool) -> dict[str, ApiSignature]:
    """What one declaration of a namespace exports, and under "" the namespace itself. That is only its name: each thing in it has a
    signature of its own."""
    name, _, rest = s.name.partition(".")
    inner = Module(ok=True, source=m.source)
    body = s.node.child_by_field_name("body")
    if rest:
        inner.spaces.append(Space(rest, s.node, True, ambient))
    elif body is not None:
        _Walker(inner, apart=True).program(body)
        if inner.default:  # a module lists it under its own name, and a namespace has it as `default`
            inner.aliases["default"], inner.default = inner.default, None
    out = {"": ApiSignature("", f"namespace {name}"), **_surface(inner, ambient, inside=True)}
    for q, sig in inner.others.items():
        out[q] = _together(out.get(q), sig)
    # What a list has from outside of the namespace is all that can be said of it here.
    for local in inner.exported:
        out.setdefault(local, ApiSignature(local, f"export {{ {local} }}"))
    for alias, local in inner.aliases.items():
        out.setdefault(alias, ApiSignature(local, f"export {{ {local} as {alias} }}"))
    return out


def _together(a: ApiSignature | None, b: ApiSignature) -> ApiSignature:
    """Two declarations under one name: a value and a type, a class and a namespace, or an interface in two blocks of one namespace."""
    if a is None or not a.key:
        return b
    return ApiSignature(f"{a.key}|{b.key}", _collapse(f"{a.text}; {b.text}")) if b.key else a


def _collapse(s: str, limit: int = 300) -> str:
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


# --- how modules name each other ---------------------------------------------


def file_for(base: str, files: Collection[str]) -> str | None:
    base = base.removeprefix("./")
    if base in files:
        return base
    stem = re.sub(r"\.(m|c)?jsx?$", "", base)
    if stem != base:  # import './x.js' resolves to x.ts
        for e in (".ts", ".tsx", ".mts", ".cts"):
            if stem + e in files:
                return stem + e
    for e in EXTS:
        if base + e in files:
            return base + e
    for e in EXTS:
        if f"{base}/index{e}" in files:
            return f"{base}/index{e}"
    return None


def alias_targets(spec: str, path_aliases: Aliases) -> list[str]:
    out = []
    for pattern, targets in path_aliases:
        if pattern.endswith("*"):
            if spec.startswith(pattern[:-1]):
                rest = spec[len(pattern) - 1:]
                out += [t[:-1] + rest if t.endswith("*") else t for t in targets]
        elif spec == pattern:
            out += [t for t in targets]
    return out


# --- tsconfig ----------------------------------------------------------------


def path_aliases(read: Callable[[str], str | None]) -> list[tuple[str, list[str]]]:
    """tsconfig/jsconfig `compilerOptions.paths`, made repo-relative through `baseUrl`, following
    `extends` within the repository. `read(path)` returns a file's text or None."""
    for root_cfg in ("tsconfig.json", "jsconfig.json"):
        txt = read(root_cfg)
        if txt is None:
            continue
        seen: set[str] = set()
        cfg_path: str | None = root_cfg
        merged_paths: tuple[dict[str, object], str] | None = None
        base_url: str | None = None
        while cfg_path and cfg_path not in seen:
            seen.add(cfg_path)
            try:
                data = jsonc_loads(txt)
            except (ValueError, RecursionError):
                break
            if not isinstance(data, dict):
                break
            opts = data.get("compilerOptions")
            opts = opts if isinstance(opts, dict) else {}
            here = posixpath.dirname(cfg_path)
            if base_url is None and isinstance(opts.get("baseUrl"), str):
                base_url = posixpath.normpath(posixpath.join(here, opts["baseUrl"]))
            if merged_paths is None and isinstance(opts.get("paths"), dict):
                merged_paths = (opts["paths"], here)
            ext = data.get("extends")
            cfg_path = None
            if isinstance(ext, str) and ext.startswith("."):
                cfg_path = posixpath.normpath(posixpath.join(here, ext if ext.endswith(".json") else ext + ".json"))
                txt = read(cfg_path)
                if txt is None:
                    break
        if not merged_paths:
            return []
        paths, here = merged_paths
        base = base_url if base_url is not None else here
        out = []
        for pattern, targets in paths.items():
            if isinstance(targets, list):
                out.append((pattern, [posixpath.normpath(posixpath.join(base, t)).removeprefix("./")
                                      for t in targets if isinstance(t, str)]))
        return out
    return []


# --- the backend -------------------------------------------------------------


class TypeScriptBackend(ModuleLinkingBackend, WholeFileBackend, ApiSurfaceBackend):
    name = "typescript"
    extensions: tuple[str, ...] = EXTS
    is_code = True
    unparseable_is_changed = False

    def is_excluded(self, path: str) -> bool:
        return excluded(path, web=True)

    def should_index(self, path: str) -> bool:
        return True

    def drift_target(self, s: Symbol) -> str:
        return f"{s.path}#{s.top_level_name}" if s.path.endswith(DRIFT_SYMBOL_EXTS) and s.top_level_name != "default" else s.path

    def parses(self, path: str, source: str | None) -> bool:
        m = module(path, source)
        return m is not None and m.ok

    def extract_file(self, path: str, source: str) -> ExtractedFile:
        m = module(path, source)
        if m is None:
            return ExtractedFile()
        symbols = (Symbol(path, d.qualname, d.kind, d.lineno, d.end_lineno, tuple(_text(x) for x in d.decorators)) for d in m.decls.values())
        return ExtractedFile(tuple(symbols), m.default, dict(m.aliases), tuple(m.reexports))

    def symbol_source(self, path: str, source: str | None, qualname: str) -> str | None:
        d = find(path, source, qualname)
        m = module(path, source)
        if d is None or m is None:
            return None
        if d.kind == COMPONENT:  # the whole component: was/now and "unchanged" must see the template too
            return m.full
        return m.source[d.span[0]:d.span[1]].decode("utf-8", "replace")

    def member_hash(self, path: str, source: str | None, qualname: str) -> str | None:
        h = _member(path, source, qualname)
        return "ts1:" + h if h else None

    def decorator_hash(self, path: str, source: str | None, top_level_name: str) -> str:
        d = find(path, source, top_level_name)
        return _digest([p for dn in d.decorators for p in tokens([dn])]) if d is not None and d.decorators else ""

    def classify(self, path: str, old: str | None, new: str | None, qualname: str) -> Change:
        def kind() -> str:
            if _signature_hash(path, old, qualname) != _signature_hash(path, new, qualname):
                return SIGNATURE
            if self.decorator_hash(path, old, qualname) != self.decorator_hash(path, new, qualname):
                return DECORATOR
            return COMMENT_ONLY if _member(path, old, qualname, full=True) == _member(path, new, qualname, full=True) else BODY

        return compare(self, path, old, new, qualname, kind)

    # modules that import each other

    def default_alias(self, path: str) -> str | None:
        """The name a default export is imported under: its file's stem (`Header.tsx` → `Header`), or the
        folder's for an index module (`components/index.ts` → `components`)."""
        stem = posixpath.basename(path)
        stem = stem[: stem.rfind(".")] if stem.endswith(EXTS) else stem
        if stem == "index" and not path.endswith(ASTRO_EXTS):
            stem = posixpath.basename(posixpath.dirname(path))
        return stem if _IDENT.match(stem) else None

    def path_aliases(self, read: Callable[[str], str | None]) -> list[tuple[str, list[str]]]:
        return path_aliases(read)

    def path_forms(self, path: str, aliases: Aliases) -> list[str]:
        """`@/components/Header`, `src/world/world`, `src/components`."""
        out: list[str] = []
        for base in (path, *alias_targets(path, aliases)):
            if base != path:
                out.append(base)
            if not posixpath.splitext(base)[1]:
                out += [base + e for e in EXTS] + [f"{base}/index{e}" for e in EXTS]
        return out

    def resolve_specifier(self, from_path: str, spec: str, files: Collection[str], aliases: Aliases) -> str | None:
        """Relative paths, tsconfig `paths` aliases, extensionless and `index` forms, and the ESM-in-TS convention
        of importing `./x.js` for `./x.ts`."""
        bases = [posixpath.normpath(posixpath.join(posixpath.dirname(from_path), spec))] if spec.startswith(".") else alias_targets(spec, aliases)
        return next((hit for base in bases if (hit := file_for(base, files))), None)

    # whole files

    def file_hash(self, path: str, source: str | None) -> str | None:
        m = module(path, source)
        if m is None or not m.ok:
            return None
        from_tree = tokens([_parser(_grammar(path)).parse(m.source).root_node])
        extra = list(m.decls["default"].extra) if path.endswith(ASTRO_EXTS) and "default" in m.decls else []
        return _digest(from_tree + extra)

    # the exported API

    def exported_api(self, path: str, source: str) -> dict[str, ApiSignature]:
        m = module(path, source, apart=True)
        return _surface(m, bool(_DECLARATION_FILE.search(path))) if m is not None and m.ok else {}


BACKEND = TypeScriptBackend()
