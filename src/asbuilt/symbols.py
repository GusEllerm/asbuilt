"""Symbol index at a git ref (Python, TypeScript/JavaScript, Astro, JSON config keys), and
mention → symbol resolution.

Resolution rules (Implementation Plan §4.2):
  1. path mentions → the file (and symbol if `path#Sym`); a TS/JS/Astro module path → its default export
  2. exact qualname (TS: also export aliases, re-export renames and a default export's file name)
  3. the note's own module
  4. unique top-level name under src/, else unique method name
  5. several in one file → all of them (superset: over-flags, never a false fresh)
  6. in several files → the one file the note names by path, or that the name meant when the note was
     stamped, if it is one of them
  7. still in several files → ambiguous: binds nothing, and the commit says how to qualify it (P43)
  8. nothing → unresolved
drift anchors top-level symbols in .py, .ts and .js only, so `drift_target` is `path#<top_level_name>`
there and the whole file elsewhere; the qualname is kept for narrowing (member hashes) later.
"""

from __future__ import annotations

import ast
import posixpath
import re
import subprocess
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from . import config, configkeys, gitx, names, ts
from .mentions import CAPS, DOTTED, PATH, Mention, mentions

FUNCTION, CLASS, METHOD, ATTRIBUTE, CONSTANT, FILE = "function", "class", "method", "attribute", "constant", "file"
INTERFACE, TYPE, ENUM, NAMESPACE, KEY, COMPONENT, LOCAL = ts.INTERFACE, ts.TYPE, ts.ENUM, ts.NAMESPACE, ts.KEY, ts.COMPONENT, ts.LOCAL
CODE_EXTS = (".py",) + ts.EXTS  # files whose path mention names a module, not a config file


def is_code(path: str) -> bool:
    return path.endswith(CODE_EXTS)


# Files a path mention never binds: media, fonts, archives and lockfiles (no claim about the code lives
# in an image's bytes or a lockfile's churn). Notes inside the vault never bind either (a note naming
# another note is a link: stamp checks that). Everything else that is not code (config, styles, scripts,
# Markdown outside the vault, which in a plugin is the product: skills, commands) binds the whole file, as
# since run 1; `ignore_paths` takes site content out of scope.
_NEVER_BINDS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".ico", ".bmp", ".tif", ".tiff", ".svg", ".pdf",
                ".mp3", ".mp4", ".wav", ".ogg", ".webm", ".mov", ".woff", ".woff2", ".ttf", ".otf", ".eot",
                ".zip", ".gz", ".tgz", ".tar", ".lock")
_LOCKFILES = frozenset({"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb", "npm-shrinkwrap.json"})


def binds_by_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return not (path.lower().endswith(_NEVER_BINDS) or name in _LOCKFILES)


def _strip_ext(p: str) -> str:
    for e in CODE_EXTS:
        if p.endswith(e):
            return p[: -len(e)]
    return p


@dataclass(frozen=True)
class Symbol:
    path: str  # repo-relative, e.g. src/hpc_bridge/facility/remote.py
    qualname: str  # SshTarget.preauth_command; "" for a whole file
    kind: str
    lineno: int = 0
    end_lineno: int = 0
    decorators: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return self.qualname.rsplit(".", 1)[-1]

    @property
    def top_level_name(self) -> str:
        return self.qualname.split(".", 1)[0]

    @property
    def module(self) -> str:
        """Module path without any leading `…/src/` and the extension: facility/remote.
        Code may live at src/, benchmark/src/, packages/x/src/ — the src segment is not the root.
        A TS `index` module is its folder: components/index.ts → components."""
        p = self.path
        m = re.search(r"(?:^|/)src/", p)
        if m:
            p = p[m.end():]
        if p.endswith(".py"):
            return re.sub(r"\.py$", "", p)
        p = _strip_ext(p)
        return p[: -len("/index")] if p.endswith("/index") and ts.is_ts(self.path) else p

    @property
    def drift_target(self) -> str:
        # drift binds top-level functions/classes; Python constants can't be fingerprinted by it, so a
        # constant binds the whole file and asbuilt hashes the assignment itself (P24). The same holds
        # for everything drift can't fingerprint: TSX/JSX/MJS/Astro, a TS `default`, JSON keys.
        if self.kind == FILE:
            return self.path
        if self.path.endswith(".py"):
            return self.path if self.kind == CONSTANT else f"{self.path}#{self.top_level_name}"
        if self.path.endswith(ts.DRIFT_SYMBOL_EXTS) and self.top_level_name != "default":
            return f"{self.path}#{self.top_level_name}"
        return self.path


