"""What the backends and the rest of the tool share: symbols, changes, and the protocols that say what a language can do.

This module knows no language and imports none, and neither does it import the package: the backends import it, and
`asbuilt.langs` imports them. Where a symbol asks its language, it goes through `LOOKUP`, which `asbuilt.langs` fills in.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple, Protocol, runtime_checkable

# --- symbols -----------------------------------------------------------------

FUNCTION, CLASS, METHOD, ATTRIBUTE, CONSTANT, FILE = "function", "class", "method", "attribute", "constant", "file"
INTERFACE, TYPE, ENUM, NAMESPACE, KEY, COMPONENT = "interface", "type", "enum", "namespace", "key", "component"
LOCAL = "local"  # a function declared directly inside a top-level function: `boot.probeStep`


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
        p = strip_ext(p[m.end():] if m else p)
        return p.removesuffix("/index") if LOOKUP.linking(self.path) else p

    @property
    def drift_target(self) -> str:
        """What drift binds for it: `path#name` where drift can fingerprint the top-level symbol, else the whole
        file, and then asbuilt's own hash of the member says whether it changed (P24)."""
        b = LOOKUP.backend_for(self.path)
        return self.path if self.kind == FILE or b is None else b.drift_target(self)


@dataclass(frozen=True)
class ExtractedFile:
    """What one file defines."""

    symbols: tuple[Symbol, ...] = ()
    default: str | None = None  # the qualname of the default export
    aliases: dict[str, str] = field(default_factory=dict)  # exported name → local qualname (`export { a as b }`)
    reexports: tuple[tuple[str, str, str], ...] = ()  # (exported name, specifier, name there)


# --- changes -----------------------------------------------------------------

SIGNATURE, DECORATOR, BODY, COMMENT_ONLY, UNCHANGED, REMOVED, ADDED, UNPARSEABLE = (
    "signature", "decorator", "body", "comment-or-docstring-only", "unchanged", "removed", "added", "unparseable",
)


@dataclass(frozen=True)
class Change:
    kind: str
    was: str | None
    now: str | None


class ApiSignature(NamedTuple):
    key: str  # what is compared
    text: str  # what is shown


# --- what a backend can do ---------------------------------------------------


class Unavailable(RuntimeError):
    """A language's parser isn't installed."""


Aliases = Sequence[tuple[str, list[str]]]  # tsconfig `paths`: (pattern, targets)


class LanguageBackend(Protocol):
    name: str
    extensions: tuple[str, ...]
    is_code: bool  # its files are modules: a path to one names code, not configuration
    unparseable_is_changed: bool  # a file that can't be parsed here counts as changed if drift says that it changed; else as unknown

    def is_excluded(self, path: str) -> bool:
        """Whether the file is a test, an example, build output or a vendored copy, by where it is and what it is called."""

    def should_index(self, path: str) -> bool:
        """Whether notes can mean its names without naming the file."""

    def drift_target(self, s: Symbol) -> str: ...

    def parses(self, path: str, source: str | None) -> bool: ...

    def extract_file(self, path: str, source: str) -> ExtractedFile:
        """The names a file defines, as far as it parses."""

    def symbol_source(self, path: str, source: str | None, qualname: str) -> str | None:
        """The text of a member, to show as was/now."""

    def member_hash(self, path: str, source: str | None, qualname: str) -> str | None:
        """What a mention of the member depends on, without comments and formatting; None if it isn't there. It begins with
        the name of its scheme (`py3:`), so that no hash is ever taken for one of another kind."""

    def decorator_hash(self, path: str, source: str | None, top_level_name: str) -> str:
        """A top-level symbol's decorators, which drift doesn't see; empty if it has none."""

    def classify(self, path: str, old: str | None, new: str | None, qualname: str) -> Change:
        """What kind of change the member had between two versions of the file."""


