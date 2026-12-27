<p align="center">
  <img src="https://raw.githubusercontent.com/GusEllerm/asbuilt/main/docs/media/wordmark.png" alt="asbuilt" width="360">
</p>

<p align="center"><b>Notes about your code that stay true to it.</b><br>
Your coding agents keep what they learn in Markdown, in the repo. A commit that changes code a note describes
stops until the note is right again.</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#what-it-catches-and-what-it-cant">What it catches</a> ·
  <a href="https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md">Guide</a> ·
  <a href="https://pypi.org/project/asbuilt/">PyPI</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/GusEllerm/asbuilt/main/docs/media/demo.gif" width="100%" alt="A commit that changes how long a session lasts is blocked, because a note says 15 minutes; the note is corrected, and the same commit goes through">
</p>
<p align="center"><sub>A note says a customer stays signed in for 15 minutes. The code changes to an hour, and the commit stops,
showing what the code was, what it is now and which line of the note names it. With the note corrected, the same commit
goes through.</sub></p>

A coding agent starts each session knowing nothing about your project. asbuilt keeps what earlier sessions learned in an
[Obsidian](https://obsidian.md) vault, or any folder of Markdown, inside your repo: how each part works, what was decided
and why, where things stand. Then *read the vault and get up to speed* is all the first message has to say.

That only helps if the notes are right, and notes about code go out of date without anyone noticing. So asbuilt ties each
note to the functions, classes and config keys it names, and checks them when you commit. Git does the asking, so it works
the same for Claude Code, Codex, or you at a terminal. The name comes from as-built drawings: the ones that record what
was built, not what was planned.

## Quick start

You need git, on macOS or Linux. [drift](https://github.com/fiberplane/drift) takes the fingerprints:

```sh
brew install fiberplane/tap/drift     # or: curl -fsSL https://drift.fp.dev/install.sh | sh
uv tool install asbuilt               # or: pipx install asbuilt, with Python 3.12 or later
```

Then, in your repo, make a vault and commit it:

```sh
asbuilt new-vault docs/vault
git add -A && git commit -m "Add a vault"
```

That sets up the vault, the commit hook, and the instructions your agents read in `AGENTS.md`. Now ask an agent to write
a note about a part of your code, and commit it.

<details>
<summary><b>You already have notes</b></summary>

Point asbuilt at their folder, and bind the notes you have to the code they name:

```sh
asbuilt init --vault docs/notes
asbuilt stamp --all
git add -A && git commit -m "Bind the notes to the code"
```

`stamp --all` takes the notes as they stand, so it can't tell you which are already wrong. It does say how many names in
them no longer exist, and `asbuilt coverage` lists those: a good place to start reading.
</details>

## How it works

1. **A note names code in backticks:** `refresh_session()`, `<ProjectCard />`, `wrangler.jsonc#assets.directory`. There
   is nothing else to declare.
2. **The commit that adds or edits a note records** a hash of each thing the note names.
3. **A later commit that changes one of them stops,** and shows what it was, what it is now, and the lines of the note
   that name it. Changed comments, formatting, moved code and parts the note doesn't name go straight through.
4. **Whoever made the change answers.** They edit the note, or say why it is still right:
   `asbuilt ack Modules/Sessions.md -m "only the log text changed"`. Code and note go in together.

<p align="center"><img src="https://raw.githubusercontent.com/GusEllerm/asbuilt/main/docs/media/how-it-works.png" width="100%" alt="A note and the function it names are bound by a hash; a commit that changes the function stops, somebody edits the note or says why it is still right, and code and note go through in one commit"></p>

The agent that made the change is the one asked, while it still knows what it did. asbuilt never judges whether a note is
right: it says what changed, and no language model runs in the hook.

## Getting an agent up to speed

`asbuilt brief` prints what a fresh agent needs in about 2,000 tokens: the project's status and how old it is, what was
merged since, the latest decisions, which notes to trust, and what to read next. `asbuilt brief <words or paths>` finds
the notes about a task. `asbuilt init --brief-hook` gives the brief to every new Claude Code session by itself.

In one trial on each of two projects, an agent that began with the brief used 41% and 29% fewer tokens to get its bearings
than one told to read the vault, and described the project about as well.

## What it catches, and what it can't

Measured on 141 commits of a Python project with 70 notes, by replaying its history, with agents grading each change:

- **It flagged 26 of the 32 changes** that made a note wrong about code the note names. The others were mostly changes
  to something the note didn't name: another method of the class, or a function one call down.
- **Most flags end in "still right".** About 1 in 20 had made the note wrong. That is why asbuilt asks, rather
  than marking the note as stale. When agents were asked, in six trial changes, all 30 of their answers were correct.
- **A note that passes can still be wrong.** An answer is about one change, not about the whole note, and an edit can bring in
  errors of its own. In three projects with the gate, audits found about five faults per note. So `AGENTS.md` asks agents to
  [check what they wrote](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#check-what-you-wrote)
  before they commit, a setting makes the commit
  [stop once for the lines an edit left](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#check-what-you-left),
  and the guide has
  [instructions for an agent to audit a note](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#auditing-a-note).
- **Prose that names no code isn't checked.** Eleven more changes made such a sentence wrong. *Tokens rotate every 15
  minutes* has nothing to compare; `asbuilt coverage` shows how much of each note is checked.

It reads Python, TypeScript, JavaScript and Astro, and the keys of JSON and TOML files. Other text files are compared
whole.

## More in the guide

- [Writing notes that bind](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#writing-notes): what each language
  can name, big files, names defined twice, things that aren't built yet, dated records
- [At the commit](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#at-the-commit): what stops it, checking
  what an edit wrote and what it left, and asking once per branch instead
- [CI](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#ci), for commits that skip the hook, and for merged pull
  requests that a note still calls open
- [Secret scanners](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#secret-scanners), which can mistake a
  fingerprint for a token
- [Upgrading](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#upgrading), and moving a project from before 0.5,
  or from `livedocs`, as asbuilt was called until 0.3
- [Commands](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#commands) and
  [settings](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#settings)

The design, the decisions and every measurement are in this repo's own vault,
[`live-docs-vault/`](https://github.com/GusEllerm/asbuilt/blob/main/live-docs-vault/Start%20Here.md). asbuilt is a thin
layer over Fiberplane's drift, and is released under the
[MIT licence](https://github.com/GusEllerm/asbuilt/blob/main/LICENSE).
