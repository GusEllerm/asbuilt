"""What this tool's folders are called, and repo-level configuration: .asbuilt/config.json at the repository root.

It also says what to do about what an older version left (`from_livedocs`, `bridge`). This one reads none of it. The last that does is
0.5.1, and it brings a project up to date.
"""

from __future__ import annotations

import fnmatch
import json
import os
import posixpath
import re
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .mentions import frontmatter_end

FOLDER = ".asbuilt"  # at the repository root with the settings, and in the vault with the stamps
OLD_FOLDER = ".livedocs"  # until 0.3, when the tool was called livedocs
HIDDEN = (FOLDER, OLD_FOLDER, ".obsidian", ".trash")  # folders in a vault that hold no notes (Obsidian moves deleted ones to .trash)
COPY = "asbuilt-index-"  # how the name of a folder with a copy of the staged tree begins (`staged.tree`)


class ConfigError(ValueError):
    pass


def in_hidden(path: str | Path) -> bool:
    """Whether a path inside a vault lies in a folder that holds no notes."""
    return any(p in HIDDEN for p in Path(path).parts)


def bridge(*commands: str) -> str:
    """How to run these commands of the last version that reads what older ones wrote."""
    return " && ".join(f"uvx 'asbuilt==0.5.1' {c}" for c in commands)


def from_livedocs(there: Path, name: str, *, staged: bool = False) -> str | None:
    """What to do about a file in the old folder, or None if there is none: `there` is the file, and `name` what to call it. `staged`:
    git's index has it. Read as if it weren't there, it would leave notes unchecked without a word. An old folder with only a cache in it
    says nothing: git doesn't track that, so it stays behind when the rest moves."""
    new = there.parent.with_name(FOLDER) / there.name
    if there.exists() and new.exists():
        if there.samefile(new):  # 0.5.1 would join the two, and delete the only one there is
            return f"{name} and the one in {FOLDER}/ are the same file, by a link. Delete the link, and keep the folder itself, as {FOLDER}/"
        if there.name == "config.json":  # 0.5.1 joins stamps, but not settings
            return (f"{name} is from livedocs, as asbuilt was called until 0.3, and there is one in {FOLDER}/ too. Only that one counts. Write into it "
                    "what you still need from the old one, and delete the old one")
    if there.exists():
        return (f"{name} is from livedocs, as asbuilt was called until 0.3, and this version doesn't read it. Move it with 0.5.1, which also "
                f"brings the stamps up to date: {bridge('init', 'compact', 'rebind')}. Then `git add -A`, and commit")
    if staged:
        return (f"{name} isn't in this checkout, but git still has it. If it was moved or deleted here, stage that too: `git add -A`. If this is a sparse "
                f"checkout, run `git sparse-checkout disable`, and then {bridge('init', 'compact', 'rebind')}")
    return None


PATH_ANCHOR_MAX_LINES = 600  # the user's choice (D18) from TS Run 1's threshold curve


@dataclass(frozen=True)
class MemoryConfig:
    """`"memory"`: where this vault keeps what a session starts from, as paths in the vault. None: found by its
    usual name. `vault` says which note is which by these: for `brief`, for the gate's word on a home note that has grown too long, and
    for `new-vault`, which makes them."""

    home: str | None = None
    decision_log: str | None = None
    sessions_dir: str | None = None
    templates_dir: str | None = None
    home_max_words: int = 2000  # a longer home note gets a warning; 0: never


@dataclass(frozen=True)
class Config:
    """What config.json says. A key that is null is as one that is left out. Keys that aren't here are let be: a
    newer version may have written them."""

    vault: str | None = None  # from the repository root
    snapshot_globs: tuple[str, ...] = ()  # notes that are dated records (see `is_snapshot`)
    gate: str = "commit"  # or "branch": commits on a side branch are asked about once, before the merge
    action_versions: str = "ask"  # or "pass": a GitHub workflow may use other versions of the same actions without a question
    untouched: str = "pass"  # or "ask": a commit that edits a note stops once for the lines that the edit left and that name code it changes
    code_roots: tuple[str, ...] = ()  # none: found
    ignore_paths: tuple[str, ...] = ()  # out of scope (see `ignored`)
    # Which modules a path in a note binds whole: "file" (each one), "default-export" (none: only the default export binds), or
    # TS/JS/Astro modules of at most so many lines.
    path_anchors: str | int = PATH_ANCHOR_MAX_LINES
    memory: MemoryConfig = MemoryConfig()


def file(repo: str | Path, *, staged: bool = False) -> Path:
    """Where the settings are, there or not. Raises `ConfigError` if there are any in the old folder, also beside the new one. `staged`:
    git's index has them there."""
    if why := from_livedocs(Path(repo) / OLD_FOLDER / "config.json", f"{OLD_FOLDER}/config.json", staged=staged):
        raise ConfigError(why)
    return Path(repo) / FOLDER / "config.json"


def load(repo: str | Path, **instead: str | None) -> Config:
    """`instead`: settings that `init` is about to write, so that what they replace may be wrong."""
    p = file(repo)
    return read({**parse(p.read_bytes(), p), **{k: v for k, v in instead.items() if v}}) if p.exists() else Config()


def parse(text: str | bytes, path: str | Path) -> dict[str, Any]:
    """A settings file as it is written: `init` changes a key or two in it and keeps the rest."""
    try:
        cfg = json.loads(text if isinstance(text, str) else text.decode("utf-8"))
    except RecursionError as e:
        raise ConfigError(f"{path} is nested too deeply to read") from e
    except ValueError as e:  # read as empty, it would switch the gate off without a word
        raise ConfigError(f"{path} is not valid JSON ({e})") from e
    if not isinstance(cfg, dict):
        raise ConfigError(f"{path} has to be a JSON object, {{…}}")
    return cfg