@dataclass
class SymbolIndex:
    ref: str
    symbols: list[Symbol] = field(default_factory=list)
    files: set[str] = field(default_factory=set)  # indexed .py files under the roots
    all_files: set[str] = field(default_factory=set)  # every tracked file (for path mentions like pyproject.toml)
    defaults: dict[str, str] = field(default_factory=dict)  # TS/Astro file → qualname of its default export
    lines: dict[str, int] = field(default_factory=dict)  # TS/Astro file → line count (whole-file path anchors)
    path_aliases: list = field(default_factory=list)  # tsconfig `paths`: [(pattern, [targets])]
    ts_files: int = 0
    unavailable: set[str] = field(default_factory=set)  # languages present but not parseable here
    read: Callable[[str], str | None] = lambda path: None  # a file's text at `ref`
    _by_qualname: dict[str, list[Symbol]] = field(default_factory=lambda: defaultdict(list))
    _by_name: dict[str, list[Symbol]] = field(default_factory=lambda: defaultdict(list))
    _at: dict[tuple[str, str], Symbol] = field(default_factory=dict)

    def add(self, s: Symbol) -> None:
        self.symbols.append(s)
        if is_code(s.path):  # config keys are symbols, but their files are not "the code"
            self.files.add(s.path)
        self._by_qualname[s.qualname].append(s)
        self._by_name[s.name].append(s)
        self._at.setdefault((s.path, s.qualname), s)

    def add_alias(self, alias: str, s: Symbol) -> None:
        """Another top-level name for `s` (an export alias, a default export's file name)."""
        if s not in self._by_qualname[alias]:
            self._by_qualname[alias].append(s)

    def at(self, path: str, qualname: str) -> Symbol | None:
        return self._at.get((path, qualname))

    def by_qualname(self, q: str) -> list[Symbol]:
        return list(self._by_qualname.get(q, ()))

    def by_name(self, n: str) -> list[Symbol]:
        return list(self._by_name.get(n, ()))

    def files_matching(self, suffix: str, whole: bool = True, within: Collection[str] | None = None) -> list[str]:
        """The files a path in a note may mean. `whole`: a file at exactly that path is the only one meant.
        `within`: as if there were no other files."""
        while suffix.startswith(("./", "../")):
            suffix = suffix[suffix.index("/") + 1:]
        suffix = suffix.lstrip("/")
        hits = self._suffix_hits(suffix, whole, within)
        if not hits and self.ts_files:
            for alt in self._ts_forms(suffix):  # @/components/Header, src/world/world, src/components
                hits = self._suffix_hits(alt, whole, within)
                if hits:
                    break
        return hits

    def _suffix_hits(self, suffix: str, whole: bool, within: Collection[str] | None) -> list[str]:
        code = is_code(suffix)
        pool = self.files if code else (self.all_files or self.files)
        if whole and suffix in pool:  # `package.json` is the root's, not every package's
            return [suffix]
        # `config.json` in a note is not this tool's own, unless the note says so.
        own = names.in_hidden(suffix)
        hits = sorted(f for f in pool if (f == suffix or f.endswith("/" + suffix)) and (within is None or f in within)
                      and (own or not names.in_hidden(f)))
        if len(hits) > 1 and code:  # prefer real code over test or docs copies
            src = [h for h in hits if not is_excluded(h)]
            hits = src or hits
        return hits

    def _ts_forms(self, suffix: str) -> list[str]:
        bases = [suffix] + ts.alias_targets(suffix, self.path_aliases)
        out: list[str] = []
        for b in bases:
            if b != suffix:
                out.append(b)
            if not posixpath.splitext(b)[1]:
                out += [b + e for e in ts.EXTS] + [f"{b}/index{e}" for e in ts.EXTS]
        return out


# --- building the index ------------------------------------------------------


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, timeout=60
    ).stdout


def _symbols_in_source(path: str, source: str) -> list[Symbol]:
    """Python symbols (TS and JSON go through their own modules in `index`)."""
    try:
        tree = ast.parse(source.removeprefix("\ufeff"))
    except (SyntaxError, ValueError, RecursionError, MemoryError):  # the last two: nested beyond what Python parses
        return []
    out: list[Symbol] = []

    def deco(n: ast.AST) -> tuple[str, ...]:
        return tuple(ast.unparse(d) for d in getattr(n, "decorator_list", ()))

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(Symbol(path, node.name, FUNCTION, node.lineno, node.end_lineno or 0, deco(node)))
        elif isinstance(node, ast.ClassDef):
            out.append(Symbol(path, node.name, CLASS, node.lineno, node.end_lineno or 0, deco(node)))
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.append(
                        Symbol(path, f"{node.name}.{sub.name}", METHOD, sub.lineno, sub.end_lineno or 0, deco(sub))
                    )
                elif isinstance(sub, (ast.Assign, ast.AnnAssign)):  # dataclass fields, class attrs
                    targets = sub.targets if isinstance(sub, ast.Assign) else [sub.target]
                    for t in targets:
                        if isinstance(t, ast.Name):
                            out.append(Symbol(path, f"{node.name}.{t.id}", ATTRIBUTE, sub.lineno, sub.end_lineno or 0))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                if isinstance(t, ast.Name):
                    out.append(Symbol(path, t.id, CONSTANT, node.lineno, node.end_lineno or 0))
    return out


