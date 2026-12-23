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
MAX_BYTES = 1024 * 1024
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
    if source is None or len(source) > MAX_BYTES:
        return None
    from .ts import jsonc_loads
    try:
        return tomllib.loads(source) if toml else jsonc_loads(source)
    except ValueError:  # JSONDecodeError and TOMLDecodeError are both
        return None


def keys(path: str, source: str) -> list[tuple[str, int]]:
    """(dotted key path, line) for identifier-like keys of nested objects, arrays not descended."""
    data = _load(source, path.endswith(".toml"))
    out: list[tuple[str, int]] = []
    lines = source.split("\n")

    def line_of(k: str) -> int:
        needle = re.compile(rf'"{re.escape(k)}"|^\s*{re.escape(k)}\s*=|^\[+([^]]*\.)?{re.escape(k)}\]')
        for i, l in enumerate(lines, 1):
            if needle.search(l):
                return i
        return 0

    def walk(obj, prefix: str, depth: int) -> None:
        for k, v in obj.items():
            if len(out) >= MAX_KEYS:
                return
            if not isinstance(k, str) or not _IDENT.match(k):
                continue
            q = f"{prefix}.{k}" if prefix else k
            out.append((q, line_of(k)))
            if isinstance(v, dict) and depth < MAX_DEPTH:
                walk(v, q, depth + 1)

    if isinstance(data, dict):
        walk(data, "", 1)
    return out


_MISSING = object()


def value(source: str | None, qualname: str, path: str):
    data = _load(source, path.endswith(".toml"))
    for part in qualname.split("."):
        if not isinstance(data, dict) or part not in data:
            return _MISSING
        data = data[part]
    return data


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