def read(raw: dict[str, Any]) -> Config:
    """The settings that config.json holds. A value that one can't have is said at once, not when something needs it:
    a string where a list belongs was read letter by letter, and `"*"` among those left every note unchecked."""
    if (old := raw.get("file_anchors")) is not None:  # it said the same as `path_anchors` does until 0.6, and won
        raise ConfigError('"file_anchors" in config.json is no longer read. ' + (
            'Delete it: false is what it is without it' if old is False else 'Write "path_anchors": "file" in its place'))
    memory = _get(raw, "memory", {}, lambda v: isinstance(v, dict), "an object, {…}")

    def place(key: str) -> str | None:
        p: str | None = _get(memory, key, None, _inside, "a path in the vault", "memory.")
        return p

    return Config(
        vault=_get(raw, "vault", None, lambda v: isinstance(v, str) and bool(v.strip()), "a path"),  # without one, the gate checks nothing
        snapshot_globs=_strings(raw, "snapshot_globs"),
        gate=_one_of(raw, "gate", "commit", "branch"),
        action_versions=_one_of(raw, "action_versions", "ask", "pass"),
        untouched=_one_of(raw, "untouched", "pass", "ask"),
        code_roots=_folders(raw, "code_roots"),
        ignore_paths=_strings(raw, "ignore_paths"),
        path_anchors=_get(raw, "path_anchors", PATH_ANCHOR_MAX_LINES, lambda v: v in ("file", "default-export") or _count(v),
                          '"file", "default-export" or a number of lines'),
        memory=MemoryConfig(place("home"), place("decision_log"), place("sessions_dir"), place("templates_dir"),
                            _get(memory, "home_max_words", MemoryConfig.home_max_words, _count, "a number of words, or 0", "memory.")),
    )


def _get(raw: dict[str, Any], key: str, default: Any, valid: Callable[[Any], bool], what: str, within: str = "") -> Any:
    v = raw.get(key)
    if v is None:
        return default
    if not valid(v):
        raise ConfigError(f'"{within}{key}" in config.json is {what}, not {v!r}')
    return v


def _one_of(raw: dict[str, Any], key: str, default: str, other: str) -> str:
    v: str = _get(raw, key, default, lambda v: v in (default, other), f'"{default}" or "{other}"')
    return v


def _strings(raw: dict[str, Any], key: str) -> tuple[str, ...]:
    return tuple(_get(raw, key, (), lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v), "a list of strings"))


def _folders(raw: dict[str, Any], key: str) -> tuple[str, ...]:
    """An entry that no file can be below is refused: `""` or `"."`, meant as the whole repository, left every file out."""
    given = [r.strip() for r in _strings(raw, key)]
    if wrong := [r for r in given if not _inside(r)]:
        raise ConfigError(f'"{key}" in config.json is a list of folders in the repository, and {wrong[0]!r} is none. '
                          "Without that setting, asbuilt finds the code itself")
    return tuple(posixpath.normpath(r) for r in given)


def _count(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


_DRIVE = re.compile(r"[A-Za-z]:")


def _inside(v: Any) -> bool:
    """Whether it is a path to something in the vault (or the repository), from there and written with `/`: one that means the
    same on every system, and never the whole of it."""
    return (isinstance(v, str) and not v.startswith(("/", "~")) and not _DRIVE.match(v) and "\\" not in v and "\0" not in v
            and ".." not in v.split("/") and posixpath.normpath(v).strip() not in ("", "."))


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


def inside(folder: Path, path: Path) -> str | None:
    """The rest of the path from this folder on, None if it doesn't go through it. That is decided by which folder it is, and not by how it is
    written: the settings have `Café` as git does, and a path that was completed or listed on a Mac can have it in the disk's two characters."""
    if not folder.is_dir():
        return None
    return next((path.relative_to(d).as_posix() for d in path.parents if d.is_dir() and os.path.samefile(d, folder)), None)


def ignored(repo: str | Path, path: str, cfg: Config | None = None) -> bool:
    """Whether a repo-relative path is out of asbuilt's scope by `ignore_paths` (globs, e.g. "content/**"):
    it never resolves as a code mention, never binds, and a commit touching only such paths passes the gate
    without running anything (the Obsidian Git plugin committing site content)."""
    cfg = load(repo) if cfg is None else cfg
    return any(fnmatch.fnmatch(path, g) or path.startswith(g.rstrip("*").rstrip("/") + "/") for g in cfg.ignore_paths if g)


def dated_by(note: str, cfg: Config) -> str | None:
    """The one of `snapshot_globs` that makes this note a dated record. A Mac may have the note's name in another Unicode form than the
    one that the setting was typed in, or than git has: `é` can be one character or two."""
    name = unicodedata.normalize("NFC", note)
    return next((g for g in cfg.snapshot_globs if fnmatch.fnmatch(name, unicodedata.normalize("NFC", g))), None)


_FLAG = re.compile(r"^(?:asbuilt|livedocs):\s*snapshot\s*$", re.M)


def is_snapshot(repo: str | Path, note: str, text: str | None = None, cfg: Config | None = None) -> bool:
    """Snapshot notes (P25) are dated records — reviews, reports, logs — that describe the code as it
    was, not as it is. They bind nothing and never block. Declared per note (`asbuilt: snapshot` in
    the frontmatter) or in bulk (`snapshot_globs` in config, matched against the vault-relative path)."""
    if dated_by(note, load(repo) if cfg is None else cfg):
        return True
    if text:
        lines = text.replace("\r\n", "\n").split("\n")
        end = frontmatter_end(lines)
        if end and _FLAG.search("\n".join(lines[:end])):
            return True
    return False
