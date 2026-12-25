"""Symbol index at a git ref, of what the backends in `langs` find in each file, and mention → symbol resolution.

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
A candidate's `drift_target` is `path#<top_level_name>` where drift can anchor the symbol, and the whole file
elsewhere; the qualname is kept for narrowing (member hashes) later.
"""

from __future__ import annotations

import functools
import hashlib
import re
import subprocess
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config, gitx, langs
from .langs import ATTRIBUTE, CLASS, COMPONENT, CONSTANT, FILE, FUNCTION, KEY, LOCAL, METHOD, Symbol
from .mentions import CAPS, DOTTED, NAME, PATH, Mention, mentions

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


@dataclass
class SymbolIndex:
    ref: str
    symbols: list[Symbol] = field(default_factory=list)
    files: set[str] = field(default_factory=set)  # indexed code files under the roots
    all_files: set[str] = field(default_factory=set)  # every tracked file (for path mentions like pyproject.toml)
    defaults: dict[str, str] = field(default_factory=dict)  # file → qualname of its default export
    lines: dict[str, int] = field(default_factory=dict)  # file → line count, where notes also bind whole files
    linking: list[langs.ModuleLinkingBackend] = field(default_factory=list)  # the languages here whose modules go by other names too
    path_aliases: list[tuple[str, list[str]]] = field(default_factory=list)  # tsconfig `paths`: [(pattern, [targets])]
    unavailable: set[str] = field(default_factory=set)  # languages present but not parseable here
    read: Callable[[str], str | None] = lambda path: None  # a file's text at `ref`
    _by_qualname: dict[str, list[Symbol]] = field(default_factory=lambda: defaultdict(list))
    _by_name: dict[str, list[Symbol]] = field(default_factory=lambda: defaultdict(list))
    _at: dict[tuple[str, str], Symbol] = field(default_factory=dict)

    def add(self, s: Symbol) -> None:
        self.symbols.append(s)
        if langs.is_code(s.path):  # config keys are symbols, but their files are not "the code"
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
        if not hits:  # @/components/Header, src/world/world, src/components
            forms = (f for b in self.linking for f in b.path_forms(suffix, self.path_aliases))
            hits = next((found for f in forms if (found := self._suffix_hits(f, whole, within))), [])
        return hits

    def _suffix_hits(self, suffix: str, whole: bool, within: Collection[str] | None) -> list[str]:
        code = langs.is_code(suffix)
        pool = self.files if code else (self.all_files or self.files)
        if whole and suffix in pool:  # `package.json` is the root's, not every package's
            return [suffix]
        # `config.json` in a note is not this tool's own, unless the note says so.
        own = config.in_hidden(suffix)
        hits = sorted(f for f in pool if (f == suffix or f.endswith("/" + suffix)) and (within is None or f in within)
                      and (own or not config.in_hidden(f)))
        if len(hits) > 1 and code:  # prefer real code over test or docs copies
            src = [h for h in hits if not is_excluded(h)]
            hits = src or hits
        return hits


# --- building the index ------------------------------------------------------


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, timeout=60
    ).stdout


def is_excluded(path: str) -> bool:
    """Whether a file isn't "the code": a test, an example, build output, a vendored copy."""
    b = langs.backend_for(path)
    return b.is_excluded(path) if b else langs.excluded(path)


def left_out(repo: str | Path) -> Callable[[str], str | None]:
    """Why the index doesn't read a file, or None if it does: a function of the file's path."""
    cfg, roots = config.load(repo), code_roots(repo)

    def why(path: str) -> str | None:
        if config.ignored(repo, path, cfg):
            return f"left out by `ignore_paths` in {config.FOLDER}/config.json"
        if roots and langs.is_code(path):
            return None if any(path.startswith(r) for r in roots) else f"outside the `code_roots` in {config.FOLDER}/config.json"
        if (b := langs.backend_for(path)) and b.should_index(path) and b.is_excluded(path):
            return "tests, `scripts/`, `docs/` and build output are not read as code"
        return None

    return why


