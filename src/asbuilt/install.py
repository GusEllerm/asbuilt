"""`asbuilt init`: the git gate (D14), the Claude Code adapter, and the vault config.

The guarantee is a mechanism of the development framework, not a capability of the agent:
  - Tier 0 (always): a versioned pre-commit hook in .githooks/ activated with `core.hooksPath`, plus the
    same check in CI. Works for any agent or human; only needs git and `asbuilt` on PATH.
  - Tier 1 (recommended): the Claude Code Stop heads-up, in the user's settings.local.json by default
    (--shared writes the project settings.json). Non-blocking; injects note names and states only.
  - Tier 2 (opt-in, --read-gate): the read-time gate.
  - Apart from the guarantee (opt-in, --brief-hook): `asbuilt brief` at the start of a session.
Hook commands resolve `asbuilt` on PATH first, never via an interpreter path. Sessions that are resumed
or launched from a GUI often lack ~/.local/bin on PATH, so the command then tries the launcher found at
init time (local settings only) and $HOME/.local/bin. The Stop fallback is a systemMessage (shown to the
user): additionalContext on Stop starts a new turn, so a failing hook would loop.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from itertools import takewhile
from pathlib import Path
from typing import Any

from . import config, githook, gitx, stamps as st
from .githook import PRE_COMMIT  # noqa: F401  (part of this module's surface)
from .workspace import only_in_git
from .writer import Writer

NOT_FOUND = ("asbuilt: `asbuilt` was not found (not on PATH or in ~/.local/bin), so the freshness check did not run. "
             "Install it (uv tool install asbuilt) or re-run `asbuilt init`.")
CRASHED = "asbuilt: freshness check crashed before it could run."
UNVERIFIED = " Treat any vault note you read as UNVERIFIED."


def _fallback(event: str, msg: str) -> str:
    assert "'" not in msg  # the command wraps this JSON in single quotes
    if event == "Stop":
        return json.dumps({"systemMessage": msg})
    return json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": msg + UNVERIFIED}})


def _launcher() -> str | None:
    """The `asbuilt` launcher running now: PATH's, else argv[0] if it is one. Not resolved through
    symlinks, so a uv/pipx shim stays a shim and survives upgrades."""
    found = shutil.which("asbuilt")
    if found:
        return str(Path(found).absolute())
    argv0 = Path(sys.argv[0])
    return str(argv0.absolute()) if argv0.name == "asbuilt" and argv0.exists() else None


def _cmd(name: str, event: str, *, pinned: str | None = None) -> str:
    """Fail closed: if asbuilt is missing or crashes, the agent (or on Stop, the user) gets an explicit line."""
    cands = ["asbuilt"] + ([shlex.quote(pinned)] if pinned else []) + ['"$HOME/.local/bin/asbuilt"']
    find = "L=$(" + " || ".join(f"command -v {c}" for c in cands) + ")"
    return (f'{find}; if [ -z "$L" ]; then printf \'%s\' \'{_fallback(event, NOT_FOUND)}\'; '
            f'else "$L" hook {name} || printf \'%s\' \'{_fallback(event, CRASHED)}\'; fi')


HOOKS = {"stop": ("Stop", None, 30), "read-gate": ("PostToolUse", "Read", 30), "session-start": ("SessionStart", "startup|clear", 30)}
OF_ITS_OWN = {"Stop": r"asbuilt\S* hook stop\b", "SessionStart": r"asbuilt\S* (hook session-start|brief)\b"}  # a project's hook that does the same
RETIRED = {"bypass-log"}  # one that `init` wrote until 0.6: it takes it out


def claude_hooks(which: set[str], *, pinned: str | None = None) -> dict[str, Any]:
    """Claude Code's settings for the named hooks: event → groups."""
    hooks: dict[str, Any] = {}
    for name, (event, matcher, timeout) in HOOKS.items():
        if name in which:
            command = _cmd(name, event, pinned=pinned)
            hooks.setdefault(event, []).append({**({"matcher": matcher} if matcher else {}),
                                                "hooks": [{"type": "command", "command": command, "timeout": timeout}]})
    return hooks


