"""Key-level anchors in JSON and TOML files: `wrangler.jsonc#assets.directory`, `pyproject.toml#project.version`.

The P24 pattern applied to files made of keys: drift binds the whole file and asbuilt hashes the value at
the key path, so a note that names one key is not flagged when another changes. The bare path claims only
that the file is there (P42): in nine projects, a changed `package.json` led to an edited note 15 times in
66. `path#*` asks about every change.

Only config files are indexed (by name, `*.config.json`, any `.jsonc` or `.toml`), so that a bare
`compilerOptions.paths` finds its file; in other JSON files a key is found when the note names the file.
"""

from __future__ import annotations

import functools
import hashlib
import json
import posixpath
import re
import tomllib
from typing import Any

from .base import BODY, COMMENT_ONLY, KEY, Change, ExtractedFile, KeyedConfigBackend, Symbol, compare, excluded

_NAMES = frozenset({
    "package.json", "tsconfig.json", "jsconfig.json", "wrangler.json", "deno.json", "vercel.json",
    "netlify.json", "firebase.json", "app.json", "manifest.json", "components.json", "biome.json",
    "turbo.json", "nx.json", "lerna.json", "renovate.json", ".eslintrc.json", ".prettierrc.json",
})
_PATTERN = re.compile(r"^(tsconfig\..+|.+\.config)\.json$")
_IDENT = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
MAX_BYTES = 1024 * 1024  # with comments or trailing commas, which are read a character at a time
MAX_PLAIN_BYTES = 32 * MAX_BYTES
MAX_DEPTH = 4
MAX_KEYS = 400


def jsonc_loads(text: str) -> Any:
    """JSON with comments and trailing commas (tsconfig.json, wrangler.jsonc)."""
    text = text.removeprefix("\ufeff")
    out, i, n, in_str = [], 0, len(text), False
    comma = None  # where `out` has a comma with nothing but space after it yet
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str, comma = True, None
            out.append(ch)
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            if ch in "}]" and comma is not None:
                out[comma] = ""
            comma = len(out) if ch == "," else comma if ch.isspace() else None
            out.append(ch)
            i += 1
    return json.loads("".join(out))


@functools.lru_cache(maxsize=64)
def _load(source: str | None, toml: bool) -> Any:
    if source is None or len(source) > MAX_PLAIN_BYTES:
        return None
    source = source.removeprefix("\ufeff")
    try:
        if toml:
            return tomllib.loads(source)
        try:
            return json.loads(source)
        except ValueError:
            return jsonc_loads(source) if len(source) <= MAX_BYTES else None
    except (ValueError, RecursionError):  # JSONDecodeError and TOMLDecodeError are both ValueErrors
        return None


_KEY_IN_LINE = re.compile(r'"([A-Za-z_$][\w$]*)"|^\s*([A-Za-z_$][\w$]*)\s*=|^\[+(?:[^\[\]]*\.)?([A-Za-z_$][\w$]*)\]')


def keys(path: str, source: str) -> list[tuple[str, int]]:
    """(dotted key path, line) for identifier-like keys of nested objects, arrays not descended."""
    data = _load(source, path.endswith(".toml"))
    if not isinstance(data, dict):
        return []
    out: list[tuple[str, int]] = []
    first: dict[str, int] = {}  # a key's first line; the same name elsewhere is found there too
    for i, l in enumerate(source.split("\n"), 1):
        for m in _KEY_IN_LINE.finditer(l):
            first.setdefault(m[1] or m[2] or m[3], i)

    def walk(obj: dict[Any, Any], prefix: str, depth: int) -> None:
        for k, v in obj.items():
            if len(out) >= MAX_KEYS:
                return
            if not isinstance(k, str) or not _IDENT.match(k):
                continue
            q = f"{prefix}.{k}" if prefix else k
            out.append((q, first.get(k, 0)))
            if isinstance(v, dict) and depth < MAX_DEPTH:
                walk(v, q, depth + 1)

    walk(data, "", 1)
    return out


_MISSING = object()


def value(path: str, source: str | None, qualname: str) -> object:
    def find(data: Any, parts: list[str]) -> object:
        if not parts:
            return data
        for n in range(1, len(parts) + 1) if isinstance(data, dict) else ():  # a key may have dots: "lodash.merge"
            if (key := ".".join(parts[:n])) in data and (v := find(data[key], parts[n:])) is not _MISSING:
                return v
        return _MISSING

    return find(_load(source, path.endswith(".toml")), qualname.split("."))


def _json(v: object, separators: tuple[str, str] | None = None) -> str:
    return json.dumps(v, sort_keys=True, default=str, separators=separators)  # default: TOML has dates


class ConfigKeysBackend(KeyedConfigBackend):
    name = "config"
    extensions: tuple[str, ...] = (".json", ".jsonc", ".toml")
    is_code = False
    unparseable_is_changed = True  # broken, or newer syntax than this Python reads: any change may be to the key

    def is_excluded(self, path: str) -> bool:
        return excluded(path, web=self.should_index(path))

    def should_index(self, path: str) -> bool:
        name = posixpath.basename(path)
        return name.endswith((".jsonc", ".toml")) or name in _NAMES or bool(_PATTERN.match(name))

    def drift_target(self, s: Symbol) -> str:
        return s.path

    def parses(self, path: str, source: str | None) -> bool:
        return _load(source, path.endswith(".toml")) is not None

    def extract_file(self, path: str, source: str) -> ExtractedFile:
        return ExtractedFile(tuple(Symbol(path, q, KEY, line, line) for q, line in keys(path, source)))

    def has_key(self, path: str, source: str | None, key: str) -> bool:
        return value(path, source, key) is not _MISSING

    def symbol_source(self, path: str, source: str | None, qualname: str) -> str | None:
        v = value(path, source, qualname)
        if v is _MISSING:
            return None
        s = _json(v)
        return f"{qualname}: {s if len(s) <= 200 else s[:197] + '...'}"

    def member_hash(self, path: str, source: str | None, qualname: str) -> str | None:
        v = value(path, source, qualname)
        if v is _MISSING:
            return None
        return "json1:" + hashlib.sha256(_json(v, separators=(",", ":")).encode()).hexdigest()[:16]

    def decorator_hash(self, path: str, source: str | None, top_level_name: str) -> str:
        return ""

    def classify(self, path: str, old: str | None, new: str | None, qualname: str) -> Change:
        def kind() -> str:
            return COMMENT_ONLY if self.member_hash(path, old, qualname) == self.member_hash(path, new, qualname) else BODY

        return compare(self, path, old, new, qualname, kind)


BACKEND = ConfigKeysBackend()