def code_roots(repo: str | Path, cfg: config.Config | None = None) -> tuple[str, ...] | None:
    """Explicit code roots from .asbuilt/config.json (`code_roots`), else None = discover."""
    return tuple(r.rstrip("/") + "/" for r in (cfg or config.load(repo)).code_roots) or None


def index(repo: str | Path, ref: str = "HEAD", roots: tuple[str, ...] | None = None, *,
          untracked: bool = False) -> SymbolIndex:
    """Index the project's code and configuration at `ref` (or the working tree if ref is "WORKTREE").

    Which files count as code: `roots` if given, else `code_roots` from config, else every tracked
    module outside tests, environments, build output and docs — wherever it lives (src/, benchmark/src/,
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
    if cfg.ignore_paths:
        all_files = {f for f in all_files if not config.ignored(repo, f, cfg)}
    idx.all_files = all_files
    if roots:
        candidates = [f for f in all_files if any(f.startswith(r) for r in roots)]
    else:
        candidates = [f for f in all_files if not is_excluded(f)]

    def read(path: str) -> str | None:
        if ref == "WORKTREE":
            p = repo / path
            return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None
        if path not in all_files:
            return None
        return _git(repo, "show", f"{ref}:{path}")

    idx.read = read
    linked: dict[str, langs.ExtractedFile] = {}
    # Config files live at the root whatever the code roots are (wrangler.jsonc, tsconfig.json).
    settings = [f for f in all_files if (b := langs.backend_for(f)) and not b.is_code and not b.is_excluded(f)]
    for path in (*sorted(filter(langs.is_code, candidates)), *sorted(settings)):
        b = langs.backend_for(path)
        if b is None or not b.should_index(path) or b.name in idx.unavailable or (source := read(path)) is None:
            continue
        try:
            found = b.extract_file(path, source)
        except langs.Unavailable:
            idx.unavailable.add(b.name)
            continue
        if b.is_code:
            idx.files.add(path)
        if langs.whole_file(path):
            idx.lines[path] = source.count("\n") + 1
        if linking := langs.linking(path):
            linked[path] = found
            if linking not in idx.linking:
                idx.linking.append(linking)
        for s in found.symbols:
            idx.add(s)
    idx.path_aliases = [a for linking in idx.linking for a in linking.path_aliases(read)]
    _link(idx, linked)
    return idx


def index_worktree(repo: str | Path) -> SymbolIndex:
    """The index of the files as they are, in a checkout or in a copy of what is staged."""
    return index(repo, "WORKTREE")


def _link(idx: SymbolIndex, files: dict[str, langs.ExtractedFile]) -> None:
    """Second names for symbols of modules that import each other: `export { a as b }`, default exports (by `default`
    and by the file's name, which is what `import Header from './Header'` calls it), and renaming re-exports through
    barrels (`export { default as Header } from './Header'`). Same-name re-exports need nothing: a mention
    resolves to the definition, never to the barrel."""

    def imported(path: str, spec: str) -> str | None:
        b = langs.linking(path)
        return b.resolve_specifier(path, spec, idx.files, idx.path_aliases) if b else None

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
        stem = b.default_alias(path) if (b := langs.linking(path)) else None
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
                target = imported(path, spec)
                return exported(target, orig, depth + 1) if target else None
        return None

    for path, fs in files.items():
        for alias, spec, orig in fs.reexports:
            target = imported(path, spec)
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
            if langs.is_code(span):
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
    if langs.linking(stem):  # `# src/components/Header.tsx`: already a file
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
    if not langs.linking(path):
        return path == h or path.endswith("/" + h)
    # A note about a TS/Astro module names a file in any extension, or a folder: `# Modules/world` covers src/world/*.
    base = h.removesuffix(".py")
    if langs.is_code(base):
        return path == base or path.endswith("/" + base)
    stem = "/" + langs.strip_ext(path)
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
    return cands or [Symbol(f, name, KEY) for f in files if (b := langs.keyed(f))
                     and (b.has_key(f, source := idx.read(f), name) or not b.parses(f, source))]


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
        if not cands and idx.linking:  # an exported alias as the head: `config.title`, export { cfg as config }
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
        cands = [c for c in cands if langs.linking(c.path) and c.kind in (FUNCTION, CLASS, CONSTANT, COMPONENT)]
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
        extensions = (".py", *(e for b in idx.linking for e in b.extensions))
        files = next((found for e in extensions if (found := idx.files_matching(m.text + e))), [])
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
    return b.name if (b := langs.backend_for(path)) and b.is_code else "other"


class _LangView:
    """The index seen from a note written about one language: same lookups, other-language symbols
    hidden. In a repository with Python and TypeScript, `nodes` in a note about a Python module means
    the Python attribute, not every TS interface field of that name."""

    def __init__(self, idx: SymbolIndex, lang: str):
        self._idx, self._lang = idx, lang

    def __getattr__(self, name: str) -> Any:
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

    def __getattr__(self, name: str) -> Any:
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
    if len({_lang_of(f) for f in idx.files} - {"other"}) < 2:
        return None
    for h in hints:
        about = {_lang_of(f) for f in idx.files if _hint_matches(f, h)} - {"other"}
        if len(about) == 1:
            return about.pop()
        if about:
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
    before = respelled(ms, before or {})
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
NAMED = ":named" + KEPT  # not what it meant: an edit says that it is in another file now


def respelled(ms: list[Mention], before: dict[str, dict[str, set[str]]]) -> dict[str, dict[str, set[str]]]:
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
    files: Callable[[Mention], set[str]] = lambda m: set(idx.files_matching(m.text)) if m.kind == PATH and not m.symbol else set()
    old = {m.text for m in mentions(was)}
    if not titled and all(m.text in old or not files(m) for m in ms if m.kind == PATH):
        return {}
    block, blocks = 0, []
    for line in text.split("\n"):
        block += bool(_BLOCK.match(line))
        blocks.append(block)
    of: Callable[[Mention], int] = lambda m: blocks[min(m.line, len(blocks)) - 1]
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
    within: Callable[[dict[str, Any], bool], Resolution] = lambda files, known: resolve(r.mention, _FilesView(idx, files), hints, known=known)  # type: ignore[arg-type]
    # A name that only the file itself has by now (`checkout()` was the default export of checkout.ts) isn't kept so, unless
    # the file was bound (an ack keeps it whatever the settings are now), or is what the settings bind.
    filed = any("" in names for names in here.values())
    none: Callable[[Resolution, bool], bool] = lambda own, any_name: (
        own.status == UNRESOLVED or own.rule.startswith(MODULE) and not (filed and (whole or keep > 1) or whole and any_name))
    if new and here and r.mention.kind != PATH and not named & here.keys():
        own = within(dict.fromkeys(new), False)
        if not none(own, False) and len({c.path for c in own.candidates}) == 1:
            return Resolution(r.mention, own.status, own.candidates, own.rule + NAMED)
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
            known: tuple[Collection[str], ...] = (before.get(r.mention.raw, ()), named if r.mention.kind != PATH else ())
            for files in known:
                own = tuple(c for c in r.candidates if c.path in files)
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


# --- what a mention says about code, and what of it is bound -----------------


def names_code(m: Mention) -> bool:
    """Whether a mention can only be about code. `result` and `status` are words as well: they bind when
    somebody writes the note, not when some later commit happens to define one."""
    return m.kind in (PATH, CAPS) or m.call or m.jsx or any(ch.isupper() or ch in "._" for ch in m.text)


def code_like(m: Mention) -> bool:
    """A mention that reads as a Python identifier the author expected to exist in this codebase:
    snake_case with an underscore, or a call. Bare CamelCase is excluded — it is usually an external
    name (an SSH option, a library class) and produced noise in the first gate run."""
    t = m.text
    if m.call:
        return True
    if m.kind == DOTTED:
        return "_" in t
    if m.kind == NAME:
        return "_" in t and t.islower()
    return False


def expired(r: Resolution) -> bool:
    """Whether "until" this mention is over."""
    return r.status != UNRESOLVED and (names_code(r.mention) or any(c.qualname and "." not in c.qualname for c in r.candidates))


def binds(r: Resolution, c: Symbol, file_anchors: bool = False, *, mode: str | int = config.PATH_ANCHOR_MAX_LINES,
          idx: SymbolIndex | None = None, vault_rel: str | None = None) -> bool:
    """Whether stamping binds candidate `c` of resolution `r` (coverage counts the same thing).

    Bare module mentions (`server`) are noisy whole-file anchors and stay opt-in. Explicit paths to
    non-code files (`pyproject.toml`, `wrangler.jsonc`) are cheap and catch config claims. A path to a
    Python file binds nothing by itself (since run 1). A path to a TS/JS/Astro module binds its default
    export, and the whole file when the module is small (P29): on gravity-works, whole-file anchors on
    every named module cost 931 hand reconciliations in 338 commits, half of them from one 1,600-line
    hub. At a 600-line limit the gate asked 362 times instead of 931 and still flagged 5 of the 6 sampled
    misses that a default-export-only rule let through (TS Run 1; the limit is D18). Constants
    bind the file too (drift can't hash them) but carry their own member hash."""
    if r.status in (UNRESOLVED, AMBIGUOUS):
        return False
    if c.kind != FILE or r.mention.symbol == "*":  # a symbol, a key, or a file asked for whole
        return True
    if r.mention.kind != PATH:
        return file_anchors or mode == "file"
    if not langs.is_code(c.path):
        if vault_rel and c.path.startswith(vault_rel.rstrip("/") + "/"):
            return False  # another note: a link, not a claim about code
        return binds_by_path(c.path)  # config, styles, scripts, docs: yes; media, lockfiles: never
    if file_anchors or mode == "file":
        return True
    if isinstance(mode, int) and langs.whole_file(c.path) and idx is not None:
        return idx.lines.get(c.path, mode + 1) <= mode
    return False


def bindable(r: Resolution, file_anchors: bool = False, *, mode: str | int = config.PATH_ANCHOR_MAX_LINES,
             idx: SymbolIndex | None = None, vault_rel: str | None = None) -> bool:
    """Whether one of the candidates would bind if the mention meant it alone."""
    return any(binds(Resolution(r.mention, RESOLVED, (c,), r.rule), c, file_anchors, mode=mode, idx=idx, vault_rel=vault_rel) for c in r.candidates)


# --- the names in one version of a file --------------------------------------


class _Text:
    """The text of a file as a key: told apart by its hash, so that a cache keeps no texts."""

    def __init__(self, source: str):
        self.source: str | None = source
        self.sha = hashlib.sha256(source.encode("utf-8", "replace")).digest()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Text) and self.sha == other.sha

    def __hash__(self) -> int:
        return hash(self.sha)


def quals(path: str, source: str | None) -> frozenset[str]:
    """The names that a file defines, in full (`Store.flush`), with those it exports them by. Kept for the versions asked about last:
    the notes of a vault share most of their history."""
    try:
        return _quals(path, _Text(source)) if source is not None and langs.backend_for(path) else frozenset()
    except langs.Unavailable:  # not kept: it says nothing about the file
        return frozenset()


@functools.lru_cache(maxsize=2048)
def _quals(path: str, text: _Text) -> frozenset[str]:
    source, text.source = text.source, None
    backend = langs.backend_for(path)
    if source is None or backend is None:
        return frozenset()
    f = backend.extract_file(path, source)
    found = {s.qualname for s in f.symbols} | set(f.aliases) | {alias for alias, *_ in f.reexports}
    alias = linked.default_alias(path) if f.default and (linked := langs.linking(path)) else None
    return frozenset(found | {alias} if alias else found)