# Directories whose Python is not "the code": tests, environments, build output, vendored copies.
EXCLUDED_SEGMENTS = frozenset({
    "tests", "test", "testing", ".venv", "venv", "env", "node_modules", "build", "dist", "site-packages",
    ".git", ".tox", ".nox", "__pycache__", ".eggs", "examples", "docs", "doc", "scripts",
})


# Further folders and file names that are not "the code" in a JS/TS project. Kept apart from the shared
# set so Python repositories index exactly what they did before.
TS_EXCLUDED_SEGMENTS = frozenset({
    "__tests__", "__mocks__", "e2e", "coverage", "public", "vendor", "playwright-report", "test-results",
    "storybook-static", "out", "tmp", "temp", "scratch", "tools",
})
# test files, stories, and scratch probes (`tmp-find-eq2.mjs` at a repo root defines names like `build`)
_TS_TEST_FILE = re.compile(r"(\.(test|spec|stories|e2e)\.[cm]?[jt]sx?$)|^(tmp|temp|scratch)[-_.]")


def is_excluded(path: str) -> bool:
    parts = path.split("/")
    name = parts[-1]
    if any(p in EXCLUDED_SEGMENTS or p.startswith(".") for p in parts[:-1]):
        return True
    if ts.is_ts(path) or configkeys.is_config(path):
        if any(p in TS_EXCLUDED_SEGMENTS for p in parts[:-1]) or _TS_TEST_FILE.search(name):
            return True
    return name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py" or name == "setup.py"


def left_out(repo: str | Path) -> Callable[[str], str | None]:
    """Why the index doesn't read a file, or None if it does: a function of the file's path."""
    cfg, roots = config.load(repo), code_roots(repo)

    def why(path: str) -> str | None:
        if config.ignored(repo, path, cfg):
            return f"left out by `ignore_paths` in {names.FOLDER}/config.json"
        if roots and is_code(path):
            return None if any(path.startswith(r) for r in roots) else f"outside the `code_roots` in {names.FOLDER}/config.json"
        if (is_code(path) or configkeys.is_config(path)) and is_excluded(path):
            return "tests, `scripts/`, `docs/` and build output are not read as code"
        return None

    return why


def code_roots(repo: str | Path) -> tuple[str, ...] | None:
    """Explicit code roots from .asbuilt/config.json (`code_roots`), else None = discover."""
    roots = config.load(repo).get("code_roots")
    if roots:
        return tuple(r.rstrip("/") + "/" for r in roots)
    return None


def index(repo: str | Path, ref: str = "HEAD", roots: tuple[str, ...] | None = None, *,
          untracked: bool = False) -> SymbolIndex:
    """Index the project's Python at `ref` (or the working tree if ref is "WORKTREE").

    Which files count as code: `roots` if given, else `code_roots` from config, else every tracked
    *.py outside tests, environments, build output and docs — wherever it lives (src/, benchmark/src/,
    a flat package at the root). A note should never be silently unbound because of the layout."""
    repo = Path(repo)
    idx = SymbolIndex(ref=ref)
    roots = roots or code_roots(repo)
    if ref == "WORKTREE" and not (repo / ".git").exists():
        # A checkout-index snapshot (the pre-commit gate) has no .git: walk the files instead.
        all_files = {str(p.relative_to(repo)) for p in repo.rglob("*") if p.is_file()}
    elif ref == "WORKTREE":
        extra = ("--others", "--exclude-standard") if untracked else ()  # not yet committed, not ignored
        all_files = set(gitx.paths(repo, "ls-files", "--cached", *extra)) - set(gitx.paths(repo, "ls-files", "--deleted"))
    else:
        all_files = set(gitx.paths(repo, "ls-tree", "-r", "--name-only", ref))
    cfg = config.load(repo)
    if cfg.get("ignore_paths"):
        all_files = {f for f in all_files if not config.ignored(repo, f, cfg)}
    idx.all_files = all_files
    if roots:
        candidates = [f for f in all_files if any(f.startswith(r) for r in roots)]
    else:
        candidates = [f for f in all_files if not is_excluded(f)]
    listing = "\n".join(sorted(candidates))

    def read(path: str) -> str | None:
        if ref == "WORKTREE":
            p = repo / path
            return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None
        if path not in all_files:
            return None
        return _git(repo, "show", f"{ref}:{path}")

    idx.read = read
    ts_files: dict[str, ts.FileSymbols] = {}
    for path in listing.split("\n"):
        if path.endswith(".py"):
            source = read(path)
            if source is None:
                continue
            idx.files.add(path)
            for s in _symbols_in_source(path, source):
                idx.add(s)
        elif ts.is_ts(path):
            if "typescript" in idx.unavailable:
                continue
            source = read(path)
            if source is None:
                continue
            try:
                fs = ts.file_symbols(path, source)
            except ts.Unavailable:
                idx.unavailable.add("typescript")
                continue
            idx.files.add(path)
            idx.lines[path] = source.count("\n") + 1
            ts_files[path] = fs
            for q, kind, a, b, decos in fs.symbols:
                idx.add(Symbol(path, q, kind, a, b, decos))
    # Config files live at the root whatever the code roots are (wrangler.jsonc, tsconfig.json).
    for path in sorted(f for f in all_files if configkeys.is_config(f) and not is_excluded(f)):
        source = read(path)
        if source is None:
            continue
        for q, line in configkeys.keys(path, source):
            idx.add(Symbol(path, q, KEY, line, line))
    idx.ts_files = len(ts_files)
    if ts_files:
        idx.path_aliases = ts.path_aliases(read)
        _link_ts(idx, ts_files)
    return idx


