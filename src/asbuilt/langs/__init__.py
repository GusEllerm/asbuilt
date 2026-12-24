"""What asbuilt can read, one backend for each language, and the names that the rest of the tool shares with them.

A backend finds the names that a file defines, and says whether what a note mentions has changed. `LanguageBackend`
is what every language has. What only some have is a protocol of its own, so that a caller asks for the ability and
not for the language: `linking(path)`, `whole_file(path)`, `keyed(path)` and `api_surface(path)` give the backend of a
file if it has it. A file of another kind has no backend: notes can bind it, but only drift compares it.

Nothing is parsed, and no parser is loaded, before a file needs it. What the backends themselves need is in `base`.
"""

from __future__ import annotations

import functools

from .base import (
    LOOKUP, ADDED, ATTRIBUTE, BODY, CLASS, COMMENT_ONLY, COMPONENT, CONSTANT, DECORATOR, ENUM, FILE, FUNCTION,
    INTERFACE, KEY, LOCAL, METHOD, NAMESPACE, REMOVED, SIGNATURE, TYPE, UNCHANGED, UNPARSEABLE, Aliases, ApiSignature,
    ApiSurfaceBackend, Change, ExtractedFile, KeyedConfigBackend, LanguageBackend, ModuleLinkingBackend, Symbol,
    Unavailable, WholeFileBackend, compare, excluded, is_code, strip_ext,
)

__all__ = [
    "ADDED", "ATTRIBUTE", "BODY", "CLASS", "COMMENT_ONLY", "COMPONENT", "CONSTANT", "DECORATOR", "ENUM", "FILE",
    "FUNCTION", "INTERFACE", "KEY", "LOCAL", "METHOD", "NAMESPACE", "REMOVED", "SIGNATURE", "TYPE", "UNCHANGED",
    "UNPARSEABLE", "Aliases", "ApiSignature", "ApiSurfaceBackend", "Change", "ExtractedFile", "KeyedConfigBackend",
    "LanguageBackend", "ModuleLinkingBackend", "Symbol", "Unavailable", "WholeFileBackend", "api_surface",
    "backend_for", "compare", "excluded", "is_code", "keyed", "linking", "strip_ext", "whole_file",
]

# --- the registry ------------------------------------------------------------


class _Registry:
    """The backends by extension. What each can do is looked up here once: asking a protocol is slow, and resolving
    a note asks about every file."""

    def __init__(self) -> None:
        from .configkeys import BACKEND as KEYS
        from .python import BACKEND as PYTHON
        from .typescript import BACKEND as TYPESCRIPT
        each: tuple[LanguageBackend, ...] = (PYTHON, TYPESCRIPT, KEYS)
        self.all = {e: b for b in each for e in b.extensions}
        self.linking = {e: b for e, b in self.all.items() if isinstance(b, ModuleLinkingBackend)}
        self.whole_file = {e: b for e, b in self.all.items() if isinstance(b, WholeFileBackend)}
        self.keyed = {e: b for e, b in self.all.items() if isinstance(b, KeyedConfigBackend)}
        self.api_surface = {e: b for e, b in self.all.items() if isinstance(b, ApiSurfaceBackend)}


_registry = functools.cache(_Registry)


def _extension(path: str) -> str:
    dot = path.rfind(".")
    return path[dot:] if dot >= 0 else ""


def backend_for(path: str) -> LanguageBackend | None:
    return _registry().all.get(_extension(path))


def linking(path: str) -> ModuleLinkingBackend | None:
    return _registry().linking.get(_extension(path))


def whole_file(path: str) -> WholeFileBackend | None:
    return _registry().whole_file.get(_extension(path))


def keyed(path: str) -> KeyedConfigBackend | None:
    return _registry().keyed.get(_extension(path))


def api_surface(path: str) -> ApiSurfaceBackend | None:
    return _registry().api_surface.get(_extension(path))


LOOKUP.backend_for, LOOKUP.linking = backend_for, linking
