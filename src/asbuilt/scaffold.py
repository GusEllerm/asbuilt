"""`asbuilt new-vault`: scaffold an Obsidian vault for a project and wire asbuilt into the repo.

Creates the vault (folders, Home with a status, a reading order and a session protocol, a Decision Log,
templates, minimal .obsidian/ so Obsidian opens it as a vault: P48, what nine projects each added by hand),
.asbuilt/config.json with sensible snapshot globs, the git ignore entries Obsidian needs, the gate
and harness adapter (same as `asbuilt init`), and an AGENTS.md block — creating AGENTS.md if the
project has none, and a CLAUDE.md that imports it. With --scaffold-modules it also seeds one empty note per source module, without
code mentions, so nothing binds until someone writes a claim.

Where .asbuilt/config.json is there already and says under `memory` where the vault keeps these, that is where they are made.
"""

from __future__ import annotations

import json
import re
from datetime import date
from glob import escape
from pathlib import Path, PurePosixPath

from . import config, install, names, vault as vt
from .writer import SetupError, Writer, carry_out

HOME = """\
# {name}

This vault is the long-term memory for **{project}**. Agents and people write it as the code takes shape;
`asbuilt` keeps the notes honest: every note that names code in backticks is bound to that code, and a
commit that changes the code is blocked until the note is updated or acknowledged.

## Current status

*As of {today}.* The vault was just created. Say here what works, what is being built and what comes next, in
a few dated lines, and move what is finished to a session log. `asbuilt brief` shows this section with its age.

## Reading order for a fresh agent

1. `asbuilt brief`, or `asbuilt brief <the task's words or paths>`.
2. [[{log}]]: what was decided, by whom, and what is still open. Search it; don't read it through.
3. The notes the brief names. Everything else: look it up when you need it.

## Working here

- **Start** a session with `asbuilt brief`. Where it says a note's code has changed, believe the code.
- **While you work**, the commit asks about each note whose code changed. Keep decisions in the [[{log}]]:
  the user's under *Accepted*, yours under *Agent decisions*, and what the user should settle under *Proposed*.
- **End** it by adding a log to `{sessions}/` (what was done, what is next) and updating *Current status* above.

## Where things go

| Folder | Holds | Checked against code? |
|---|---|---|
| `Modules/` | one note per module or package: what it does, how it works, what depends on it | yes |
| `Concepts/` | ideas that span modules: an architecture, a lifecycle, an invariant | yes, where they name code |
| `Reference/` | external facts, surveys, dated reviews | reviews (`Review *`) are snapshots |
| `{sessions}/` | one log per working session | snapshots (never checked) |
| `{templates}/` | note templates (the Templates core plugin points here) | — |

## How to write a note that stays true

- Name code in backticks, by symbol. Those are the claims asbuilt checks, and each binds only what it
  names; prose that names no code is not checked (and is reported as such). In backticks, write:

  ```text
  some_function()            a function
  SomeClass.method           a method or a field
  <SomeComponent />          a component
  path/to/file.py#name       the one you mean, where several files define the name
  some.config.json#build     one key of a config file (the bare path only says that the file exists)
  ```

- A path to a small TypeScript, JavaScript or Astro module binds the whole file (any change asks about the
  note); one over 600 lines binds only its default export, and a path to a Python file binds nothing by
  itself. So name the functions and types you describe.
- Commit the note; the commit stamps it. There is nothing else to run.
- When a commit is blocked, the message shows *was / now* for the code that changed and the note lines
  that mention it. Edit the note and commit again, or `asbuilt ack <note> -m "why"` if it is still right.
- When you write that something isn't there yet, say until when: the word *until*, then in backticks the
  name that will make it false. The commit that adds the name asks about that line, so it can't stay
  behind as a false statement.
- Dated records go in `{sessions}/` or are named `Reference/Review …`; they are snapshots and never block.

## Map

- [[{log}]] · [[Modules]] · [[Concepts]] · [[Reference]] · [[{logs}]]
"""

DECISIONS = """\
# {title}

Every decision that would be costly to rediscover: what was decided, when, by whom, and why. An agent never
moves a row to *Accepted*; only the user does.

## Accepted (user)

| Date | Decision | Why |
|---|---|---|

## Proposed (agent, awaiting the user)

| Date | Proposal | Why, and the strongest alternative |
|---|---|---|

## Agent decisions (easy to undo; the user can overturn them)

| Date | Decision | Why |
|---|---|---|
"""

MODULE_TEMPLATE = """\
---
tags: [module]
---
# {{title}}

> [!abstract] Role
> One sentence: what this module is for.

## What it does

## How it works

## Depends on / used by
"""

SESSION_TEMPLATE = """\
---
asbuilt: snapshot
tags: [session]
---
# {{date}} {{title}}

## Goal

## What was done

## Decisions

## Next
"""

CONCEPT_TEMPLATE = """\
---
tags: [concept]
---
# {{title}}

## In one line

## How it works
"""