def _wrote(command: str) -> bool:
    """Whether a Claude Code hook command is one `init` wrote, now or in an earlier version. A project's
    own command that happens to run asbuilt is not ours to replace."""
    return ("LIVE-DOCS" in command or command.startswith(("L=$(command -v asbuilt", "L=$(command -v livedocs"))
            or re.fullmatch(r"livedocs hook [a-z-]+( \|\| true)?", command) is not None)


def _ours(cfg: dict[str, Any]) -> set[str]:
    """Which of the hooks that `init` writes, or once wrote, these settings have."""
    commands = [h.get("command", "") for groups in (cfg.get("hooks") or {}).values() for g in groups for h in g.get("hooks", ())]
    return {n for c in commands if _wrote(c) for n in (*HOOKS, *RETIRED) if re.search(rf" hook {n}\b", c)}


def _own(cfg: dict[str, Any], event: str) -> bool:
    """Whether a project's own hook in these settings does what ours for this event would do again."""
    groups = [g for g in (cfg.get("hooks") or {}).get(event, ())  # one for `resume` or `clear` alone leaves the start out
              if event != "SessionStart" or re.search(r"^$|[*]|startup", str(g.get("matcher") or ""))]
    commands = [h.get("command", "") for g in groups for h in g.get("hooks", ())]
    return event in OF_ITS_OWN and any(re.search(OF_ITS_OWN[event], c) for c in commands if not _wrote(c))


def _settings(text: str | None, path: str) -> tuple[dict[str, Any], set[str]]:
    """A settings file, and which of our hooks it has."""
    cfg = config.parse(text or "{}", path)
    try:
        return cfg, _ours(cfg)
    except (AttributeError, TypeError) as e:
        raise config.ConfigError(f"{path} has hooks that aren't written as Claude Code reads them ({e})") from e


def _dump(cfg: dict[str, Any], like: str | None) -> str:
    """JSON laid out as the file has it: a change to one key shouldn't show up as a change to every line, and no
    change as none."""
    if like and json.loads(like) == cfg:
        return like
    m = re.search(r"^[ \t]+(?=\S)", like or "", re.M)
    return json.dumps(cfg, indent=m[0] if m else 2, ensure_ascii=False) + "\n"


def install_claude(repo: Path, *, shared: bool = False, read_gate: bool = False, brief_hook: bool | None = None, w: Writer | None = None) -> Path:
    """The Stop heads-up, and the hooks asked for, here or in an earlier `init`. Each one stays in the
    settings file it is in, the project's or this machine's; `shared` puts them in the project's.
    `brief_hook=False` takes the one for the start of a session out."""
    w = w or Writer(repo)
    files = {True: repo / ".claude/settings.json", False: repo / ".claude/settings.local.json"}
    try:
        read = {k: _settings(w.read(p), w.rel(p)) for k, p in files.items()}
    except config.ConfigError as e:  # the rest of the setup doesn't need it
        w.say(f"CHECK {e}. The Claude Code hooks were left as they are: correct the file and run this again")
        return files[shared]
    had = {k: ours for k, (_, ours) in read.items()}
    want = {"stop", *(["read-gate"] if read_gate else []), *(["session-start"] if brief_hook else []), *had[True], *had[False]} - RETIRED
    if brief_hook is False:
        want.discard("session-start")
    own = {event: [k for k, (cfg, _) in read.items() if _own(cfg, event)] for event in OF_ITS_OWN}
    project = {n for n in want if shared or n in had[True]}
    for is_shared, (cfg, _) in read.items():
        mine = project if is_shared else want - project
        if not mine and not had[is_shared]:
            continue
        hooks = cfg["hooks"] = cfg.get("hooks") or {}
        added = False
        # Drop the commands an earlier `init` wrote, one by one: a group may hold someone else's as well.
        for event, groups in list(hooks.items()):
            kept = [{**g, "hooks": [h for h in g.get("hooks", ()) if not _wrote(h.get("command", ""))]} for g in groups]
            hooks[event] = [g for g in kept if g["hooks"]]
            if not hooks[event]:
                del hooks[event]
        # a shared (committed) settings.json must not carry this machine's paths
        for event, entries in claude_hooks(mine, pinned=None if is_shared else _launcher()).items():
            if there := [k for k in own.get(event, ()) if k or not is_shared]:  # what this machine has for itself is no hook for the others
                w.say(f"keep the {event} hook in {w.rel(files[there[0]])}: it is this project's own, and it already runs asbuilt")
                continue
            if own.get(event):
                w.say(f"CHECK the {event} hook in {w.rel(files[False])}: it does what the one in {w.rel(files[True])} does, so on this machine both run")
            hooks.setdefault(event, []).extend(entries)
            added = True
        if not added and not had[is_shared]:
            continue
        if not hooks:
            del cfg["hooks"]
        w.write(files[is_shared], _dump(cfg, w.read(files[is_shared])))
        if not is_shared and added:
            _ignore_local(repo, w)
    return files["stop" in project]