def _link_ts(idx: SymbolIndex, files: dict[str, ts.FileSymbols]) -> None:
    """Second names for TS symbols: `export { a as b }`, default exports (by `default` and by the file's
    name, which is what `import Header from './Header'` calls it), and renaming re-exports through barrels
    (`export { default as Header } from './Header'`). Same-name re-exports need nothing: a mention
    resolves to the definition, never to the barrel."""
    for path, fs in files.items():
        for alias, local in fs.aliases.items():
            s = idx.at(path, local)
            if s:
                idx.add_alias(alias, s)
        if fs.default and idx.at(path, fs.default):
            idx.defaults[path] = fs.default
    for path, q in idx.defaults.items():
        if not (s := idx.at(path, q)):
            continue
        if q != "default":
            idx.add_alias("default", s)
        stem = ts.default_alias(path)
        if stem and stem != q and not idx.at(path, stem):
            idx.add_alias(stem, s)

    def exported(path: str, name: str, depth: int = 0) -> Symbol | None:
        if depth > 5:
            return None
        fs = files.get(path)
        if fs is None:
            return None
        if name == "default":
            q = idx.defaults.get(path)
            return idx.at(path, q) if q else None
        s = idx.at(path, fs.aliases.get(name, name))
        if s:
            return s
        for alias, spec, orig in fs.reexports:
            if alias == name:
                target = ts.resolve_specifier(path, spec, idx.files, idx.path_aliases)
                return exported(target, orig, depth + 1) if target else None
        return None

    for path, fs in files.items():
        for alias, spec, orig in fs.reexports:
            target = ts.resolve_specifier(path, spec, idx.files, idx.path_aliases)
            s = exported(target, orig) if target else None
            if s and alias != "default":
                idx.add_alias(alias, s)


# --- the note's own module ---------------------------------------------------

_H1 = re.compile(r"^#\s+(.+?)\s*$", re.M)


def module_hints(note_path: str, note_text: str) -> list[str]:
    """Module suffixes a note is 'about', best first: from its H1, then its filename.

    `# facility-remote.py — \\`facility/remote.py\\`` → ["facility/remote.py"]
    `# benchmark/src/gateway.py` → ["benchmark/src/gateway.py"] (a path H1 matches by suffix)
    `# binding` → ["binding.py"];  facility-remote.md → ["facility/remote.py"]
    """
    hints: list[str] = []
    m = _H1.search(note_text)
    if m:
        h1 = m.group(1)
        for span in re.findall(r"`([^`]+)`", h1):
            if span.endswith(CODE_EXTS):
                hints.append(span)
        head = re.split(r"\s+[—–-]\s+|\s+\(|:", h1)[0].strip()
        if re.fullmatch(r"[A-Za-z0-9_./-]+", head):
            hints.append(_stem_to_module(head))
    hints.append(_stem_to_module(Path(note_path).stem))
    out: list[str] = []
    for h in hints:
        if h and h not in out:
            out.append(h)
    return out


def _stem_to_module(stem: str) -> str:
    if stem.endswith(ts.EXTS):  # `# src/components/Header.tsx`: already a file
        return stem
    stem = re.sub(r"\.py$", "", stem)
    # facility-remote → facility/remote ; login_flow_manager stays
    return stem.replace("-", "/") + ".py"


