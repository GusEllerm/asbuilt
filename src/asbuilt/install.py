"""`asbuilt init`: the git gate (D14), the Claude Code adapter, and the vault config.

The guarantee is a mechanism of the development framework, not a capability of the agent:
  - Tier 0 (always): a versioned pre-commit hook in .githooks/ activated with `core.hooksPath`, plus the
    same check in CI. Works for any agent or human; only needs git and `asbuilt` on PATH.
  - Tier 1 (recommended): the Claude Code Stop heads-up, in the user's settings.local.json by default
    (--shared writes the project settings.json). Non-blocking; injects note names and states only.
  - Tier 2 (opt-in, --read-gate): the read-time gate.
Hook commands resolve `asbuilt` on PATH first, never via an interpreter path. Sessions that are resumed
or launched from a GUI often lack ~/.local/bin on PATH, so the command then tries the launcher found at
init time (local settings only) and $HOME/.local/bin. The Stop fallback is a systemMessage (shown to the
user): additionalContext on Stop starts a new turn, so a failing hook would loop.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import shlex
import shutil
import subprocess
import sys
from itertools import takewhile
from pathlib import Path

from . import config, githook, gitx, names, stamps as st
from .githook import PRE_COMMIT  # noqa: F401  (part of this module's surface)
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


HOOKS = {"stop": ("Stop", None, 30), "read-gate": ("PostToolUse", "Read", 30)}
RETIRED = {"bypass-log"}  # one that `init` wrote until 0.6: it takes it out


def claude_hooks(which: set[str], *, pinned: str | None = None) -> dict:
    """Claude Code's settings for the named hooks: event → groups."""
    hooks: dict = {}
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


def _ours(cfg: dict) -> set[str]:
    """Which of the hooks that `init` writes, or once wrote, these settings have."""
    commands = [h.get("command", "") for groups in (cfg.get("hooks") or {}).values() for g in groups for h in g.get("hooks", ())]
    return {n for c in commands if _wrote(c) for n in (*HOOKS, *RETIRED) if re.search(rf" hook {n}\b", c)}


def _settings(text: str | None, path: str) -> tuple[dict, set[str]]:
    """A settings file, and which of our hooks it has."""
    cfg = config.parse(text or "{}", path)
    try:
        return cfg, _ours(cfg)
    except (AttributeError, TypeError) as e:
        raise config.ConfigError(f"{path} has hooks that aren't written as Claude Code reads them ({e})") from e


def _dump(cfg: dict, like: str | None) -> str:
    """JSON laid out as the file has it: a change to one key shouldn't show up as a change to every line, and no
    change as none."""
    if like and json.loads(like) == cfg:
        return like
    m = re.search(r"^[ \t]+(?=\S)", like or "", re.M)
    return json.dumps(cfg, indent=m[0] if m else 2, ensure_ascii=False) + "\n"