def _ignore_local(repo: Path, w: Writer) -> None:
    """Keep settings.local.json out of git: it holds paths on this machine, and the next thing anybody types
    is `git add -A`. Claude Code ignores the file for the user when it makes it, and here it didn't."""
    rel = ".claude/settings.local.json"
    if any(subprocess.run(["git", "-C", str(repo), *q, rel], capture_output=True).returncode == 0
           for q in (["check-ignore", "-q"], ["ls-files", "--error-unmatch"])):
        return
    text = w.read(repo / ".gitignore") or ""
    w.write(repo / ".gitignore", text + ("" if not text or text.endswith("\n") else "\n") + f"{rel}\n")


def install_git(repo: Path, w: Writer | None = None) -> Path:
    return githook.install(repo, _launcher(), w or Writer(repo))


SCANNER_PATHS = ("drift.lock", "**/.asbuilt/stamps.jsonl")
_GG_COMMENT = ("# asbuilt: drift.lock and stamps.jsonl hold fingerprints (hashes) of this repository's own code.\n"
               "# They grant access to nothing; secret scanners misread them as high-entropy secrets.\n")


def install_gitguardian(repo: Path, vault_rel: str, extra: tuple[str, ...] = (),
                        w: Writer | None = None) -> tuple[Path, bool]:
    """Add asbuilt's fingerprint files to .gitguardian.yaml's secret.ignored_paths (read by ggshield:
    hooks and CI). Creates the file, or inserts into an existing one without a YAML dependency.
    Returns (path, changed)."""
    w = w or Writer(repo)
    paths = [*SCANNER_PATHS, f"{vault_rel}/.asbuilt/stamps.jsonl", *extra]
    p = repo / ".gitguardian.yaml"
    text = w.read(p)
    if text is None:
        items = "".join(f"    - '{x}'\n" for x in paths)
        return p, w.write(p, f"{_GG_COMMENT}version: 2\nsecret:\n  ignored_paths:\n{items}")
    lines = (text if text.endswith("\n") else text + "\n").splitlines(keepends=True)
    indent: Callable[[int], int] = lambda i: len(lines[i]) - len(lines[i].lstrip())
    inline: Callable[[int], str] = lambda i: re.sub(r"(^|\s)#.*", "", lines[i].split(":", 1)[1]).strip()  # a value on the key's own line
    full = [i for i, l in enumerate(lines) if l.strip() and not l.lstrip().startswith("#")]
    top = next((i for i in full if re.match(r"secret\s*:", lines[i])), None)
    section = list(takewhile(indent, (i for i in full if top is not None and i > top)))  # other sections have such a key too
    missing = [x for x in paths if not any(x in lines[i] for i in section)]
    if not missing:
        return p, False
    rows: Callable[[int], list[str]] = lambda n: [" " * n + f"- '{x}'\n" for x in missing]
    key = next((i for i in section if re.match(r"\s+ignored_paths\s*:", lines[i])), None)
    if any(inline(i) for i in (top, key) if i is not None):
        w.say(f"CHECK {w.rel(p)}: its ignored_paths are written on one line, which is yours to change. Add these to them, "
              "or secret scanners will report the fingerprints: " + ", ".join(f"'{x}'" for x in missing))
        return p, False
    if top is None:
        lines += ["secret:\n", "  ignored_paths:\n", *rows(4)]
    elif key is None:
        n = indent(section[0]) if section else 2
        lines[top + 1:top + 1] = [" " * n + "ignored_paths:\n", *rows(n + 2)]
    else:
        lines[key + 1:key + 1] = rows(next((indent(i) for i in section if i > key and lines[i].lstrip().startswith("-")), indent(key) + 2))
    return p, w.write(p, ("" if "asbuilt:" in text else _GG_COMMENT) + "".join(lines))