# --- resolution --------------------------------------------------------------

RESOLVED, SUPERSET, CONSTANT_ONLY, UNRESOLVED = "resolved", "superset", "constant", "unresolved"
AMBIGUOUS = "ambiguous"  # the name exists in several files and nothing says which one is meant
MODULE = "name:module"  # nothing but a file has the name


@dataclass(frozen=True)
class Resolution:
    mention: Mention
    status: str
    candidates: tuple[Symbol, ...]
    rule: str

    @property
    def targets(self) -> list[str]:
        return sorted({c.drift_target for c in self.candidates})


def _hint_matches(path: str, h: str) -> bool:
    if not ts.is_ts(path):
        return path == h or path.endswith("/" + h)
    # A TS/Astro module note names a file in any extension, or a folder: `# Modules/world` covers src/world/*.
    base = h[: -len(".py")] if h.endswith(".py") else h
    if base.endswith(CODE_EXTS):
        return path == base or path.endswith("/" + base)
    stem = "/" + _strip_ext(path)
    return stem.endswith("/" + base) or stem.endswith(f"/{base}/index") or f"/{base}/" in "/" + path


def _prefer_module(cands: list[Symbol], hints: list[str]) -> list[Symbol]:
    for h in hints:
        own = [c for c in cands if _hint_matches(c.path, h)]
        if own:
            return own
    return cands


def _named_in(idx: SymbolIndex, files: list[str], name: str) -> list[Symbol]:
    cands = [s for f in files for s in idx.by_qualname(name) if s.path == f]
    # Else a key of a JSON file that isn't indexed as configuration, or that isn't an identifier. In a file that
    # doesn't parse here, nothing says that the key is missing.
    return cands or [Symbol(f, name, KEY) for f in files if configkeys.keyed(f)
                     and (configkeys.member_hash(idx.read(f), name, f) or not configkeys.parses(idx.read(f), f))]


def resolve(m: Mention, idx: SymbolIndex, hints: Sequence[str] = (), *, known: bool = False) -> Resolution:
    """`known`: the mention is known to mean something in these files, so a short name needs no more to go by."""
    hints = list(hints)
    if m.kind == PATH:
        files = idx.files_matching(m.text)
        if not files:
            return Resolution(m, UNRESOLVED, (), "path:no-file")
        if m.symbol == "*":
            cands = [Symbol(f, "", FILE) for f in files]
            return Resolution(m, RESOLVED if len(cands) == 1 else SUPERSET, tuple(cands), "path#*")
        if m.symbol:
            # the file at exactly that path, if it has the name; else any whose path ends that way
            cands = _named_in(idx, files, m.symbol) or _named_in(idx, idx.files_matching(m.text, whole=False), m.symbol)
            if not cands:
                return Resolution(m, UNRESOLVED, (), "path:no-symbol")
            return Resolution(m, RESOLVED if len(cands) == 1 else SUPERSET, tuple(cands), "path#symbol")
        # A path names the file; a TS/JS/Astro module's default export (a component, a defineConfig
        # object) is named too. Whether the whole file binds is stamp's rule (P29: small modules do).
        cands = [c for f in files for c in (idx.at(f, idx.defaults[f]) if f in idx.defaults else None, Symbol(f, "", FILE)) if c]
        rule = "path:default" if any(c.kind != FILE for c in cands) else "path"
        return Resolution(m, RESOLVED if len(files) == 1 else SUPERSET, tuple(cands), rule)

    if m.kind == CAPS:
        cands = [c for c in idx.by_qualname(m.text) if c.kind != KEY]  # a JSON top-level key is not a constant
        if not cands:
            return Resolution(m, UNRESOLVED, (), "caps:no-symbol")
        return Resolution(m, CONSTANT_ONLY, tuple(_prefer_module(cands, hints)), "caps:constant")

    if m.kind == DOTTED:
        head, tail = m.text.rsplit(".", 1)
        cands = idx.by_qualname(m.text)  # Class.method
        rule = "dotted:qualname"
        if not cands and idx.ts_files:  # an exported alias as the head: `config.title`, export { cfg as config }
            first, rest = m.text.split(".", 1)
            cands = [t for s in idx.by_qualname(first) if s.qualname != first
                     for t in [idx.at(s.path, f"{s.qualname}.{rest}")] if t is not None]
            rule = "dotted:alias"
        if not cands:  # module.name, e.g. config._control_settings
            cands = [s for s in idx.by_qualname(tail) if s.module == head or s.module.endswith("/" + head)]
            rule = "dotted:module.name"
        if not cands:  # a key path below its constant: `configuration.pageTitle` → config.configuration.pageTitle
            cands = [s for s in idx.by_name(tail) if s.kind == KEY and s.qualname.endswith("." + m.text)]
            rule = "dotted:key-suffix"
        if not cands:  # Class.member where the class part is an alias, e.g. `app.teardown_task`
            cands = [s for s in idx.by_name(tail) if s.kind in (METHOD, ATTRIBUTE)]
            rule = "dotted:member"
        return _finish(m, cands, hints, rule)

    # NAME
    # top-level function/class/constant; never a config key (`name` is package.json's first key)
    cands = [c for c in idx.by_qualname(m.text) if c.kind != KEY]
    rule = "name:top-level"
    if m.jsx:  # <ProjectCard /> names a component: a TS/Astro top-level symbol, nothing else
        cands = [c for c in cands if ts.is_ts(c.path) and c.kind in (FUNCTION, CLASS, CONSTANT, COMPONENT)]
        return _finish(m, cands, hints, "jsx:component")
    if not cands:
        cands = [s for s in idx.by_name(m.text) if s.kind in (METHOD, ATTRIBUTE)]
        rule = "name:member"
        # A bare, short attribute name (`compute`, `status`) binds to whichever class happens to have
        # that field — the run-1 `attribute-guess` false flags. Require the note's own module for those.
        if not known and cands and all(c.kind == ATTRIBUTE for c in cands) \
                and not m.call and "_" not in m.text and len(m.text) < 8:
            own = _prefer_module(cands, hints)
            cands = own if own is not cands else []
            rule = "name:member:weak"
    if not cands:  # a closure or a config key, by its bare name: only within the note's own module
        pool = [s for s in idx.by_name(m.text) if s.kind in (LOCAL, KEY)]
        own = _prefer_module(pool, hints)
        cands = own if known or own is not pool else []
        rule = "name:local-or-key:own-module" if cands else rule
    if not cands:  # a bare module name: `server`, `login` → the whole file
        files = idx.files_matching(m.text + ".py")
        for e in (ts.EXTS if idx.ts_files and not files else ()):
            files = idx.files_matching(m.text + e)
            if files:
                break
        cands = [Symbol(f, "", FILE) for f in files]
        rule = MODULE if cands else rule
    return _finish(m, cands, hints, rule)


