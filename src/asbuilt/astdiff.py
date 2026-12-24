"""Symbol source at two versions of a file, and what kind of change happened: the language backends (`langs`), by path.

Every function takes the file's `path` as a keyword. A missing path is Python, and so is a kind of file that asbuilt
doesn't read. What concerns the hashes in old stamps, and names with several definitions, is only about Python.
"""

from __future__ import annotations

from . import langs
from .langs import ADDED, BODY, COMMENT_ONLY, DECORATOR, REMOVED, SIGNATURE, UNCHANGED, UNPARSEABLE, Change, python
from .langs.python import current_tag

__all__ = ["ADDED", "BODY", "COMMENT_ONLY", "DECORATOR", "REMOVED", "SIGNATURE", "UNCHANGED", "UNPARSEABLE", "Change", "classify",
           "covers_first_only", "current_tag", "decorator_hash", "definitions", "first_line", "member_hash", "member_matches", "parses",
           "symbol_source"]


def _backend(path: str) -> langs.LanguageBackend:
    return langs.backend_for(path) or python.BACKEND


def parses(source: str | None, *, path: str = "") -> bool:
    return _backend(path).parses(path, source)


def symbol_source(source: str | None, qualname: str, *, path: str = "") -> str | None:
    return _backend(path).symbol_source(path, source, qualname)


def decorator_hash(source: str | None, top_level_name: str, *, path: str = "") -> str:
    return _backend(path).decorator_hash(path, source, top_level_name)


def classify(old_source: str | None, new_source: str | None, qualname: str, *, path: str = "") -> Change:
    return _backend(path).classify(path, old_source, new_source, qualname)


def member_hash(source: str | None, qualname: str, *, path: str = "") -> str | None:
    return _backend(path).member_hash(path, source, qualname)


def member_matches(stored: str, source: str | None, qualname: str, *, path: str = "", first: bool = False) -> bool:
    """Whether the member is unchanged since `stored` was taken (`python.member_matches` for what `first` means)."""
    if _backend(path) is python.BACKEND:
        return python.member_matches(stored, source, qualname, first=first)
    return member_hash(source, qualname, path=path) == stored


def covers_first_only(stored: str, source: str | None, qualname: str, *, path: str = "") -> bool:
    return _backend(path) is python.BACKEND and python.covers_first_only(stored, source, qualname)


def definitions(source: str | None, qualname: str, *, path: str = "") -> int:
    """How many times a name is defined in its scope. In other languages than Python several count as one."""
    return python.definitions(source, qualname) if _backend(path) is python.BACKEND else 1


def first_line(src: str | None) -> str:
    """The def/class line (after decorators and leading comments), for compact was/now output."""
    if not src:
        return ""
    for l in src.splitlines():
        s = l.strip()
        if s and not s.startswith(("@", "//", "/*", "* ", "*/", "---")):
            return s
    return src.splitlines()[0].strip()