ATTRIBUTES = """# One line per note. After a merge a note can have one from each branch, and asbuilt reads them together.
stamps.jsonl merge=union
"""


def install_attributes(folder: Path, w: Writer) -> None:
    """The merge rule for the stamps file, beside it, so the project's own .gitattributes stays untouched."""
    p = folder / ".gitattributes"
    text = w.read(p) or ""
    if "stamps.jsonl" in text:
        return
    out = subprocess.run(["git", "-C", str(w.repo), "check-attr", "merge", "--", w.rel(folder / "stamps.jsonl")], capture_output=True, text=True).stdout
    if out.strip() and not out.strip().endswith(": unspecified"):
        return  # the project has its own rule for this file, and a rule closer to the file would win
    w.write(p, text + ATTRIBUTES)


def _only_in_git(repo: Path, folder: Path, name: str) -> bool:
    """Whether git's index has a file of the old folder that isn't in the checkout, nor what took its place. Where that is there, somebody
    has moved the folder and not staged it yet, and `init` may go on."""
    return not (folder / config.FOLDER / name).exists() and gitx.tracked(repo, (folder / config.OLD_FOLDER / name).relative_to(repo).as_posix())


def install_config(repo: Path, vault_rel: str, snapshot_globs: tuple[str, ...] = (), w: Writer | None = None,
                   gate: str | None = None) -> Path:
    """Refuses, before anything is written, a project whose records this version can't read."""
    w = w or Writer(repo)
    p = config.file(repo, staged=_only_in_git(repo, repo, "config.json"))
    if why := only_in_git(repo):
        raise config.ConfigError(why)
    st.refuse_old(repo / vault_rel, staged=_only_in_git(repo, repo / vault_rel, "stamps.jsonl"))
    for _ in st.load(repo / vault_rel, as_written=True):  # each line of them
        pass
    text = w.read(p)
    cfg = config.parse((text or "{}").encode("utf-8", "surrogateescape"), w.rel(p))  # as bytes: nothing else reads it with a wrong one
    was = cfg.get("vault")
    cfg["vault"] = vault_rel
    if gate:
        cfg["gate"] = gate
    said = config.read(cfg)  # after that: `init --gate branch` is a way to put a wrong one right
    if was and isinstance(was, str) and Path(was) != Path(vault_rel):
        w.say(f"change the vault from {was} to {vault_rel}" + (f": nothing checks the notes in {was} any more" if any((repo / was).rglob("*.md")) else ""))
    # P25: dated records bind nothing. Add vault-relative globs here (or `asbuilt: snapshot` in a
    # note's frontmatter); e.g. ["Reference/Review *", "Sessions/*"].
    cfg["snapshot_globs"] = sorted({*said.snapshot_globs, *snapshot_globs}) if snapshot_globs else list(said.snapshot_globs)
    w.write(p, _dump(cfg, text))
    # The vault's cache (until 0.6 it held the lock) is per-machine noise; keep it out of git
    # so agents never see it as an unexplained modified file (a 1b finding).
    gi = repo / vault_rel / config.FOLDER / ".gitignore"
    text = w.read(gi) or ""
    if "cache/" not in text:
        w.write(gi, text + "cache/\n")
    install_attributes(repo / vault_rel / config.FOLDER, w)
    return p