def among(m: Mention, idx: SymbolIndex, names: dict[str, set[str] | None], hints: list[str]) -> Resolution:
    """What a mention means if there were only these names, in these files (None: all of a file's)."""
    return resolve(m, _FilesView(idx, names), hints)  # type: ignore[arg-type]


def _finish(m: Mention, cands: list[Symbol], hints: list[str], rule: str) -> Resolution:
    if not cands:
        return Resolution(m, UNRESOLVED, (), rule + ":none")
    if all(c.kind == CONSTANT for c in cands):
        return Resolution(m, CONSTANT_ONLY, tuple(cands), rule + ":constant")
    cands = [c for c in cands if c.kind != CONSTANT]
    if len(cands) > 1:
        own = _prefer_module(cands, hints)
        if own is not cands:
            cands, rule = own, rule + ":own-module"
    if len({c.drift_target for c in cands}) == 1:
        return Resolution(m, RESOLVED, tuple(cands), rule)
    return Resolution(m, SUPERSET, tuple(cands), rule + ":superset")


def _lang_of(path: str) -> str:
    return "py" if path.endswith(".py") else "ts" if ts.is_ts(path) else "other"


class _LangView:
    """The index seen from a note written about one language: same lookups, other-language symbols
    hidden. In a repository with Python and TypeScript, `nodes` in a note about a Python module means
    the Python attribute, not every TS interface field of that name."""

    def __init__(self, idx: SymbolIndex, lang: str):
        self._idx, self._lang = idx, lang

    def __getattr__(self, name):
        return getattr(self._idx, name)

    def _keep(self, cands: list[Symbol]) -> list[Symbol]:
        return [c for c in cands if _lang_of(c.path) in (self._lang, "other")]

    def by_qualname(self, q: str) -> list[Symbol]:
        return self._keep(self._idx.by_qualname(q))

    def by_name(self, n: str) -> list[Symbol]:
        return self._keep(self._idx.by_name(n))


class _FilesView:
    """The index as if it held only these files, and in each only these names (None: all it defines)."""

    def __init__(self, idx: SymbolIndex, files: dict[str, set[str] | None]):
        self._idx, self._files = idx, files

    def __getattr__(self, name):
        return getattr(self._idx, name)

    def _keep(self, cands: list[Symbol]) -> list[Symbol]:
        return [s for s in cands if s.path in self._files and ((own := self._files[s.path]) is None or s.qualname in own)]

    def by_qualname(self, q: str) -> list[Symbol]:
        return self._keep(self._idx.by_qualname(q))

    def by_name(self, n: str) -> list[Symbol]:
        return self._keep(self._idx.by_name(n))

    def files_matching(self, suffix: str, whole: bool = True) -> list[str]:
        return self._idx.files_matching(suffix, whole=False, within=self._files)