NOTE_TEMPLATES = {"Module note.md": MODULE_TEMPLATE, "Session log.md": SESSION_TEMPLATE, "Concept.md": CONCEPT_TEMPLATE}

FOLDER_NOTE = "# {folder}\n\n{blurb}\n"

FOLDERS = {
    "Modules": "One note per module or package. Name the code in backticks; asbuilt checks it.",
    "Concepts": "Ideas that span modules. Name code where you make a claim about it.",
    "Reference": "External facts and dated reviews. Notes named `Review …` are snapshots.",
    vt.SESSIONS: "One log per working session. Snapshots: never checked, never block.",
}

OBSIDIAN = {
    "app.json": {},
    "appearance.json": {},
    "core-plugins.json": {
        "file-explorer": True, "global-search": True, "switcher": True, "graph": True, "backlink": True,
        "outgoing-link": True, "tag-pane": True, "properties": True, "page-preview": True,
        "templates": True, "command-palette": True, "outline": True, "word-count": True, "file-recovery": True,
    },
}

GITIGNORE = """
# Obsidian per-machine state (asbuilt new-vault)
{vault}/.obsidian/workspace.json
{vault}/.obsidian/workspace-mobile.json
{vault}/.trash/
"""

AGENTS_HEADER = """# Agent instructions

"""
CLAUDE_MD = "@AGENTS.md\n"  # Claude Code reads CLAUDE.md


def new_vault(repo: Path, vault_rel: str, *, name: str | None = None, scaffold_modules: bool = False,
              dry: bool = False) -> list[str]:
    """Create the vault and wire asbuilt in. Returns what was written or set (`dry`: what would be)."""
    repo = repo.resolve()
    return carry_out(repo, lambda w: _build(repo, vault_rel, name, scaffold_modules, w), dry)


def _refused(memory: config.MemoryConfig, key: str, why: str) -> SetupError:
    return SetupError(f'"memory.{key}" in config.json is {getattr(memory, key)!r}, {why}. Nothing was changed.')


def _memory(repo: Path, vault_rel: str, w: Writer) -> config.MemoryConfig:
    """What config.json says already of where these go, if each of them can be there."""
    p = names.folder(repo) / "config.json"
    raw = config.parse((w.read(p) or "{}").encode("utf-8", "surrogateescape"), w.rel(p))
    memory = config.read({**raw, "vault": vault_rel}).memory
    for key in ("home", "decision_log", "sessions_dir", "templates_dir"):
        if (said := getattr(memory, key)) is None:
            continue
        rel = vt.path(said)
        if key in ("home", "decision_log") and PurePosixPath(rel).suffix != ".md":
            raise _refused(memory, key, "and a note needs a name that ends in .md")
        if names.in_hidden(rel.lower()):  # to a Mac `.Trash` is `.trash`
            raise _refused(memory, key, "and that folder holds no notes")
        at = repo / vault_rel
        for part in PurePosixPath(rel).parts:  # a Mac finds `Sessions` under `sessions`; git, and the patterns in config.json, don't
            if (at / part).exists() and part not in (there := [vt.path(x.name) for x in at.iterdir()]):
                real = next((x for x in there if x.lower() == part.lower()), "another")
                raise _refused(memory, key, f"and the vault has {real!r}, not {part!r}")
            at /= part
    return memory


def _fit_together(memory: config.MemoryConfig, home: str, log: str, sessions: str, templates: str, snapshots: tuple[str, ...]) -> None:
    """Refuse places that get in each other's way: `brief` wouldn't find what `new-vault` had just made, or nothing would check it."""
    planned: list[tuple[str, str | None]] = [(f"{f}/{f}.md", None) for f in FOLDERS if f != vt.SESSIONS]  # a note, and the setting that puts it there
    planned += [(f"{templates}/{name}", "templates_dir") for name in NOTE_TEMPLATES]
    planned += [(f"{sessions}/{PurePosixPath(sessions).name}.md", "sessions_dir"), (home, "home"), (log, "decision_log")]

    def refused(why: str, *keys: str | None) -> SetupError:
        return _refused(memory, next(k for k in keys if k and getattr(memory, k) is not None), why)  # the usual places fit together

    taken: dict[str, tuple[str, str | None, bool]] = {}  # by the name as a Mac compares it: the name, the setting, and whether it is a note
    for note, key in planned:
        parts = PurePosixPath(note).parts
        for n in range(1, len(parts) + 1):
            here, is_note = "/".join(parts[:n]), n == len(parts)
            if (before := taken.get(here.casefold())) is None:
                taken[here.casefold()] = here, key, is_note
                continue
            there, other, was_note = before
            if here != there:
                raise refused(f"and {here!r} and {there!r} are the same to a Mac", key, other)
            if is_note or was_note:
                raise refused(f"and new-vault needs {here!r} for something else", key, other)
    dated = config.Config(snapshot_globs=snapshots)
    for note, key in planned:
        if key == "templates_dir":
            continue
        if vt.is_template(note, memory):
            raise refused(f"and {note!r} would be a template there", key, "templates_dir")
        if key != "sessions_dir" and config.is_snapshot("", note, cfg=dated):
            raise refused(f"and {note!r} would be a dated record there, which nothing checks", key, "sessions_dir")
    found = vt.Vault({note: vt.Note(note, "") for note, _ in planned}, memory)  # one of the two may have the usual name of the other
    if found.home is None or found.home.rel != home:
        raise refused("and that would be taken for the home note", "decision_log")
    if found.decision_log is None or found.decision_log.rel != log:
        raise refused("and that would be taken for the decision log", "home")