_START, _END = "<!-- >>> asbuilt >>> -->\n", "<!-- <<< asbuilt <<< -->\n"  # `init` replaces what is between them, and nothing else
AGENTS_BLOCK = "\n" + _START + """## Live documentation (asbuilt)

Before you start, run `asbuilt brief` (unless a session hook already gave it to you): where the project stands
and how old that is, what changed since, which notes to trust and which to read. `asbuilt brief <words or paths>`
finds the notes about a task.

Notes under `{vault}/` are bound to the code they mention (names in backticks). A pre-commit gate blocks
any commit that changes code a note mentions until the note is reconciled: edit the note and commit
again (the commit stamps it), or if it is still right run `asbuilt ack <note> ... -m "<why>"` and commit.
New and edited notes are stamped by the commit that contains them; nothing else to run. `asbuilt affected`
lists the notes your uncommitted changes touch; `asbuilt coverage` shows which claims are checked.

When your change edits code and notes, check what you wrote before you commit: read `git diff --staged -- '{vault}'`
and check each new statement against the code as it is now. Correct what is wrong, then commit.

In notes, name the code a sentence is about: `getProjects()`, `Box.area`, `<ProjectCard />`,
`package.json#scripts.build`. Where several files define a name, write `path/to/file.py#name`. A path to a
Python file binds nothing by itself, and a path to a JSON or TOML file only says that the file exists. A path to
a TypeScript, JavaScript or Astro module of up to 600 lines binds the whole file, so every change to it asks; a
path to a larger one binds only its default export. When you write that something isn't there yet, say until
when: "no export yet, until `run_export()`". The commit that adds it then asks about that line.
""" + _END

_BLOCK_HEADING = re.compile(r"^## Live documentation \(asbuilt\)\r?\n", re.M)
# What `init` wrote below the heading before it put its lines around the block: a hash of its words, with the vault's path filled back in,
# and how many words. What follows them is the project's.
_UNMARKED_BLOCKS = {"cefe5f03a20dffce": 218, "30212a159e9218dd": 232}  # 0.5.0, 0.5.1
_WRONG_ON_PYTHON = "A path to a module of up to 600 lines binds the whole file"  # in the block of 0.5.0


def _marker(line: str) -> re.Pattern[str]:
    return re.compile(rf"^{re.escape(line.rstrip())}[ \t\r]*$", re.M)


def _update_block(text: str, vault_rel: str) -> str | None:
    """The file with its block as it is now, and all else as it was. None if this can't tell what in there is the block: somebody edited
    one that has no lines around it, or took one of the two away."""
    block = AGENTS_BLOCK.format(vault=vault_rel).strip("\n")
    ends, starts = list(_marker(_END).finditer(text)), list(_marker(_START).finditer(text))
    for end in ends:
        if above := [s for s in starts if s.end() < end.start()]:  # the last of them: what is between two isn't ours
            return text[:above[-1].start()] + block + text[end.end():]
    m = None if starts or ends else _BLOCK_HEADING.search(text)
    if not m:
        return None
    after = re.compile(r"^#{1,2} ", re.M).search(text, m.end())
    body = text[m.end():after.start() if after else len(text)]
    was = re.search(r"^Notes under `(.+?)/` are bound", body, re.M)  # the vault may have moved since
    # Once: after it comes `path/to/file.py#name`, and a vault may be called `path` too.
    generic: Callable[[str], str] = lambda t: t.replace(f"`{was[1]}/" if was else "`{vault}/", "`{vault}/", 1)
    for digest, n in _UNMARKED_BLOCKS.items():
        words = generic(body).split()[:n]
        if len(words) == n and hashlib.sha256(" ".join(words).encode(errors="surrogateescape")).hexdigest()[:16] == digest:
            upto = next(w.end() for w in re.finditer(r"\S+", body) if generic(body[:w.end()]).split() == words)
            rest = re.sub(r"\A(?:[ \t\r]*\n)+", "", body[upto:])  # blank lines, and not the first line's indentation
            rest = rest if rest != body[upto:] else rest.lstrip()
            # What follows is the project's, or another tool's, which may compare its own block to the letter
            # (`<!-- its marker -->` straight above its heading): its last line ends as it did.
            return text[:m.start()] + block + "\n" + ("\n" + rest if rest.strip() else "\n" if after else "") + text[m.end() + len(body):]
    return None