def note_language(idx: SymbolIndex, hints: list[str], first_pass: list[Resolution]) -> str | None:
    """Which language a note is about, in a repository that has more than one: the language of the
    module it is named after, else of at least three quarters (and at least three) of its unambiguous
    mentions. None means no preference."""
    langs_present = {_lang_of(f) for f in idx.files} - {"other"}
    if len(langs_present) < 2:
        return None
    for h in hints:
        langs = {_lang_of(f) for f in idx.files if _hint_matches(f, h)} - {"other"}
        if len(langs) == 1:
            return langs.pop()
        if langs:
            break
    counts = Counter(_lang_of(r.candidates[0].path) for r in first_pass
                     if r.status == RESOLVED and len({_lang_of(c.path) for c in r.candidates}) == 1)
    counts.pop("other", None)
    if counts:
        lang, n = counts.most_common(1)[0]
        if n >= 3 and n >= 0.75 * sum(counts.values()):
            return lang
    return None


def resolve_note(note_path: str, note_text: str, idx: SymbolIndex, ms: list[Mention],
                 before: dict[str, dict[str, set[str]]] | None = None, *, keep: int = 0, files: bool = False, was_text: str | None = None,
                 weigh: Callable[[Resolution], Resolution] | None = None) -> list[Resolution]:
    """`before`: what each mention meant when the note was last stamped (`Stamp.meant()`). `keep`: a mention
    still means that, as long as the code is there, if it was in at most so many files (an ack sets no limit, and keeps
    a bound file whatever `files` says). `files`: whether the bare name of a file binds it. `was_text`: the note before
    the edit that is being stamped; what the edit says about where a name is comes first. `weigh`: what a mention means
    that was bound to nothing, from what the rules make of it."""
    before = _respelled(ms, before or {})
    rs = _resolve_note(note_path, note_text, idx, ms)
    if weigh:
        rs = [r if r.mention.raw in before else weigh(r) for r in rs]
    if keep:
        hints = module_hints(note_path, note_text)
        pointed = _pointed(note_path, note_text, was_text, idx, ms) if was_text is not None else {}
        spelled = {m.symbol or m.text for raw in before for m in mentions(f"`{raw}`") if m.symbol or m.kind == DOTTED}
        rs = [_kept(r, idx, before.get(r.mention.raw, {}), spelled, hints, keep, files, *pointed.get(id(r.mention), ((), ()))) for r in rs]
    return _settle(rs, before)


KEPT = ":kept"


def _respelled(ms: list[Mention], before: dict[str, dict[str, set[str]]]) -> dict[str, dict[str, set[str]]]:
    """`before`, with what `load(path)` meant also under `load(path, strict)` when an edit made one into the other."""
    now = {m.raw for m in ms}
    was: dict[tuple[str, str | None], dict[str, set[str]]] = {}
    for raw in before.keys() - now:
        for m in mentions(f"`{raw}`"):
            for f, meant in before[raw].items():
                was.setdefault((m.text, m.symbol), {}).setdefault(f, set()).update(meant)
    return {**{m.raw: was[m.text, m.symbol] for m in ms if (m.text, m.symbol) in was}, **before}


_BLOCK = re.compile(r"^\s*(?:$|[-*+]\s|\d+[.)]\s|#|\||>|```)")


def _pointed(note_path: str, text: str, was: str, idx: SymbolIndex, ms: list[Mention]) -> dict[int, tuple[Collection[str], Collection[str]]]:
    """Mention (by id) → the files that its paragraph or the note's title names, and those among them that they
    did not name before the edit: "`load()` in `src/a.py`", corrected to `src/b.py`, is about another `load`."""
    old_hints = module_hints(note_path, was)
    hints = [h for h in module_hints(note_path, text)[:-1] if h not in old_hints]
    titled = {f for h in hints for f in idx.files if _hint_matches(f, h)}
    files = lambda m: set(idx.files_matching(m.text)) if m.kind == PATH and not m.symbol else set()
    old = {m.text for m in mentions(was)}
    if not titled and all(m.text in old or not files(m) for m in ms if m.kind == PATH):
        return {}
    block, blocks = 0, []
    for line in text.split("\n"):
        block += bool(_BLOCK.match(line))
        blocks.append(block)
    of = lambda m: blocks[min(m.line, len(blocks)) - 1]
    named: dict[int, set[str]] = {}
    new: dict[int, set[str]] = {}
    for m in ms:
        if found := files(m):
            named.setdefault(of(m), set()).update(found)
            if m.text not in old:
                new.setdefault(of(m), set()).update(found)
    return {id(m): (named.get(of(m), set()) | titled, new.get(of(m), set()) | titled) for m in ms}


