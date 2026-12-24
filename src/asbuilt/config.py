"""Repo-level configuration: .asbuilt/config.json at the repository root."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

from . import names
from .mentions import frontmatter_end


class ConfigError(ValueError):
    pass


def load(repo: str | Path) -> dict:
    p = names.folder(repo) / "config.json"
    return parse(p.read_text(encoding="utf-8"), p) if p.exists() else {}


def parse(text: str, path: str | Path) -> dict:
    try:
        cfg = json.loads(text)
    except json.JSONDecodeError as e:  # read as empty, it would switch the gate off without a word
        raise ConfigError(f"{path} is not valid JSON ({e})") from e
    if not isinstance(cfg, dict):
        raise ConfigError(f"{path} has to be a JSON object, {{…}}")
    passes_action_versions(cfg)  # a value it can't have is said at once, not when some workflow changes
    return cfg


def vault_path(repo: str | Path, vault: str) -> str:
    """The vault's path from the repository root, spelled the one way git spells it: `docs/vault/`, `./docs/vault`
    and an absolute path all mean `docs/vault`. Every lookup compares this text, so another spelling matched
    no note and `verify` passed."""
    root = os.path.realpath(repo)
    path = os.path.expanduser(vault)
    rel = os.path.relpath(os.path.realpath(path), root) if os.path.isabs(path) else os.path.normpath(path)
    if rel == os.curdir or rel.split(os.sep)[0] == os.pardir:
        raise ConfigError(f"the vault has to be a folder inside the repository, not {vault!r}")
    return _on_disk(root, Path(rel).parts)


def _on_disk(root: str, parts: tuple[str, ...]) -> str:
    """The path as the folders are really called. macOS finds `docs/Vault` when the folder is `docs/vault`,
    and `Café` in either Unicode form; git has one spelling, and a link's target rather than the link."""
    here = os.path.join(root, *parts)
    if not os.path.isdir(here):
        return Path(*parts).as_posix()  # not made yet
    real = os.path.relpath(os.path.realpath(here), root)
    parts = Path(real).parts if real.split(os.sep)[0] != os.pardir else parts
    out, at = [], root
    for part in parts:
        names = os.listdir(at)
        if part not in names:
            part = next((n for n in names if os.path.samefile(os.path.join(at, n), os.path.join(at, part))), part)
        out.append(unicodedata.normalize("NFC", part) if sys.platform == "darwin" else part)  # as git on macOS
        at = os.path.join(at, part)
    return Path(*out).as_posix()


def ignored(repo: str | Path, path: str, cfg: dict | None = None) -> bool:
    """Whether a repo-relative path is out of asbuilt' scope by `ignore_paths` (globs, e.g. "content/**"):
    it never resolves as a code mention, never binds, and a commit touching only such paths passes the gate
    without running anything (the Obsidian Git plugin committing site content)."""
    cfg = load(repo) if cfg is None else cfg
    return any(fnmatch.fnmatch(path, g) or path.startswith(g.rstrip("*").rstrip("/") + "/")
               for g in cfg.get("ignore_paths", ()) if g)


def passes_action_versions(cfg: dict) -> bool:
    """`"action_versions": "pass"`: a GitHub workflow may use other versions of the same actions without a question."""
    v = cfg.get("action_versions", "ask")
    if v not in ("ask", "pass"):
        raise ConfigError(f'"action_versions" in config.json is "ask" or "pass", not {v!r}')
    return v == "pass"


_FLAG = re.compile(r"^(?:asbuilt|livedocs):\s*snapshot\s*$", re.M)


def is_snapshot(repo: str | Path, note: str, text: str | None = None) -> bool:
    """Snapshot notes (P25) are dated records — reviews, reports, logs — that describe the code as it
    was, not as it is. They bind nothing and never block. Declared per note (`asbuilt: snapshot` in
    the frontmatter) or in bulk (`snapshot_globs` in config, matched against the vault-relative path)."""
    for g in load(repo).get("snapshot_globs", []):
        if fnmatch.fnmatch(note, g):
            return True
    if text:
        lines = text.replace("\r\n", "\n").split("\n")
        end = frontmatter_end(lines)
        if end and _FLAG.search("\n".join(lines[:end])):
            return True
    return False