def _build(repo: Path, vault_rel: str, name: str | None, scaffold_modules: bool, out: Writer) -> None:
    vault = repo / vault_rel
    memory = _memory(repo, vault_rel, out)
    log = vt.path(memory.decision_log or vt.DECISION_LOG)
    sessions, templates = vt.path(memory.sessions_dir or vt.SESSIONS), vt.path(memory.templates_dir or vt.TEMPLATES)
    snapshots = (f"{escape(sessions)}/*", "Reference/Review *", f"{escape(templates)}/*")
    there = vt.usual_home(p.name for p in vault.glob("*.md"))
    home = vt.path(memory.home or there or vt.HOME)
    _fit_together(memory, home, log, sessions, templates, snapshots)
    project = repo.name
    name = name or f"{project} vault"

    def w(path: Path, text: str) -> None:
        if out.read(path) is None:  # never overwrite a note or config the project already has
            out.write(path, text)

    for usual, blurb in FOLDERS.items():
        folder = sessions if usual == vt.SESSIONS else usual
        title = PurePosixPath(folder).name
        w(vault / folder / f"{title}.md", FOLDER_NOTE.format(folder=title, blurb=blurb))
    if memory.home is None and there and there.lower() != vt.HOME.lower():  # `asbuilt brief` would read the empty Home instead
        out.say(f"keep {vault_rel}/{home} as the vault's front page, without a Home.md next to it")
    else:
        w(vault / home, HOME.format(name=name, project=project, today=date.today().isoformat(), log=PurePosixPath(log).stem,
                                    sessions=sessions, logs=PurePosixPath(sessions).name, templates=templates))
    w(vault / log, DECISIONS.format(title=PurePosixPath(log).stem))
    for file, text in NOTE_TEMPLATES.items():
        w(vault / templates / file, text)
    for fname, data in {**OBSIDIAN, "templates.json": {"folder": templates}}.items():
        w(vault / ".obsidian" / fname, json.dumps(data, indent=2) + "\n")

    if scaffold_modules:
        from . import symbols as sy
        # Same discovery as stamping (src/, benchmark/src/, flat packages…), plus files not committed yet:
        # a new project runs new-vault before its first commit.
        idx = sy.index(repo, "WORKTREE", untracked=True)
        has_symbols = {s.path for s in idx.symbols}
        for path in sorted(idx.files):
            if path.endswith("__init__.py") or path.endswith(".d.ts"):
                continue
            if path not in has_symbols and not path.endswith(".py"):
                continue  # a TS barrel that only re-exports: its symbols are documented where they live
            rel = Path(path)
            m = re.search(r"(?:^|/)src/", path)
            shown = path[m.end():] if m else path  # drop the leading …/src/ for the note name
            stem = "-".join(Path(shown).with_suffix("").parts)
            # H1 names the file so resolution prefers this module; no backticks, so nothing binds yet.
            w(vault / "Modules" / f"{stem}.md",
              f"# {rel.as_posix()}\n\n> [!abstract] Role\n> (describe what this module is for)\n\n## What it does\n\n## How it works\n")

    # .gitignore entries Obsidian needs
    gi = repo / ".gitignore"
    ignored = out.read(gi) or ""
    if not re.search("(asbuilt|livedocs) new-vault", ignored):
        out.write(gi, ignored + ("" if not ignored or ignored.endswith("\n") else "\n") + GITIGNORE.format(vault=vault_rel))

    # asbuilt config with the vault's snapshot conventions, then the gate and adapter
    install.install_config(repo, vault_rel, snapshots, w=out)
    install.install_git(repo, out)
    install.install_gitguardian(repo, vault_rel, w=out)
    install.install_claude(repo, w=out)

    # AGENTS.md: append the block, creating the file if the project has none
    if out.read(repo / "AGENTS.md") is None and out.read(repo / "CLAUDE.md") is None:
        out.write(repo / "AGENTS.md", AGENTS_HEADER)
        out.write(repo / "CLAUDE.md", CLAUDE_MD)
    install.install_agents_block(repo, vault_rel, w=out, extra=(
        f"Write notes in `{vault_rel}/` (see `{vault_rel}/{home}` for the layout); commit them and they are "
        f"stamped. Session logs go in `{sessions}/` and are never checked.\n"))