def install_claude(repo: Path, *, shared: bool = False, read_gate: bool = False, w: Writer | None = None) -> Path:
    """The Stop heads-up, and the hooks asked for, here or in an earlier `init`. Each one stays in the
    settings file it is in, the project's or this machine's; `shared` puts them in the project's."""
    w = w or Writer(repo)
    files = {True: repo / ".claude/settings.json", False: repo / ".claude/settings.local.json"}
    try:
        read = {k: _settings(w.read(p), w.rel(p)) for k, p in files.items()}
    except config.ConfigError as e:  # the rest of the setup doesn't need it
        w.say(f"CHECK {e}. The Claude Code hooks were left as they are: correct the file and run this again")
        return files[shared]
    had = {k: ours for k, (_, ours) in read.items()}
    want = {"stop", *(["read-gate"] if read_gate else []), *had[True], *had[False]} - RETIRED
    project = {n for n in want if shared or n in had[True]}
    for is_shared, (cfg, _) in read.items():
        mine = project if is_shared else want - project
        if not mine and not had[is_shared]:
            continue
        hooks = cfg["hooks"] = cfg.get("hooks") or {}
        # Drop the commands an earlier `init` wrote, one by one: a group may hold someone else's as well.
        for event, groups in list(hooks.items()):
            kept = [{**g, "hooks": [h for h in g.get("hooks", ()) if not _wrote(h.get("command", ""))]} for g in groups]
            hooks[event] = [g for g in kept if g["hooks"]]
            if not hooks[event]:
                del hooks[event]
        # a shared (committed) settings.json must not carry this machine's paths
        for event, entries in claude_hooks(mine, pinned=None if is_shared else _launcher()).items():
            if event == "Stop" and re.search(r"(asbuilt|livedocs)\S* hook stop", json.dumps(hooks.get(event, []))):
                w.say(f"keep the Stop hook in {w.rel(files[is_shared])}: it is this project's own, and it already runs asbuilt")
                continue
            hooks.setdefault(event, []).extend(entries)
        if not hooks:
            del cfg["hooks"]
        w.write(files[is_shared], _dump(cfg, w.read(files[is_shared])))
        if not is_shared and mine:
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
    indent = lambda i: len(lines[i]) - len(lines[i].lstrip())
    inline = lambda i: re.sub(r"(^|\s)#.*", "", lines[i].split(":", 1)[1]).strip()  # a value on the key's own line
    full = [i for i, l in enumerate(lines) if l.strip() and not l.lstrip().startswith("#")]
    top = next((i for i in full if re.match(r"secret\s*:", lines[i])), None)
    section = list(takewhile(indent, (i for i in full if top is not None and i > top)))  # other sections have such a key too
    missing = [x for x in paths if not any(x in lines[i] for i in section)]
    if not missing:
        return p, False
    rows = lambda n: [" " * n + f"- '{x}'\n" for x in missing]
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
    return p, w.write(p, ("" if re.search(r"(asbuilt|livedocs):", text) else _GG_COMMENT) + "".join(lines))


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


# Lines that install or pin the old package (`uv tool install livedocs`, `livedocs==0.2.2`), comments aside.
_INSTALLS_OLD = (r"^[^#]*((install|uvx|pipx|--from|--with|add)[ =][^#]*livedocs|(^|[^A-Za-z0-9_./-])livedocs *(==|~=|[<>!]=?|@ ))")


_IMPORTS_OLD = (r"^[[:space:]]*(from[[:space:]]+|import[[:space:]]+([^#]*,[[:space:]]*)?)livedocs([.,;[:space:]]|$)|"
                r"(metadata\.[a-z_]+|import_module|find_spec)\(.livedocs")


def _join_folders(repo: Path, vault_rel: str, w: Writer) -> bool:
    """A branch from before the move, merged after it, can bring the old folder back beside the new one.
    Its stamps go with the others: the check knows how to read a note's stamps from two branches."""
    found = False
    for root in (repo, repo / vault_rel):
        for f in names.TRACKED:
            old, new = root / names.OLD_FOLDER / f, root / names.FOLDER / f
            theirs, ours = w.read(old), w.read(new)
            if theirs is None or ours is None:
                continue
            found = True
            if f == "stamps.jsonl":
                lines = dict.fromkeys(l for text in (ours, theirs) for l in text.split("\n") if l.strip())
                w.write(new, "\n".join(l + "\n" for l in lines), record=True)
            elif f == "config.json" and config.parse(theirs, w.rel(old)) != config.parse(ours, w.rel(new)):
                w.say(f"CHECK {w.rel(old)}: it says something else than {w.rel(new)}, which counts. Copy over what you need and delete it")
                continue
            w.remove(old)
    return found


