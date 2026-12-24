# asbuilt: the guide

The [README](https://github.com/GusEllerm/asbuilt#readme) says what asbuilt is for and gets you started. This is the rest,
in the order you are likely to need it.

- [Setting up](#setting-up)
- [Writing notes](#writing-notes)
- [At the commit](#at-the-commit)
- [Briefing an agent](#briefing-an-agent)
- [CI](#ci)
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

### Obsidian and other apps that commit

Apps run hooks with a minimal `PATH`. `init` records where `asbuilt` and `drift` are in the clone's own git config
(`asbuilt.launcher` and `asbuilt.drift`, never committed), and the hook also looks in `~/.local/bin`, `/opt/homebrew/bin` and
`/usr/local/bin`.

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

A path to a Python file binds nothing by itself. A path never binds another note, an image or other media, a font, an
archive or a lockfile.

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
order.

It needs no setup, and leaves out what it can't find. It looks for a `Home.md` (or `Start Here.md`) with a status and a
reading order, a decision log, and a folder of session logs, which is what `new-vault` makes. Dates come from the
decisions themselves or from `git blame`, so a status nobody has touched for a month says so. A shallow clone hasn't the
history for that, and `brief` says so too.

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
        with: { fetch-depth: 0 }                # to show what the code was when a note was last checked
      - run: curl -fsSL https://drift.fp.dev/install.sh | sh && echo "$HOME/.local/bin" >> "$GITHUB_PATH"
      - uses: astral-sh/setup-uv@v5
      - run: uv tool install asbuilt
      - run: asbuilt verify
```

`verify` exits with 1 if a note needs somebody, and 2 if it could not check, for instance because drift is missing. It also
names, without failing, notes that were committed without the gate, that a merge put together, or whose code arrived in a
merge, and says why a note is `unknown`.

With the [pre-commit](https://pre-commit.com) framework, the gate is:

```yaml
- repo: https://github.com/GusEllerm/asbuilt
  rev: v0.5.1
  hooks: [{ id: asbuilt-gate }]
```

### When a bot updates actions

A path to a workflow binds the whole file, so a Dependabot pull request that only updates actions asks about each note that
names one, and `verify` fails until somebody has looked. To let those through, set `"action_versions": "pass"` in
`.asbuilt/config.json`. It covers a version for a version, and a commit for a commit, on the `uses:` lines of steps, when
nothing else in the file changed, also in an `action.yml`. Still asked about is a note that names the file as
`` `ci.yml#*` ``, or that writes out a version or a commit that changed: with its `v` (`v5`, `v5.1`), or the exact number
(`5.1.0`). A note that says it in other words ("one major behind", "checkout 5") is not, so write `v5` where it matters.

## Settings

`.asbuilt/config.json`, at the root of the repo:

| Key | Default | |
|---|---|---|
| `vault` | | the folder of notes |
| `snapshot_globs` | `[]` | notes that are [dated records](#dated-records), as patterns from the vault |
| `gate` | `"commit"` | `"branch"`: [ask once per branch](#asking-once-per-branch) |
| `code_roots` | found | where the code is: `["lib", "services/api"]` |
| `action_versions` | `"ask"` | `"pass"`: [other versions of the same actions](#when-a-bot-updates-actions) in a GitHub workflow don't ask |
| `ignore_paths` | `[]` | paths that never bind, and whose commits pass untouched: `["content/**"]` for a site edited from Obsidian |
| `path_anchors` | `600` | the line limit for [paths to code](#paths-to-code); `"file"`: always the whole file; `"default-export"`: never |
| `file_anchors` | `false` | `true`: a bare module name (`` `server` ``) binds its whole file too |

A changed setting applies to a note when it is next edited, or to all of them with `asbuilt rebind`.

## Commands

Inside the repo none of them needs `--repo` or `--vault`.

| Command | Does |
|---|---|
| `asbuilt new-vault <path>` | [makes a vault](#a-new-vault) and sets everything up |
| `asbuilt init [--vault <path>]` | sets up the gate for [notes you have](#notes-you-already-have); again in a new clone or after an upgrade. `--shared` puts the Claude Code hook in the project's settings, `--read-gate` also reports on each note an agent reads |
| `asbuilt brief [<words or paths>]` | [briefs an agent](#briefing-an-agent) |
| `asbuilt affected` | the notes your uncommitted changes touch; `--cached` for the staged ones |
| `asbuilt check <note>` | one note: `fresh`, `changed`, `broken` (what it names is gone), `unknown` (nothing to compare) or `snapshot` |
| `asbuilt ack [<note> … -m "<why>"] …` | says that notes are [still right](#at-the-commit) |
| `asbuilt stamp <note>`, `asbuilt stamp --all` | binds one note now, or every note that never was. Commits do this for you |
| `asbuilt coverage` | what in each note is checked, which names no longer exist, and which are ambiguous |
| `asbuilt verify` | checks every note, for [CI](#ci) |
| `asbuilt rebind` | binds unedited notes by the current rules, after an [upgrade](#upgrading) or a changed setting |
| `asbuilt compact` | drops superseded records written before 0.2.3 |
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
`export { … }` clauses under their public names, the default export, non-private members of exported classes), and listed in
`__all__`, or public by name, in Python. A signature is the name, parameters with their defaults, return and type parameters,
async or generator, and class heritage; field types; all of an interface, type alias or enum; a constant's declared type.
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

`rebind` leaves alone a note whose code changed since somebody last checked it, and lists it. A name that is bound to one file
stays there as long as that code is there. A plain word, such as `status`, that is bound to nothing stays so if only code
written after the note has that name: `asbuilt coverage` lists those, with what to write if the note does mean that code. What
each version changed is in the [changelog](https://github.com/GusEllerm/asbuilt/blob/main/CHANGELOG.md).

### Coming from livedocs

`asbuilt` is `livedocs` under a new name. Swap the tool, then move each project when it suits you.

**First update whatever still runs livedocs 0.2.2 or older** on the same projects: a CI job that pins it, a project's own
virtual environment, another machine. Those versions crash on records that asbuilt has written, from the first commit after
the swap. livedocs 0.2.3 reads them, so `livedocs==0.2.3` is enough until the project moves. In a project that has moved,
their hook lets every commit through without checking anything and doesn't say so.

```sh
uv tool uninstall livedocs && uv tool install asbuilt
cd your-repo
asbuilt init --dry-run      # what it would do
asbuilt init
asbuilt rebind
asbuilt compact             # drops the superseded records that 0.2 kept; git has them
git add -A && git commit
```

Until you move it, a project works as it is: `.livedocs/` folders, `livedocs: snapshot` notes, hooks and scripts that call `livedocs`
(the command is still there) and the old git settings are all still read. `init` moves the two folders, updates the text it
wrote, and names any other file that points into `.livedocs/`, pins the old package or imports it. Move the project's CI in
the same commit, because `livedocs` 0.2 can't read a moved project.

**Branches from before the move:** merge the moved branch into them before their next commit. If git reports a conflict in
`.livedocs/stamps.jsonl`, deleted on one side and changed on the other, leave the file where it is and run `asbuilt init`: it
puts the records of both sides together, where `git rm` would lose the branch's own. Then run `asbuilt ack`, which lists the
notes that need a look, and commit.

What changes for your notes:

- **From 0.2:** a path to a JSON or TOML file no longer asks about every change to it. Write the key (`package.json#version`),
  or `package.json#*` for the whole file. A name that several files define binds none of them until the note says which. The
  first `verify` can also turn up notes that 0.2 had stopped checking without saying so, mostly after merges: read each
  against its code, then edit or ack it.
- **From 0.1:** notes about TypeScript were bound to whole files, and hashes of Python code depended on the Python version.
  `rebind` moves them to the current ones.

### Working on asbuilt itself

`uv tool install --editable <checkout>` makes every repository's gate run whatever that checkout holds, half-finished branches
included. Develop in a separate worktree, or keep the editable install off your everyday `PATH`.

## What it can and can't tell you

- **A committed note was checked by somebody** against the code it names, when that code last changed. `changed` means the
  code has moved since. It is never a verdict that the note is wrong.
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
  to get around the gate.
- **What does it cost?** Nine projects had answered 1,704 times by hand with "still right" by December 2026, and edited
  a note 3,674 times. Going back over those, the rules that came with 0.4 (keys, ambiguous names) remove 12% of the
  first and 3% of the second.
- **Does the brief help?** One run on each of two projects: 129,000 tokens down to 76,000, and 126,000 down to 90,000, before
  the agent had its bearings. One run was faster (84 to 58 seconds) and one slower (114 to 155).
