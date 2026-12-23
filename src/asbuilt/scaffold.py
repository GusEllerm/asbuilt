"""`asbuilt new-vault`: scaffold an Obsidian vault for a project and wire asbuilt into the repo.

Creates the vault (folders, Home, templates, minimal .obsidian/ so Obsidian opens it as a vault),
.asbuilt/config.json with sensible snapshot globs, the git ignore entries Obsidian needs, the gate
and harness adapter (same as `asbuilt init`), and an AGENTS.md block — creating AGENTS.md if the
project has none. With --scaffold-modules it also seeds one empty note per source module, without
code mentions, so nothing binds until someone writes a claim.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import install

HOME = """\
# {name}

This vault is the long-term memory for **{project}**. Agents and people write it as the code takes shape;
`asbuilt` keeps the notes honest: every note that names code in backticks is bound to that code, and a
commit that changes the code is blocked until the note is updated or acknowledged.

## Where things go

| Folder | Holds | Checked against code? |
|---|---|---|
| `Modules/` | one note per module or package: what it does, how it works, what depends on it | yes |
| `Concepts/` | ideas that span modules: an architecture, a lifecycle, an invariant | yes, where they name code |
| `Reference/` | external facts, surveys, dated reviews | reviews (`Review *`) are snapshots |
| `Sessions/` | one log per working session | snapshots (never checked) |
| `Templates/` | note templates (the Templates core plugin points here) | — |

## How to write a note that stays true

- Name code in backticks, by symbol. Those are the claims asbuilt checks, and each binds only what it
  names; prose that names no code is not checked (and is reported as such). In backticks, write:

  ```text
  some_function()            a function
  SomeClass.method           a method or a field
  <SomeComponent />          a component
  some.config.json#build     one key of a config file (the bare path binds the whole file)
  ```

- A path to a small code module binds the whole file (any change asks about the note); a large one
  (over 600 lines) binds only its default export, so name the functions and types you describe.
- Commit the note; the commit stamps it. There is nothing else to run.
- When a commit is blocked, the message shows *was / now* for the code that changed and the note lines
  that mention it. Edit the note and commit again, or `asbuilt stamp <note> --ack --reason "…"` if the
  note is still right.
- Dated records go in `Sessions/` or are named `Reference/Review …`; they are snapshots and never block.

## Map

- [[Modules]] · [[Concepts]] · [[Reference]] · [[Sessions]]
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

FOLDER_NOTE = "# {folder}\n\n{blurb}\n"

FOLDERS = {
    "Modules": "One note per module or package. Name the code in backticks; asbuilt checks it.",
    "Concepts": "Ideas that span modules. Name code where you make a claim about it.",
    "Reference": "External facts and dated reviews. Notes named `Review …` are snapshots.",
    "Sessions": "One log per working session. Snapshots: never checked, never block.",
}

OBSIDIAN = {
    "app.json": {},
    "appearance.json": {},
    "core-plugins.json": {
        "file-explorer": True, "global-search": True, "switcher": True, "graph": True, "backlink": True,
        "outgoing-link": True, "tag-pane": True, "properties": True, "page-preview": True,
        "templates": True, "command-palette": True, "outline": True, "word-count": True, "file-recovery": True,
    },
    "templates.json": {"folder": "Templates"},
}

GITIGNORE = """
# Obsidian per-machine state (asbuilt new-vault)
{vault}/.obsidian/workspace.json
{vault}/.obsidian/workspace-mobile.json
{vault}/.trash/
"""

AGENTS_HEADER = """# Agent instructions

"""


def new_vault(repo: Path, vault_rel: str, *, name: str | None = None, scaffold_modules: bool = False,
              dry: bool = False) -> list[str]:
    """Create the vault and wire asbuilt in. Returns what was written or set (`dry`: what would be)."""
    repo = repo.resolve()
    out = install.Writer(repo, dry)
    vault = repo / vault_rel
    project = repo.name
    name = name or f"{project} vault"

    def w(path: Path, text: str) -> None:
        if out.read(path) is None:  # never overwrite a note or config the project already has
            out.write(path, text)

    for folder, blurb in FOLDERS.items():
        w(vault / folder / f"{folder}.md", FOLDER_NOTE.format(folder=folder, blurb=blurb))
    w(vault / "Home.md", HOME.format(name=name, project=project))
    w(vault / "Templates" / "Module note.md", MODULE_TEMPLATE)
    w(vault / "Templates" / "Session log.md", SESSION_TEMPLATE)
    w(vault / "Templates" / "Concept.md", CONCEPT_TEMPLATE)
    for fname, data in OBSIDIAN.items():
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
    install.install_config(repo, vault_rel, ("Sessions/*", "Reference/Review *", "Templates/*"), w=out)
    install.install_git(repo, out)
    install.install_gitguardian(repo, vault_rel, w=out)
    install.install_claude(repo, w=out)

    # AGENTS.md: append the block, creating the file if the project has none
    if out.read(repo / "AGENTS.md") is None and out.read(repo / "CLAUDE.md") is None:
        out.write(repo / "AGENTS.md", AGENTS_HEADER)
    install.install_agents_block(repo, vault_rel, w=out, extra=(
        f"Write notes in `{vault_rel}/` (see `{vault_rel}/Home.md` for the layout); commit them and they are "
        "stamped. Session logs go in `Sessions/` and are never checked.\n"))
    return out.log