def move_old_folders(repo: Path, vault_rel: str, w: Writer) -> None:
    """A project set up when the tool was called livedocs: move its two folders, or what is left in them, and
    name the files that still point into them. Nothing else has to change; the old command, notes and settings
    keep working."""
    with contextlib.nullcontext() if w.dry else st.writing(repo / vault_rel):  # the stamps are among it
        moved = _join_folders(repo, vault_rel, w)
        for root in (repo, repo / vault_rel):
            old, new = root / names.OLD_FOLDER, root / names.FOLDER
            if names.folder(root) == old or any((old / f).exists() and not (new / f).exists() for f in names.TRACKED):
                w.move(old, new)
                moved = True
    if not moved:
        return
    # Without a slash after it, because code builds such a path in parts (`REPO / ".livedocs" / "config.json"`).
    if hits := gitx.grep(repo, "-F", names.OLD_FOLDER, "--", ".", f":!{vault_rel}/*.md", ":!.gitguardian.yaml", ":!drift.lock",
                         f":!{names.OLD_FOLDER}", f":!{names.FOLDER}", f":!{vault_rel}/{names.OLD_FOLDER}", f":!{vault_rel}/{names.FOLDER}"):
        w.say(f"CHECK these files: they mention {names.OLD_FOLDER}/, which is now {names.FOLDER}/: " + ", ".join(hits))
    if pins := gitx.grep(repo, "-E", _INSTALLS_OLD, "--", ".", ":!*.md", ":!.githooks", ":!.claude"):
        w.say(f"CHECK these files: they install or pin {names.OLD_TOOL}, which can't read this project once it has moved; "
              f"they need {names.TOOL} in the same commit: " + ", ".join(pins))
    if imports := gitx.grep(repo, "-E", _IMPORTS_OLD, "--", "*.py"):
        w.say(f"CHECK these files: they import {names.OLD_TOOL}, and the package is called {names.TOOL} now: " + ", ".join(imports))


def install_config(repo: Path, vault_rel: str, snapshot_globs: tuple[str, ...] = (), w: Writer | None = None,
                   gate: str | None = None) -> Path:
    w = w or Writer(repo)
    move_old_folders(repo, vault_rel, w)
    p = repo / names.FOLDER / "config.json"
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
    gi = repo / vault_rel / names.FOLDER / ".gitignore"
    text = w.read(gi) or ""
    if "cache/" not in text:
        w.write(gi, text + "cache/\n")
    install_attributes(repo / vault_rel / names.FOLDER, w)
    return p


AGENTS_BLOCK = """
## Live documentation (asbuilt)

Before you start, run `asbuilt brief`: where the project stands and how old that is, what changed since, which
notes to trust and which to read. `asbuilt brief <words or paths>` finds the notes about a task.

Notes under `{vault}/` are bound to the code they mention (names in backticks). A pre-commit gate blocks
any commit that changes code a note mentions until the note is reconciled: edit the note and commit
again (the commit stamps it), or if it is still right run `asbuilt ack <note> ... -m "<why>"` and commit.
New and edited notes are stamped by the commit that contains them; nothing else to run. `asbuilt affected`
lists the notes your uncommitted changes touch; `asbuilt coverage` shows which claims are checked.

In notes, name the code a sentence is about: `getProjects()`, `Box.area`, `<ProjectCard />`,
`package.json#scripts.build`. Where several files define a name, write `path/to/file.py#name`. A path to a
Python file binds nothing by itself, and a path to a JSON or TOML file only says that the file exists. A path to
a TypeScript, JavaScript or Astro module of up to 600 lines binds the whole file, so every change to it asks; a
path to a larger one binds only its default export. When you write that something isn't there yet, say until
when: "no export yet, until `run_export()`". The commit that adds it then asks about that line.
"""

_BLOCK_HEADING = re.compile(r"^## Live documentation \((?:asbuilt|livedocs)\)\n", re.M)
# What `init` wrote below the heading in 0.1 to 0.5.0: a hash of its words, with the vault's path and the tool's
# name filled back in, and how many words. An upgrade replaces this text and nothing after it.
_EARLIER_BLOCKS = {"b8066c22f14fcde2": 61, "a293c89401709f3b": 91, "2a267805718bde10": 124, "66332d9935262096": 131, "ad7512e45d85be44": 131,
                   "cefe5f03a20dffce": 218}


