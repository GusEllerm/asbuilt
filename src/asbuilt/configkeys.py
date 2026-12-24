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


def keyed(path: str) -> bool:
    """A file whose content is reached by key."""
    return path.endswith((".json", ".jsonc", ".toml"))


def is_config(path: str) -> bool:
    name = posixpath.basename(path)
    return name.endswith((".jsonc", ".toml")) or name in _NAMES or bool(_PATTERN.match(name))


@functools.lru_cache(maxsize=64)
def _load(source: str | None, toml: bool):
    if source is None or len(source) > MAX_PLAIN_BYTES:
        return None
    from .ts import jsonc_loads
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

    def walk(obj, prefix: str, depth: int) -> None:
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


def value(source: str | None, qualname: str, path: str):
    def find(data, parts: list[str]):
        if not parts:
            return data
        for n in range(1, len(parts) + 1) if isinstance(data, dict) else ():  # a key may have dots: "lodash.merge"
            if (key := ".".join(parts[:n])) in data and (v := find(data[key], parts[n:])) is not _MISSING:
                return v
        return _MISSING

    return find(_load(source, path.endswith(".toml")), qualname.split("."))


def parses(source: str | None, path: str) -> bool:
    return _load(source, path.endswith(".toml")) is not None


def _json(v, **kw) -> str:
    return json.dumps(v, sort_keys=True, default=str, **kw)  # default: TOML has dates


def member_hash(source: str | None, qualname: str, path: str) -> str | None:
    v = value(source, qualname, path)
    if v is _MISSING:
        return None
    return hashlib.sha256(_json(v, separators=(",", ":")).encode()).hexdigest()[:16]


def symbol_source(source: str | None, qualname: str, path: str) -> str | None:
    v = value(source, qualname, path)
    if v is _MISSING:
        return None
    s = _json(v)
    return f"{qualname}: {s if len(s) <= 200 else s[:197] + '...'}"
