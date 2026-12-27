# asbuilt: the guide

The [README](https://github.com/GusEllerm/asbuilt#readme) says what asbuilt is for and gets you started. This is the rest,
in the order you are likely to need it.

- [Setting up](#setting-up)
- [Writing notes](#writing-notes)
- [At the commit](#at-the-commit)
- [Briefing an agent](#briefing-an-agent)
- [CI](#ci)
- [Auditing a note](#auditing-a-note)
- [Settings](#settings)
- [Commands](#commands)
- [API signature changes](#api-signature-changes)
- [Secret scanners](#secret-scanners)
- [Upgrading](#upgrading)
- [What it can and can't tell you](#what-it-can-and-cant-tell-you)

## Setting up

You need git, Python 3.12 or later (`uv` fetches it) and [drift](https://github.com/fiberplane/drift), on macOS or Linux.
`asbuilt`'s only Python dependency is the tree-sitter TypeScript parser.

### A new vault

`asbuilt new-vault docs/vault` makes:

- **the vault:** `Home.md` with a dated status, a reading order and how to work here; a `Decision Log.md`; folders for
  `Modules/`, `Concepts/`, `Reference/`, `Sessions/` and `Templates/`; and enough of `.obsidian/` for Obsidian to open the
  folder as a vault. `--scaffold-modules` adds an empty note for each source module.
- **the gate:** a pre-commit hook in `.githooks/`, switched on for this clone, and the settings in `.asbuilt/config.json`.
- **what agents read:** a section in `AGENTS.md` (made, with a `CLAUDE.md` that imports it, if the project has neither), and
  a Claude Code hook that lists the affected notes when an agent finishes a turn.

`--dry-run` lists all of it and changes nothing.

If your home note, decision log, session logs or templates should have other names, say so under [`memory`](#memory) in
`.asbuilt/config.json` before you run it: `new-vault` makes them in those places. Where they can't work it refuses, says why
and writes nothing. That goes for a home note or a decision log among the session logs or templates, for instance, where
nothing would check it.

### Notes you already have

`asbuilt init --vault docs/notes` sets up the same around an existing folder, and leaves the notes alone. A commit binds the
notes it adds or edits, so the notes you committed earlier need `asbuilt stamp --all` once. It binds each to the code it
names, as both stand. That makes no claim that a note is right, and `asbuilt brief` says of such a note that nobody has
checked it until somebody edits or acks it.

### Every clone

Git doesn't switch on a repository's hooks by itself, so each clone needs `asbuilt init` once (or
`git config core.hooksPath .githooks`). [CI](#ci) covers the clones that don't.

`init` replaces only text it wrote. A hook of your own, other tools' lines and an existing hooks folder stay as they are, and
it says so when that leaves the gate inactive, with the line to add and the file it goes in. That includes husky, pre-commit
and lefthook, which each keep their hooks in a file of their own.

In `AGENTS.md`, the section that `init` and `new-vault` write stands between two lines, `<!-- >>> asbuilt >>> -->` and
`<!-- <<< asbuilt <<< -->`. The next `init` replaces what is between them and nothing else, so write your project's own rules,
and anything about how your vault is laid out, above or below them.

### Obsidian and other apps that commit

Apps run hooks with a minimal `PATH`. `init` records where `asbuilt` and `drift` are in the clone's own git config
(`asbuilt.launcher` and `asbuilt.drift`, never committed), and the hook also looks in `~/.local/bin`, `/opt/homebrew/bin` and
`/usr/local/bin`. What is recorded stays while it works. Only a copy in a project's virtual environment gives way to an installed
one, and a copy that `uvx` made to whichever `asbuilt` runs `init` next.

## Writing notes

Only names in backticks count, and each binds what it names. Prose is never read.

| You write | It binds |
|---|---|
| `` `refresh_session()` ``, `` `refresh_session` `` | a function |
| `` `Session.expires` `` | a method or field, and not the rest of the class |
| `` `<ProjectCard />` `` | a component |
| `` `MAX_AGE` `` | a constant |
| `` `src/shop/sessions.py#load` `` | the `load` in that file |
| `` `package.json#scripts.build` ``, `` `pyproject.toml#project.version` `` | one key of a JSON or TOML file |
| `` `deploy/fly.yaml` ``, `` `scripts/release.sh` ``, `` `./Makefile` `` | the whole file; one at the root whose name doesn't show that it is a file needs the `./` (`Makefile`, `requirements.txt`, `README.md`) |
| `` `package.json` `` | that the file exists, and nothing in it |
| `` `package.json#*` ``, `` `src/server.ts#*` `` | the whole file, whatever its size |

### What each language can name

| Language | Files | Names |
|---|---|---|
| Python | `.py` | functions, classes, methods, class attributes, module constants |
| TypeScript, JavaScript | `.ts .tsx .mts .cts .js .jsx .mjs .cjs` | functions and arrow-function constants, classes and interfaces and their members, type aliases, enums, constants, default exports, and keys of top-level object literals (`SET_TOKENS.kitchen.background`, also inside `defineConfig({…})` and `z.object({…})`) |
| Astro | `.astro` | the component, by its file's name, and what its frontmatter declares |
| JSON, TOML | `.json .jsonc .toml` | keys, by their path. In the usual config files (`package.json`, `tsconfig.json`, `*.config.json`, any `.jsonc` or `.toml`) a key is also found without the file's name |

Comments, whitespace, quote style, optional semicolons, trailing commas and redundant parentheses never count as a change.
In TypeScript, `@/components/Header` follows the `paths` in `tsconfig.json`; a name re-exported by a barrel resolves to its
definition; a default export is also found by its file's name.

Code is found wherever it is, except in tests, environments, build output, `docs/`, `examples/` and `scripts/`. Set
[`code_roots`](#settings) to pin it.

### Paths to code

A path to a TypeScript, JavaScript or Astro module of up to 600 lines binds the whole file, so any change to it asks about
the note. A path to a longer one binds only its default export: name the functions and types you describe. On one project,
binding every named file whole asked 931 questions in 338 commits, half of them about one 1,600-line file. The limit brings
that to about 362 and still catches five of six sampled changes that the default export alone missed. `path_anchors`
[sets it](#settings).

A path to a Python file binds nothing by itself, unless `path_anchors` is `"file"`. A path never binds another note, an image or
other media, a font, an archive or a lockfile.

### Names that several files define

If two files define `load`, a note that says `load` binds neither, and the commit that contains the note says what to write
instead: `` `src/shop/sessions.py#load` ``. A note prefers its own module (one titled `# src/shop/sessions.py`, say, or
named after it), and the files it names elsewhere. Once a name is bound, it keeps that meaning: another `load` that turns
up later changes nothing. To say that a name is somewhere else now, name the file in the same paragraph, or in the title; the
commit confirms it. `asbuilt coverage` lists the names nothing checks.

### Code that isn't there yet

A note can come before its code. The commit that adds a name binds the notes that already use it, and says so, because they
describe it as it was planned.

When you write that something is missing, say until when:

```markdown
There is no export command yet, until `run_export()`.
```

The commit that adds `run_export()` then asks about that line, so it can't stay behind as a false statement.

### Dated records

Session logs, reviews and reports describe the code as it was. Put `asbuilt: snapshot` in the note's frontmatter, or list
patterns in `snapshot_globs`. Snapshots bind nothing and never block. `new-vault` sets this for `Sessions/`, `Templates/`
and `Reference/Review …`.

### Notes that are cheap to keep

- Name symbols, not files. Each path to a file asks about every change to it.
- Give exported names one meaning across the repo.
- Say what the code does for its reader, not how it does it line by line.
- Make dated notes snapshots. In one vault they held 44% of everything bound.

## At the commit

```
edit code ──► git commit
              │  does a note name what changed, and was the note not edited with it?
              ├─ no, or the change can't matter ──► the commit passes
              └─ yes ──► it stops: was … now … note lines 13, 30
                         edit the note, git add it, commit again
                         or, if it is still right: asbuilt ack <note> -m "<why>", commit again
```

**What can't matter** goes through without a question: comments and formatting, code that moved unchanged, and
changes to parts of a class or file that the note doesn't name. The commit records that it was let through. A project can add
[other versions of the actions](#when-a-bot-updates-actions) in a GitHub workflow.

**`asbuilt ack`** takes any number of notes, with a reason for each group:

```sh
asbuilt ack Gate.md "Design/CLI.md" -m "only the log format changed" Setup.md -m "a local was renamed"
```

It stages the two files it writes, so all that is left is to commit. With no arguments it settles whatever can't matter and
lists the notes that need you. There is no way to ack everything at once.

**Before you commit,** `asbuilt affected` lists the notes your changes touch and `asbuilt check <note>` shows what changed
for one.

**The records** are `drift.lock` at the root of the repo, and `.asbuilt/stamps.jsonl` in the vault: one line per note, with
the hashes it was checked against, when, and why. Commit both. Branches that touched different notes merge cleanly. If git
reports a conflict in either file, settle the ones in your code and notes first, then run `asbuilt ack`: it keeps the records
of both sides, and lists the notes that need another look. When a merge combines two edits of one note, `asbuilt ack` stamps
the result.

Commands that write the records take turns, so agents can ack in parallel. One that has waited for a minute gives up and says so.

### Check what you wrote

The gate sees that a note was edited, not that the edit is right. In three gated projects, the edits in 28 commits wrote at least
93 wrong statements into the notes. So the section that `asbuilt init` writes to `AGENTS.md` has this rule, with your vault's path:

```markdown
When your change edits code and notes, check what you wrote before you commit: read `git diff --staged -- 'docs/vault'`
and check each new statement against the code as it is now. Correct what is wrong, then commit.
```

It is a rule and not part of the gate: no commit stops for it. A plain diff of the notes is all the agent needs. Claude Opus kept to
the rule at the end of long sessions too, and corrected far more of the new errors than without it ([Measured](#measured)).

**For a note that matters, or with a smaller model, give the check to a fresh agent:** one that didn't make the change and has
nothing else to do. In one round of trials, Claude Sonnet corrected 56% of the known errors as the agent that commits, and 78% as a
fresh one. With Opus it was 87% and 96%. A fresh agent used about 1.7 times the tokens.

### Check what you left

An edit counts as the answer for the whole note, also for the lines that it didn't touch. If you want to be asked about those, set
[`"untouched": "ask"`](#settings). A commit that edits a note and changes code then stops once, if the edit left lines that name
that code:

```text
asbuilt: commit stopped, once. Lines 5 and 8 of Modules/Sessions.md name code that this commit changes, and your edit left them as they were.

Check each of them against the code as it is now. Correct what is wrong and `git add` the note, and leave what is right as it is. Then commit again, also if nothing was wrong.
```

- **To answer, commit again.** There is nothing to ack. It stops again only if there are other lines to look at, if a file with that
  code has changed once more, or if another commit came in between.
- **It doesn't ask about** a paragraph, list item or table row that the edit changed, a change that can't matter, a note that is new
  or was never bound, a [dated record](#dated-records), or a commit that changes nothing but notes. Nor can it point at a line that is
  wrong now but doesn't name the code that changed.
- **What it has shown** is kept in `.git/asbuilt-untouched.json`, or in a linked worktree in that worktree's own folder under
  `.git/worktrees/`. It is never committed, and the commit that goes through deletes it.
- **With [`"gate": "branch"`](#asking-once-per-branch),** a commit on a branch doesn't stop. It prints the same line numbers, and
  nothing asks about them later, so read them then.

It is off by default, because it stops commits that were about to go through: in five projects, 22 of 64 past commits that edited a
note and changed code, for 1 to 11 lines each.

### Asking once per branch

Agents that commit often get asked about the same note again and again: in nine projects, 65% of acks repeated a note that
had been acked earlier the same day. If you work in branches and merge through pull requests, ask once per branch:

```sh
asbuilt init --gate branch
```

Commits on a branch then go through and list the notes that wait. `asbuilt ack` settles them when the branch is ready, and
`asbuilt verify` in [CI](#ci) stops the merge until they are, so make that job required. Commits to the default branch are
asked about as usual.

## Briefing an agent

`asbuilt brief` prints, in at most about 2,000 tokens:

- the project's status, from `Home.md`, and how old each part of it is;
- what was committed and merged since;
- the newest decisions, the open questions, and what the last session left to do;
- which notes were checked against the code, which changed since, and which nothing checks;
- what to read next, with each note's size.

`asbuilt brief session expiry` or `asbuilt brief src/shop/sessions.py` lists the notes about a task instead of the reading
order, each with the section that says most about it:

- **by words,** anywhere in a note. A word counts for more the fewer sections have it.
- **by code,** if a note is bound to what you name. A file or a folder counts for more than any words do. A function or a class
  counts for more the fewer notes are bound to it. If its name is one word in small letters, write it as code: `add()`.

[Dated records](#dated-records) come after all other notes.

It needs no setup if your notes have the usual names, and leaves out what it can't find:

- **the home note,** at the top of the vault: `Home.md`, `Start Here.md`, `Index.md`, `README.md` or `Status.md`, or else the
  first note there with a heading about the status;
- **the decision log:** a note called `Decision Log`, `Decisions` or `Decision`;
- **the session logs:** the notes in a folder with "session" in its name.

`new-vault` makes one of each. If yours have other names, set their paths under [`memory`](#memory). Then only that path counts:
if there is no note at it, `brief` says so, and doesn't take another one for it.

Dates come from the decisions themselves or from `git blame`, so a status nobody has touched for a month says so. A shallow
clone hasn't the history for that, and `brief` says so too.

It also names the notes that nothing vouches for: those that were stamped as [dated records](#dated-records) and no longer are,
which `asbuilt ack` settles, and those the check can't say anything about. If the records are missing, damaged or in a merge
conflict, it says that nothing was checked and prints the rest.

### At the start of every session

`asbuilt init --brief-hook` gives the brief to each new Claude Code session before its first task, and again after `/clear`. A session that is
resumed, forked or compacted has its context, or a summary of it, and gets nothing. The hook is off until you ask for it. Later runs of `init`
keep it, and `asbuilt init --no-brief-hook` takes it out. `--shared` puts it in the project's settings, for everybody. If your project
has a hook of its own that runs `asbuilt brief` there, `init` leaves it at that.

Claude Code takes at most 10,000 characters from a hook, so this brief has at most 9,500. If yours is longer, it is trimmed in this order:
what to read next, the newest decisions, the commits, the last session, the status. How this checkout stands and which notes to
trust go last. The brief then ends with a line that says so, and `asbuilt brief` prints all of it.

If the check of the notes takes longer than 11 seconds, the brief comes without it, and says to run `asbuilt verify`. In a sparse
checkout, where the check needs a complete copy first, that copy gets 4 of the 11.

## CI

Hooks don't run on merges and rebases, or with `--no-verify`. The same check in CI covers those:

```yaml
# .github/workflows/asbuilt.yml
name: asbuilt
on: [push, pull_request]
jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }                # verify needs the history, to tell code that moved from code that is gone
      - run: curl -fsSL https://drift.fp.dev/install.sh | sh && echo "$HOME/.local/bin" >> "$GITHUB_PATH"
      - uses: astral-sh/setup-uv@v5
      - run: uv tool install asbuilt
      - run: asbuilt verify
```

`verify` exits with 1 if a note needs somebody, and 2 if it could not check, for instance because drift is missing or the
records are [from before 0.5](#from-before-05-or-from-livedocs). It also names, without failing, notes that were committed
without the gate, that a merge put together, or whose code arrived in a merge, and says why a note is `unknown`.

It warns about merged pull requests that a note still calls open, as in `PR #51 (open)`, `waiting for PR #51` or `- [ ] merge PR #51`,
and names the line and the commit that merged them. That covers every note but [dated records](#dated-records), also those without a
stamp. It goes by the commits that the checkout has, and asks nothing of GitHub. A warning never makes `verify` fail, and isn't in `--json`.
A number is taken for a pull request of this repository. For another one, write `PR owner/repo#51`.

With the [pre-commit](https://pre-commit.com) framework, the gate is as follows. It runs the `asbuilt` on your `PATH`, whatever
`rev` says:

```yaml
- repo: https://github.com/GusEllerm/asbuilt
  rev: v0.8.0
  hooks: [{ id: asbuilt-gate }]
```

### When a bot updates actions

A path to a workflow binds the whole file, so a Dependabot pull request that only updates actions asks about each note that
names one, and `verify` fails until somebody has looked. To let those through, set `"action_versions": "pass"` in
`.asbuilt/config.json`. It covers a version for a version, and a commit for a commit, on the `uses:` lines of steps, when
nothing else in the file changed, also in an `action.yml`. Still asked about is a note that names the file as
`` `ci.yml#*` ``, or that writes out a version or a commit that changed: with its `v` (`v5`, `v5.1`), or the exact number
(`5.1.0`). A note that says it in other words ("one major behind", "checkout 5") is not, so write `v5` where it matters.

## Auditing a note

A note that passes the gate can still be wrong. In three gated projects, two audits per note found about five real faults in
each. An ack says that one change didn't make the note wrong. It doesn't say that the note is right.

So have an agent audit your notes from time to time. **Choose them by how much depends on them:** those that every session
reads, say, or that somebody follows when a mistake is expensive.

Give the agent this, with the note's path:

```text
Audit one note of this project's documentation: <path>. Find the statements in it that are wrong.

A fault is a statement that is wrong as the project stands today, and could mislead somebody who relies on it:
- The code does something else.
- A name, a value, a condition or an order is different.
- Something that the note calls missing, open or planned is there, or the other way round.
- Another note or the commit log shows that it no longer holds.

These are not faults: a line number that has moved, something that the note leaves out, style, a plan, an opinion,
or a statement that says when it was true ("on 3 September it did X").

Read the whole note first. Then check its statements against the code, the other notes and the commit log.
Check each fault before you record it. Record its line, what the note says, what is true, and the evidence
(path:line, or a commit). Leave out a doubt that you couldn't settle. It is fine to find none.
Don't change any file.
```

Then:

- **For a note that matters, have it audited twice,** by a second agent that doesn't see the first one's list. In the project where
  that was compared, two audits of a note found 4.5 faults between them, and one found 3.3.
- **Correct only the statements that were shown to be wrong.** Don't rewrite the note, and leave the other paragraphs as they are,
  line breaks included. New wording is one more thing that nobody has checked.
- **Commit the note.** That stamps it, as [any edit does](#at-the-commit). asbuilt keeps no record of an audit.

## Settings

`.asbuilt/config.json`, at the root of the repo. Only `vault` has to be there:

```json
{
  "vault": "docs/vault",
  "snapshot_globs": ["Sessions/*"],
  "untouched": "ask"
}
```

| Key | Default | |
|---|---|---|
| `vault` | | the folder of notes |
| `snapshot_globs` | `[]` | notes that are [dated records](#dated-records), as patterns from the vault |
| `gate` | `"commit"` | `"branch"`: [ask once per branch](#asking-once-per-branch) |
| `code_roots` | found | where the code is: `["lib", "services/api"]` |
| `untouched` | `"pass"` | `"ask"`: a commit that edits a note and changes code [stops once](#check-what-you-left), for the lines that name that code and that the edit left as they were |
| `action_versions` | `"ask"` | `"pass"`: [other versions of the same actions](#when-a-bot-updates-actions) in a GitHub workflow don't ask |
| `ignore_paths` | `[]` | paths that never bind, and whose commits pass untouched: `["content/**"]` for a site edited from Obsidian |
| `path_anchors` | `600` | the line limit for [paths to code](#paths-to-code); `"file"`: always the whole file, also for a Python file and a bare module name (`` `server` ``); `"default-export"`: never |
| `memory` | | where the home note, the decision log, the session logs and the templates are, if they have [names of their own](#memory) |

A change to `path_anchors` or `code_roots` applies to a note when it is next edited, or to all of them with `asbuilt rebind`.
The other settings apply at once, except that a note which is no longer a dated record waits for `asbuilt ack`. A setting with a
value it can't have stops every command, and the message names it.

### Memory

`brief`, `new-vault` and the gate find the notes that a session starts from by [their usual names](#briefing-an-agent). If yours
have others, say which. Leave out what has a usual name:

```json
{
  "vault": "docs/vault",
  "memory": {
    "home": "guide/Front page.md",
    "decision_log": "adr/Log.md",
    "sessions_dir": "journal",
    "templates_dir": "forms",
    "home_max_words": 3000
  }
}
```

| Key | Without it | |
|---|---|---|
| `home` | `Home.md` and the like | the note with the status and the reading order |
| `decision_log` | `Decision Log.md` and the like | the note with the decisions and the open questions |
| `sessions_dir` | any folder with "session" in its name | the folder of session logs |
| `templates_dir` | `Templates` | the folder of templates, which `brief` leaves out |
| `home_max_words` | `2000` | the commit that makes the home note longer than this passes, and says once that it has grown too long to read first. `0`: never |

The paths are from the vault. Session logs in a folder of your own are [dated records](#dated-records) only if `snapshot_globs`
(`"journal/*"`) or their frontmatter says so. `new-vault` adds the pattern by itself, and `init` doesn't.

## Commands

Inside the repo none of them needs `--repo` or `--vault`.

| Command | Does |
|---|---|
| `asbuilt new-vault <path>` | [makes a vault](#a-new-vault) and sets everything up |
| `asbuilt init [--vault <path>]` | sets up the gate for [notes you have](#notes-you-already-have); again in a new clone or after an upgrade. `--shared` puts the Claude Code hook in the project's settings, `--read-gate` also reports on each note an agent reads, `--brief-hook` [briefs every new session](#at-the-start-of-every-session) |
| `asbuilt brief [<words or paths>]` | [briefs an agent](#briefing-an-agent) |
| `asbuilt affected` | the notes your uncommitted changes touch; `--cached` for the staged ones |
| `asbuilt check <note>` | one note: `fresh`, `changed`, `broken` (what it names is gone), `unknown` (nothing to compare) or `snapshot` |
| `asbuilt ack [<note> … -m "<why>"] …` | says that notes are [still right](#at-the-commit) |
| `asbuilt stamp <note>`, `asbuilt stamp --all` | binds one note now, or every note that never was. Commits do this for you |
| `asbuilt coverage` | what in each note is checked, which names no longer exist, and which are ambiguous |
| `asbuilt verify` | checks every note, for [CI](#ci) |
| `asbuilt rebind` | binds unedited notes by the current rules, after an [upgrade](#upgrading) or a changed setting |
| `asbuilt compact` | leaves one stamp for each note where merges left several, and none for a note that is gone |
| `asbuilt signatures` | [exported API changes](#api-signature-changes) |

`check`, `affected`, `verify`, `coverage` and `signatures` take `--json`.

## API signature changes

For tools that gate API changes, `asbuilt signatures --cached --json` lists the exported API that the staged changes alter
(`--rev <commit>`: that commit against its first parent):

```json
[{"path": "src/api.ts", "qualname": "fileCard", "kind": "signature",
  "was": "function fileCard(id: string, opts = { draft: false }): Card",
  "now": "function fileCard(id: string, opts = { draft: true }): Card"}]
```

`kind` is `signature`, `added` or `removed`. Exported means `export`ed in TypeScript and JavaScript (declarations,
`export { … }` clauses under their public names, the default export under its own, non-private members of exported classes,
and what an exported namespace exports, as `Geo.area`), and listed in `__all__`, or public by name, in Python. A signature
is the name, parameters with their defaults, return and type parameters, async or generator, whether it is the default
export, and class heritage; field types; all of an interface, type alias or enum; a constant's declared type.
Bodies, comments, formatting, decorators and field values never count. The exit status is 0 whatever is found, and nonzero
only on an error. It needs no vault.

## Secret scanners

`drift.lock` and `stamps.jsonl` hold hashes of your own code's syntax. Anyone who can read them can read the code they came
from, and they give access to nothing. A scanner can still take a hash next to a name like `get_access_token` for a leaked
token.

`init` and `new-vault` list both files in `.gitguardian.yaml`, which ggshield reads. For GitGuardian's repository monitoring,
add the same two paths as exclusions in the workspace's settings, and mark earlier alerts on them as false positives. For
another scanner, exclude the same two files.

## Upgrading

```sh
uv tool upgrade asbuilt
asbuilt init                # in each project: updates the text it wrote
asbuilt rebind              # binds unedited notes by the new rules
git add -A && git commit
```

If asbuilt was installed with a version, as in `uv tool install asbuilt==0.6.1`, `uv tool upgrade` keeps to that version and says
"Nothing to upgrade". `uv tool install asbuilt@latest` gets the newest one, and upgrades work from then on.

**Without `asbuilt init`, the agents in a project don't get new instructions.** In 0.8 that is the rule to [check what they
wrote](#check-what-you-wrote) before they commit. `init` replaces what stands between [its two lines](#every-clone) in `AGENTS.md`, with
any words of your own in there. A section without those lines that somebody has edited stays as it is, and `init` says nothing about
the rule: copy it in yourself.

`rebind` leaves alone a note whose code changed since somebody last checked it, and lists it. A name that is bound to one file
stays there as long as that code is there. A plain word, such as `status`, that is bound to nothing stays so if only code
written after the note has that name: `asbuilt coverage` lists those, with what to write if the note does mean that code. What
each version changed is in the [changelog](https://github.com/GusEllerm/asbuilt/blob/main/CHANGELOG.md).

### From 0.5

The commands above are all that most projects need. What to know:

- **Upgrade everything that works in the same checkout together,** for instance the command and a project's own virtual
  environment. 0.6 has a lock of its own, `asbuilt-write.lock` in git's own folder. The two versions don't wait for each other,
  so what one writes, the other can overwrite. A sandbox that agents work in has to let them write in that folder.
- **`AGENTS.md`:** `init` puts [the two lines](#every-clone) around the section it wrote. If somebody has edited that section, it
  stays as it is, without the lines, and `init` mentions it only if something important is missing from it. To have it kept up to
  date again, put the two lines around it yourself: the next `init` replaces what is between them.
- **`"file_anchors"` in the settings** stops every command. Write `"path_anchors": "file"` in its place, or delete it if it is
  `false`.
- **CI needs `fetch-depth: 0`,** as in [the example](#ci). Without the history, `verify` can't tell whether code moved, and asks.
- **A project that already runs 0.5 can still have older stamps,** of notes that nobody has touched since. 0.5 read them and 0.6
  doesn't. If `asbuilt init` or `verify` stops at one, go on with the next section.
- **A few commands are gone:** `survey`, `replay`, `grade`, `install-hooks` (it is `init`), `init --bypass-log`, and `livedocs` as
  another name for `asbuilt`. The [changelog](https://github.com/GusEllerm/asbuilt/blob/main/CHANGELOG.md) has the details.

### From before 0.5, or from livedocs

`asbuilt` was called `livedocs` until 0.3. Since 0.6 it reads what 0.5 wrote, and nothing older. Where it finds something older, its gate
blocks the commit, `verify` and `init` end with 2, and each prints what to run. 0.5.1 reads both, and brings a project up to date
once and for all. `uvx` runs it without installing it.

**1. Get the newest version** on each machine: `uv tool install asbuilt@latest`, or if it still has the old package:

```sh
uv tool uninstall livedocs && uv tool install asbuilt
```

A project whose hook still calls `livedocs` now blocks each commit with `livedocs: not found … install it`. Don't install it: go
on with step 2. Don't rely on being stopped, either. If the hook still finds an old copy, in the project's virtual environment for
instance, that goes on checking as before and says nothing.

**2. Bring the project up to date,** with nothing uncommitted. In a sparse checkout, run `git sparse-checkout disable` first.

```sh
uvx 'asbuilt==0.5.1' init && uvx 'asbuilt==0.5.1' compact && uvx 'asbuilt==0.5.1' rebind
```

`init` moves the two `.livedocs/` folders, updates the text it wrote, and names any other file that points into them.

**3. Settle the notes that `rebind` leaves.** It lists them: their code changed, or they were edited past the gate. Read each
against its code, and correct or delete it if it is wrong. Then stage everything and ack them, also those you corrected:

```sh
git add -A
uvx 'asbuilt==0.5.1' ack <note> <note> -m "<why>"
uvx 'asbuilt==0.5.1' compact && uvx 'asbuilt==0.5.1' rebind
```

You are done when `rebind` names none any more. If it still does, the code of that note can't be parsed: put that right, and
run the last line again.

**4. Change what `init` doesn't:**

| Where | Instead of | Write |
|---|---|---|
| `.asbuilt/config.json` | `"file_anchors": true` | `"path_anchors": "file"` (if it is `false`, delete it) |
| `.pre-commit-config.yaml` | `livedocs-gate` | `asbuilt-gate`, with `rev: v0.8.0` |
| the environment | `LIVEDOCS_VAULT` | `ASBUILT_VAULT` |
| CI, hooks and scripts of your own | `livedocs` | `asbuilt`; the old command is gone |

Don't leave a hook that still runs `livedocs` 0.2. In a project that has moved, it lets every commit through without checking
anything, and doesn't say so.

**5. Let the new version finish, and commit:**

```sh
asbuilt init                  # adds the two lines to AGENTS.md, and records where the new version is
git add -A && git commit
```

Run the installed `asbuilt` here, not `uvx asbuilt`: [apps that commit](#obsidian-and-other-apps-that-commit) use the copy that
`init` records, and until now that was uvx's copy of 0.5.1.

`asbuilt verify` now ends with 0. Every other clone needs `asbuilt init` once after it has pulled this. If the pull leaves a
`.livedocs/` in the vault with nothing but a `cache/` in it, delete that. A CI job that installs the newest asbuilt fails with 2
until the commit is in: if the project can't move yet, have the job install `asbuilt==0.5.1`.

**Branches from before the move** bring the old records back when they are merged. That is caught too: `verify` ends with 2, and if
the merge stopped for a conflict, its commit is blocked. git usually reports `.livedocs/stamps.jsonl` as deleted on one side and
changed on the other. Leave the file where it is, because `git rm` would lose the branch's own records. Settle the conflicts in
your code and notes, and run `asbuilt ack`: it settles `drift.lock`, and then stops at the old stamps. Go on from step 2, without
committing in between.

**What stays as it is, for good:** `livedocs: snapshot` in a note's frontmatter still marks a dated record, and what is in a
`.livedocs/` folder never counts as a note.

**What changes for your notes:**

- **From 0.2:** a path to a JSON or TOML file no longer asks about every change to it. Write the key (`package.json#version`),
  or `package.json#*` for the whole file. A name that several files define binds none of them until the note says which.
  `rebind` can also list notes that 0.2 had stopped checking without saying so, mostly after merges: settle them as in step 3.
- **From 0.1:** notes about TypeScript were bound to whole files, and hashes of Python code depended on the Python version.
  `rebind` moves them to the current ones.

### Working on asbuilt itself

`uv tool install --editable <checkout>` makes every repository's gate run whatever that checkout holds, half-finished branches
included. Develop in a separate worktree, or keep the editable install off your everyday `PATH`.

## What it can and can't tell you

- **A committed note was checked by somebody** against the code it names, when that code last changed. `changed` means the
  code has moved since. It is never a verdict that the note is wrong. Nor does a stamp say that all of the note is right:
  [audit](#auditing-a-note) the ones that matter.
- **It doesn't read prose.** *Tokens rotate every 15 minutes* binds nothing. `asbuilt coverage` shows how much of each note
  is checked.
- **It doesn't follow calls.** What a note says a function *does* can change when something that function calls changes.
- **TypeScript paths** come from `tsconfig.json` or `jsconfig.json`, not from bundler settings such as Vite's
  `resolve.alias`. An Astro template is compared as text, without comments and whitespace.
- **Files over 1 MB** can't be bound: drift doesn't read them.
- **Other repositories,** data files that git ignores, and results are out of reach.

### Measured

All of this comes from one person's projects, graded by agents. The full accounts are in the repo's own vault, under
[`Results/`](https://github.com/GusEllerm/asbuilt/tree/main/live-docs-vault/Results) and
[`Research/`](https://github.com/GusEllerm/asbuilt/tree/main/live-docs-vault/Research).

- **Does it catch what matters?** Over 141 commits of a Python project, before the first release, it flagged 26 of the 32
  changes that made a note wrong about code it names (81%). Flagging any change to the class or function around a named
  member caught 22 of 23 in the run before, at 830 flags instead of 509. A further 11 changes made prose wrong that names no
  code.
- **How often does it ask for nothing?** 26 of those 509 flags (5%) marked a note that the change had made wrong. That is why
  it asks whoever made the change, and gives no verdict.
- **Do agents answer well?** Six agents making real changes answered 30 times: 8 edits and 22 acks, all correct, and none tried
  to get around the gate. Each answer was about one change, so it doesn't mean that an acked note is right. Audits of 36 notes in
  three gated projects, all up to date with the code they name, found about five real faults in each: [Auditing a
  note](#auditing-a-note).
- **Does an edit make a note right?** Often not. In three gated projects, the edits in 28 commits wrote at least 93 wrong statements
  into the notes, and left 38 old ones that were wrong by then, 32 of them in paragraphs that the edit didn't touch. Claude Opus
  then got the same commits to bring through, at the end of a long session. Of the 27 new errors that were known, it corrected 48%
  without a rule, 83% with a rule in `AGENTS.md` to check the new text and the lines left, and 80% with [the rule for the new
  text](#check-what-you-wrote) and [a stop for the lines left](#check-what-you-left). Of the 14 old statements in untouched paragraphs
  that name changed code, it corrected none, 46% and 75%. The full account is
  [Commit Checks 2026-12](https://github.com/GusEllerm/asbuilt/blob/main/live-docs-vault/Results/Commit%20Checks%202026-12.md).
- **What does it cost?** Nine projects had answered 1,704 times by hand with "still right" by December 2026, and edited
  a note 3,674 times. Going back over those, the rules that came with 0.4 (keys, ambiguous names) remove 12% of the
  first and 3% of the second.
- **Does the brief help?** One run on each of two projects: 129,000 tokens down to 76,000, and 126,000 down to 90,000, before
  the agent had its bearings. One run was faster (84 to 58 seconds) and one slower (114 to 155).