_WRONG_ON_PYTHON = "A path to a module of up to 600 lines binds the whole file"  # in the block of 0.5.0


def _update_block(text: str, vault_rel: str) -> tuple[str, bool]:
    """The file with its block brought up to date, and whether the block was still as `init` wrote it. What
    this project wrote below it stays as it is; in a block that was edited, only the commands get the new name."""
    m = _BLOCK_HEADING.search(text)
    if not m:
        return text, True
    after = re.compile(r"^#{1,2} ", re.M).search(text, m.end())
    end = after.start() if after else len(text)
    body = text[m.end():end]
    if was := re.search(r"^Notes under `(.+?)/` are bound", body, re.M):  # the vault may have moved since
        body = body.replace(f"`{was[1]}/", f"`{vault_rel}/")
    now = AGENTS_BLOCK.format(vault=vault_rel).split("\n", 2)[2]
    if now.strip() in body:
        return text[:m.end()] + body + text[end:], True
    generic = lambda s: s.replace("livedocs", "asbuilt").replace(f"`{vault_rel}/", "`{vault}/")
    all_words, ours = generic(body).split(), False
    for digest, n in sorted(_EARLIER_BLOCKS.items(), key=lambda x: -x[1]):  # the shorter ones start the longer
        words = all_words[:n]
        if len(words) == n and hashlib.sha256(" ".join(words).encode(errors="surrogateescape")).hexdigest()[:16] == digest:
            upto = next(w.end() for w in re.finditer(r"\S+", body) if generic(body[:w.end()]).split() == words)
            rest = re.sub(r"\A(?:[ \t]*\n)+", "", body[upto:])  # blank lines, and not the first line's indentation
            rest = rest if rest != body[upto:] else rest.lstrip()
            # What follows is the project's, or another tool's, which may compare its own block to the letter
            # (`<!-- its marker -->` straight above its heading): its last line ends as it did.
            body, ours = now.rstrip("\n") + "\n" + ("\n" + rest if rest.strip() else "\n" if after else ""), True
            break
    else:
        body = re.sub(r"`livedocs(?= [a-z])", "`asbuilt", body)
    return text[:m.start()] + "## Live documentation (asbuilt)\n" + body + text[end:], ours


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
        put = lambda t: w.write(p, t.replace("\n", "\r\n") if crlf else t)  # noqa: B023
        if _BLOCK_HEADING.search(text):
            new, ours = _update_block(text, vault_rel)
            put(new)
            if not ours and _WRONG_ON_PYTHON in " ".join(new.split()):
                w.say(f"CHECK {p.name}: its section on live documentation was edited here, so its words stay. They say that a path to any "
                      "module of up to 600 lines binds the whole file. A path to a Python file binds nothing by itself: name the code in it")
            if not ours and "asbuilt brief" not in new:
                w.say(f"keep the wording of {p.name}'s section on live documentation: it was edited here. {_NEW_COMMANDS}")
        elif "livedocs" in text or "asbuilt" in text and not first:
            if "asbuilt brief" not in text:
                old = " The commands it names as `livedocs` are now `asbuilt`." if "livedocs" in text else ""
                w.say(f"keep {p.name}: it describes this tool in its own words.{old} {_NEW_COMMANDS}")
        elif not first:
            put(text.rstrip("\n") + "\n" + AGENTS_BLOCK.format(vault=vault_rel) + extra)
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
    from . import gitx, langs
    from .langs import typescript
    try:
        files = gitx.paths(repo, "ls-files")
    except gitx.GitError:
        return None
    if any(langs.backend_for(f) is typescript.BACKEND for f in files) and not typescript.available():
        return ("warning: this repository has TypeScript/JavaScript/Astro files but the tree-sitter parser "
                "could not load; reinstall asbuilt (its tree-sitter and tree-sitter-typescript dependencies)")
    return None