_NEW_COMMANDS = ("New since 0.4: `asbuilt brief` at the start of a session, and `asbuilt ack <note> ... -m \"<why>\"` for a note "
                 "that is still right")


def install_agents_block(repo: Path, vault_rel: str, extra: str = "", w: Writer | None = None) -> Path | None:
    """The instruction block, in AGENTS.md or else CLAUDE.md, if one exists (channel 3). In the other of the two,
    what an earlier `init` wrote is brought up to date as well."""
    w = w or Writer(repo)
    first = None
    for p in (repo / "AGENTS.md", repo / "CLAUDE.md"):
        text = w.read(p)
        if text is None or first and p.resolve() == first.resolve():  # one of them is often a link to the other
            continue
        crlf = "\r\n" in text and not re.search(r"(?<!\r)\n", text)  # written back as it was
        text = text.replace("\r\n", "\n") if crlf else text
        put: Callable[[str], object] = lambda t: w.write(p, t.replace("\n", "\r\n") if crlf else t)  # noqa: B023
        if (new := _update_block(text, vault_rel)) is not None:
            put(new)
        elif any(_marker(x).search(text) for x in (_START, _END)):
            w.say(f"CHECK {p.name}: it was left as it is, because the line `{_START.strip()}` above the section that `init` wrote and "
                  f"`{_END.strip()}` below it aren't both there. Put them back, or delete the section with the one that is left, and run this again")
        elif _BLOCK_HEADING.search(text):
            if _WRONG_ON_PYTHON in " ".join(text.split()):
                w.say(f"CHECK {p.name}: its section on live documentation was edited here, so its words stay. They say that a path to any "
                      "module of up to 600 lines binds the whole file. A path to a Python file binds nothing by itself: name the code in it")
            if "asbuilt brief" not in text:
                w.say(f"keep the wording of {p.name}'s section on live documentation: it was edited here, or is from before 0.5. {_NEW_COMMANDS}")
        elif "livedocs" in text or "asbuilt" in text and not first:
            if "asbuilt brief" not in text:
                old = " The command that it calls `livedocs` is `asbuilt` now, and there is none of the old name any more." if "livedocs" in text else ""
                w.say(f"keep {p.name}: it describes this tool in its own words.{old} {_NEW_COMMANDS}")
        elif not first:
            put(text.rstrip("\n") + "\n" + AGENTS_BLOCK.format(vault=vault_rel) + (f"\n{extra}" if extra else ""))
        first = first or p
    return first


def check_drift(repo: Path) -> str | None:
    from . import drift_io
    try:
        return drift_io.binary(repo)
    except drift_io.DriftMissing:
        return None


def check_languages(repo: Path) -> str | None:
    """A warning if the repository has TypeScript/JavaScript/Astro but the parser can't load: without it
    those notes would silently bind nothing (the failure the 0.1.2 code-discovery fix was about)."""
    from . import langs
    from .langs import typescript
    try:
        files = gitx.paths(repo, "ls-files")
    except gitx.GitError:
        return None
    if any(langs.backend_for(f) is typescript.BACKEND for f in files) and not typescript.available():
        return ("warning: this repository has TypeScript/JavaScript/Astro files but the tree-sitter parser "
                "could not load; reinstall asbuilt (its tree-sitter and tree-sitter-typescript dependencies)")
    return None