@runtime_checkable
class ModuleLinkingBackend(LanguageBackend, Protocol):
    """Modules import each other under other names: a default export by its file's name, a path by an alias."""

    def default_alias(self, path: str) -> str | None: ...

    def path_aliases(self, read: Callable[[str], str | None]) -> list[tuple[str, list[str]]]:
        """The project's own names for paths. `read(path)`: a file's text, or None."""

    def path_forms(self, path: str, aliases: Aliases) -> list[str]:
        """Files that a path in a note may mean if there is none of just that name."""

    def resolve_specifier(self, from_path: str, spec: str, files: Collection[str], aliases: Aliases) -> str | None:
        """The file that an import in `from_path` means."""


@runtime_checkable
class WholeFileBackend(LanguageBackend, Protocol):
    """drift reads only part of such a language, so notes also bind whole files, and a symbol that drift
    can't find may still be there."""

    def file_hash(self, path: str, source: str | None) -> str | None:
        """The whole file, without comments and formatting; None if it doesn't parse."""


@runtime_checkable
class KeyedConfigBackend(LanguageBackend, Protocol):
    """Files that are read by key. A bare path to one says only that the file is there (P42)."""

    def has_key(self, path: str, source: str | None, key: str) -> bool: ...


@runtime_checkable
class ApiSurfaceBackend(LanguageBackend, Protocol):
    """Files that export an API, for `asbuilt signatures`."""

    def exported_api(self, path: str, source: str) -> dict[str, ApiSignature]:
        """Each exported name with its signature; nothing if the file doesn't parse."""


# --- which backend reads a file ----------------------------------------------


class _Lookup:
    """`asbuilt.langs` puts its own functions here. A module of a package can't be imported without the package, so
    they are there before anybody asks."""

    backend_for: Callable[[str], LanguageBackend | None]
    linking: Callable[[str], ModuleLinkingBackend | None]


LOOKUP = _Lookup()


def is_code(path: str) -> bool:
    return (b := LOOKUP.backend_for(path)) is not None and b.is_code


def strip_ext(path: str) -> str:
    """A module's path without its extension; any other path as it is."""
    return path[: path.rfind(".")] if is_code(path) else path


# --- what the backends share -------------------------------------------------

# Directories whose files are not "the code": tests, environments, build output, vendored copies.
_EXCLUDED = frozenset({
    "tests", "test", "testing", ".venv", "venv", "env", "node_modules", "build", "dist", "site-packages",
    ".git", ".tox", ".nox", "__pycache__", ".eggs", "examples", "docs", "doc", "scripts",
})
# Further folders and file names that are not "the code" in a JS/TS project. Kept apart from the shared
# set so Python repositories index exactly what they did before.
_EXCLUDED_WEB = frozenset({
    "__tests__", "__mocks__", "e2e", "coverage", "public", "vendor", "playwright-report", "test-results",
    "storybook-static", "out", "tmp", "temp", "scratch", "tools",
})
# test files, stories, and scratch probes (`tmp-find-eq2.mjs` at a repo root defines names like `build`)
_WEB_TEST_FILE = re.compile(r"(\.(test|spec|stories|e2e)\.[cm]?[jt]sx?$)|^(tmp|temp|scratch)[-_.]")


def excluded(path: str, *, web: bool = False) -> bool:
    """Whether a file isn't "the code", by its folders and its name. `web`: in a JS/TS project."""
    *folders, name = path.split("/")
    if any(p in _EXCLUDED or p.startswith(".") for p in folders):
        return True
    if web and (any(p in _EXCLUDED_WEB for p in folders) or _WEB_TEST_FILE.search(name)):
        return True
    return name.startswith("test_") or name.endswith("_test.py") or name in ("conftest.py", "setup.py")


def compare(b: LanguageBackend, path: str, old: str | None, new: str | None, qualname: str, kind: Callable[[], str]) -> Change:
    """`classify`, as far as it is the same for every language. `kind`: what changed in a member that both versions
    have, in different words."""
    if new is not None and not b.parses(path, new):
        return Change(UNPARSEABLE, b.symbol_source(path, old or None, qualname), None)
    was, now = b.symbol_source(path, old, qualname), b.symbol_source(path, new, qualname)
    if now is None:
        return Change(REMOVED, was, None)
    if was is None:
        return Change(ADDED, None, now)
    return Change(UNCHANGED if was == now else kind(), was, now)