def _kept(r: Resolution, idx: SymbolIndex, meant: dict[str, set[str]], spelled: set[str], hints: list[str], keep: int, whole: bool,
          named: Collection[str] = (), new: Collection[str] = ()) -> Resolution:
    """What the mention meant: the same names, else whatever it can mean in the same files. `load()` may have
    been a method: a function of that name that appears next to it, or anywhere else, is not what it meant."""
    here = {f: names for f, names in meant.items() if f in idx.all_files}
    within = lambda files, known: resolve(r.mention, _FilesView(idx, files), hints, known=known)  # type: ignore[arg-type]
    # A name that only the file itself has by now (`checkout()` was the default export of checkout.ts) isn't kept so, unless
    # the file was bound (an ack keeps it whatever the settings are now), or is what the settings bind.
    filed = any("" in names for names in here.values())
    none = lambda own, any_name: (own.status == UNRESOLVED or own.rule.startswith(MODULE)
                                  and not (filed and (whole or keep > 1) or whole and any_name))
    if new and here and r.mention.kind != PATH and not named & here.keys():
        own = within(dict.fromkeys(new), False)
        if not none(own, False) and len({c.path for c in own.candidates}) == 1:
            return Resolution(r.mention, own.status, own.candidates, own.rule + ":named" + KEPT)
    # A stamp may hold all that the note names in a file together, so `Props.reset` among them can be there for a mention that
    # spells it out. Only if nothing else can have been meant by `reset`, and all of it is still there, is that what it means.
    fits = {q for names in here.values() for q in names if q.rsplit(".", 1)[-1] == r.mention.text and not any(("." + q).endswith("." + s) for s in spelled)}
    known = bool(fits) and not filed and all(any(idx.at(f, q) for f in here) for q in fits)
    for files in (here, dict.fromkeys(here)) if here else ():
        own = within(files, known and files is here)
        if none(own, files is not here) or len({c.path for c in own.candidates}) > keep:
            continue
        if files is not here and r.status != UNRESOLVED and not {c.path for c in r.candidates} & here.keys():
            # `run()` was a function, and the only `run` left here is a method: the function is elsewhere now.
            inside = {"." in n for names in here.values() for n in names if n}
            if inside and not inside & {"." in c.qualname for c in own.candidates}:
                continue
        return Resolution(r.mention, own.status, own.candidates, own.rule + KEPT)
    return r


def _settle(rs: list[Resolution], before: dict[str, dict[str, set[str]]]) -> list[Resolution]:
    """A name that several files define means the one it meant before the others appeared, or the one in a
    file the note names by path; otherwise it is ambiguous. (Binding every match asked about each of them,
    and 81% of those questions ended in an ack.)"""
    named = {c.path for r in rs if r.mention.kind == PATH and r.status == RESOLVED for c in r.candidates}
    out = []
    for r in rs:
        if r.status in (SUPERSET, CONSTANT_ONLY) and len({c.path for c in r.candidates}) > 1 and not r.rule.endswith(KEPT):
            raw = r.mention.raw
            for means in (lambda c: c.path in before.get(raw, ()), lambda c: r.mention.kind != PATH and c.path in named):  # noqa: B023  (each is used at once)
                own = tuple(c for c in r.candidates if means(c))
                if len({c.path for c in own}) == 1:
                    status = r.status if r.status == CONSTANT_ONLY else RESOLVED if len({c.drift_target for c in own}) == 1 else SUPERSET
                    r = Resolution(r.mention, status, own, r.rule + ":one-file")
                    break
            else:
                r = Resolution(r.mention, AMBIGUOUS, r.candidates, r.rule)
        out.append(r)
    return out


def _resolve_note(note_path: str, note_text: str, idx: SymbolIndex, ms: list[Mention]) -> list[Resolution]:
    hints = module_hints(note_path, note_text)
    first = [resolve(m, idx, hints) for m in ms]
    lang = note_language(idx, hints, first)
    if lang is None:
        return first
    view = _LangView(idx, lang)
    out = []
    for m, r in zip(ms, first):
        if m.kind != PATH and any(_lang_of(c.path) not in (lang, "other") for c in r.candidates):
            r2 = resolve(m, view, hints)  # type: ignore[arg-type]
            if r2.status != UNRESOLVED:
                r = r2
        out.append(r)
    return out
