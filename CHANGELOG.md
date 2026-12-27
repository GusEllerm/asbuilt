# Changelog

What changed for people who use asbuilt. How to upgrade is in
[the guide](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#upgrading).

## 0.8.0

**What an edit wrote, and what it left**

- **Check what you wrote.** The section that `init` writes to `AGENTS.md` now asks agents to read the staged diff of the notes before a commit
  that changes code and notes, and to check each new statement against the code. An existing project gets it when you run `asbuilt init`
  there after the upgrade. If somebody has edited that section and it hasn't got `init`'s two lines around it, `init`
  leaves it: copy the rule from [the guide](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#check-what-you-wrote).
- **Check what you left,** if you want it. An edit vouches for the whole note, and whoever made it may not have read the rest. With
  `"untouched": "ask"` in `.asbuilt/config.json`, a commit that edits a note and changes code stops once and gives the lines that name that code
  and that the edit left as they were. Committing again is the answer, also if nothing was wrong. It stops again only if there is more to look
  at, or if another commit came in between. New notes, dated records and changes that can't matter aren't asked about, and on a branch with
  `"gate": "branch"` the lines are listed without a stop. The default is `"pass"`: such a commit goes through as before.
- When you edit a note that still waited because of earlier commits, the commit names the changes that your edit now answers for. If that check
  can't run, the commit is blocked, as with every other check that can't run. It used to go through without naming them.

## 0.7.0

**`brief <words or paths>` looks in all of a note, and says which section to read**

- It ranked notes by their titles, summaries and headings. Now it reads all of their text, by section, and a word that few sections have
  counts for more (BM25). On 342 tasks from the history of one project, a right note was among the first three for
  88%, up from 54%. On 186 later ones that weren't used while building it, for 85%, up from 49%.
- Beside each note is the section that says most about the task: `Relay.md (§ When it stops)`.
- A function or class counts for more the fewer notes are bound to it. It counted the same if thirty notes were. A file or folder that the
  task names counts for more than any words and functions, also in the middle of a sentence, in quotes or in brackets.
- A word in small letters is taken for a function only if it is written as one, `add()`, or if the task is nothing but such names.
  `src/shop.py#add` for a function that has moved finds it too.

**A brief at the start of every Claude Code session, if you want it**

- `asbuilt init --brief-hook` adds the hook, later runs of `init` keep it, and `--no-brief-hook` takes it out. It runs for new sessions and after
  `/clear`, not for those that are resumed, forked or compacted.
- What it gives has at most 9,500 characters, because Claude Code cuts what is over 10,000 down to its first 2,000. It says so if it had to trim.
- If the check of the notes takes longer than 11 seconds, the brief comes without it.
- The section that `init` writes to `AGENTS.md` asks for `asbuilt brief` only where a hook hasn't given it already.

**`init`**

- If a hook of your project's own in `settings.json` runs asbuilt, `init` no longer adds a second one to `settings.local.json`. It looked only in
  the file that it was about to write. The other way round it says that both run on your machine, because the others need the one in
  `settings.json`.

**`verify` names merged pull requests that a note still calls open**

- For a note that says `PR #51 (open)`, `waiting for PR #51` or `- [ ] merge PR #51`, it gives the line and the commit that merged it. Notes without
  a stamp count too, dated records don't. This never fails the check, and `--json` is as it was. Only the commits that the
  checkout has are read, so a merge that you haven't pulled, or one whose commit doesn't have the number as GitHub writes it, isn't found.
- A number is taken for a pull request of this repository, unless the note says whose it is: `PR owner/repo#51` or the address.

**A syntax error no longer costs a note what it was bound to**

- While a file doesn't parse, what a note names in it stays bound as it was last checked. An `ack` with a reason, an edit of the note or
  `asbuilt stamp` could drop it (`walk()` in `walk.py`), bind the name to another file that has one, or record the broken file as checked.
  A change to that code could then pass. `ack` now says that it doesn't cover such a file, and once the file parses again the gate and
  `verify` ask if the code changed. If the code can't be found in a broken Python file at all, the gate stops the commit, as before. An
  `ack` settles that only if the name is gone from the file and one other file has the same code.

**A note that passes the gate can still be wrong**

- The guide has [instructions for auditing a note](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#auditing-a-note), which an agent
  can follow. In three projects with the gate, two audits per note found about five real faults in each.
- `brief` names the notes that were acked five times or more since anyone edited them, and how often. It no longer says to read their
  general claims with care: the same audits found no clear sign that such notes have more faults.

## 0.6.1

**`signatures`: what an exported namespace exports is listed by itself**

- A function in `export namespace Geo` is `Geo.area`, with the signature that it would have outside, and so are classes, types, constants
  and namespaces in it. The namespace was one signature with everything that is in it, so a change in the body of a function, or to a
  name that isn't exported, was listed as a change of `Geo`. **If you have a rule for `Geo`, look for `Geo.` as well.**
- `export namespace A.B` and `export declare namespace` are listed. They were left out.
- Names that a namespace exports without declaring them are listed too: `export { x }` with an `x` from outside, `export import S = O.S`,
  and `export const { a, b } = c`.

**`signatures`: exports that it missed, in modules too**

- A type and a value can have one name (`export const Info = …; export type Info = …`). Only the first of the two counted: a change of the
  other wasn't listed, or only as `Info.id` if it was to one member, and a type that isn't exported could hide a function that is. Now
  each counts by itself, and both are `Info`.
- In a `.d.ts` file, or in a `declare namespace`, everything is exported without the word, unless an `export { … }` says what is.
- `export { f, f as g }` lists both. Only `g` was listed. So does `export default f` beside an `export { f as g }`.
- `export default function V` exports only the function. A type or a namespace of that name was listed with it. `export default V` means all
  that is `V`.
- `export type { V }` lists the type `V`, and not a constant or function of that name.
- A default export can be written in two ways, `export default function f` or `export default f`, and to go from one to the other is no change.
  A named export that becomes the default one is, because `import { f }` no longer finds it. The text says which it is: `default function f()`.
- Names with letters like `ö` are listed.
- `export function f` that becomes `function f` with an `export { f }` is no change.

**`brief`**

- In a sparse checkout that leaves out `drift.lock`, it finds the notes for what was worked on lately, and those about a file. It reads
  that file once now.
- It says so if a pattern in `snapshot_globs` makes the home note a dated record, or the decision log that `memory` names. Nothing checks
  them then. `new-vault` refuses such places, but `config.json` can be edited later.

**Names with accents on a Mac**

- macOS can keep `é` as two characters, where git has one. `brief` and `coverage` took a note with such a name for one that nothing checks.
- `ack`, `check` and `stamp` take the name of such a note as the shell completes it. `ack` said "acked and staged", made records under a
  second name, and the commit was still blocked. The next `ack`, `compact`, `rebind` or commit that has to do with the notes joins the
  records of the two names, as after a merge of two branches: the newer answer counts, and nothing that somebody recorded is dropped.
- The folder of the vault can have an accent too. Typed from the root of the repository, no note in it was found, and the hook for notes that
  are read said nothing about any of them.
- `asbuilt brief <code file>` and `snapshot_globs` find a name in either form.

**`ack`**

- If it fails halfway, nothing of it is recorded. What it had written by then stayed in the records without a word, and the next commit was
  blocked because that wasn't staged.

## 0.6.0

**A project from before 0.5 goes through 0.5.1 first**

This version reads what 0.5 writes, and nothing older. If livedocs set a project up, or if notes in it were last stamped before 0.5, bring
it up to date once, with nothing uncommitted, and commit what changes:

```bash
uvx 'asbuilt==0.5.1' init && uvx 'asbuilt==0.5.1' compact && uvx 'asbuilt==0.5.1' rebind
```

`rebind` names the notes that it leaves as they are, because their code changed or they were edited past the gate. Correct those that are
wrong, `git add` them, and run `uvx 'asbuilt==0.5.1' ack <note> -m "<why>"` for each, also for one that you corrected: an edit alone doesn't
replace its old hashes. Put a code file that can't be parsed right first: 0.5.1 can't bring the notes that name it up to date. In a sparse
checkout, run `git sparse-checkout disable` before.

At the end, run `asbuilt init` with this version installed. It also records where it is, in place of the copy of 0.5.1 that `uvx` made.
[The guide](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#from-before-05-or-from-livedocs) goes through it step by step.

Where this version finds something older, `verify`, the gate, `init` and every other command that reads the records stop, name it, and say
which command helps. For old stamps, `brief` says so and prints the rest. A git hook that livedocs wrote never gets that far: it says
`livedocs: not found`, or goes on with an old copy that it still finds. What this version refuses:

- `.livedocs/config.json`, and stamps in the vault's `.livedocs/`, also when a branch from before the move brings them back in a merge. An
  old folder with only a cache in it is no reason to stop.
- Stamps in a format, or with hashes, from before 0.5, whichever note they are about.
- `"file_anchors"` in `config.json`. Write `"path_anchors": "file"` in its place, or delete it if it is `false`.
- `LIVEDOCS_VAULT` in the environment, if it names another vault than the settings do. That stops the gate and the hooks for Claude Code,
  and nothing else: no other command ever read it.

Gone without such a word: the command `livedocs`, the hook `livedocs-gate` for the pre-commit framework (it is `asbuilt-gate`),
`LIVEDOCS_DRIFT` and `git config livedocs.drift`. A git hook of your own that still runs `livedocs` doesn't count as the gate any more,
and `init` says so. What stays for good: `livedocs: snapshot` in a note, and `.livedocs/` as a folder that holds no notes.

**The section in `AGENTS.md`**

- What `init` writes there now stands between `<!-- >>> asbuilt >>> -->` and `<!-- <<< asbuilt <<< -->`. A later `init` replaces what is
  between the two lines, and nothing else. **Write your own rules above or below them.**
- A section from 0.5 that nobody changed gets the lines from `init`, and what follows it stays as it is. One that was edited, or is older,
  is left alone, and `init` says so if something important is missing from it.
- What `new-vault` says about the layout of a vault stands below the lines, so that `init` doesn't take it away.

**Damaged records**

- A stamp that was cut off or damaged, and a note that isn't UTF-8, are named, with what to do. `verify` ends with 2, a commit is
  blocked, and `brief` says that nothing was checked, prints the rest and ends with 0. `verify` and `brief` ended in a traceback, and
  `verify` with 1, which says that a note needs somebody.
- A damaged stamp stops the commands that read the stamps whichever note it is about. `check` of another note went on without a word.
- The same goes for a `drift.lock` that has a number, say, where a path belongs. `ack` ended in a traceback if either file had a byte in it
  that isn't UTF-8. It names the damage now, and still settles a merge conflict in that file.

**Settings and files**

- A `tsconfig.json` that holds a list, or that is nested too deeply to read, no longer blocks every commit, or ends `ack`, `stamp`,
  `coverage` and `rebind` in a traceback.
- A setting in `.asbuilt/config.json` with a value it can't have stops every command, and the message names it. Until now some
  were misread: `"ignore_paths": "*.md"`, a string where a list belongs, was read letter by letter, and its
  `*` left out every file, so nothing was checked. An empty name, `"vault": ""`, was taken for no vault at all, and commits passed
  unchecked. If the message comes up after the upgrade, check what the setting was meant to do: it may have done something else.
  A key that is `null` counts as left out. `init` puts a wrong `vault` or `gate` right if you give it `--vault` or `--gate`, and
  refuses to run while another setting is wrong.
- A `config.json` that isn't UTF-8, is nested too deeply, or holds a number of thousands of digits stops every command with a
  message. `verify` ended in a traceback, and with 1, which says that a note needs somebody.
- A config file with a line of many thousand opening brackets is read at once. It took seconds.
- `signatures` reads Python files that begin with a byte-order mark. It saw no names in them, so their changes were not listed.
- In a sparse checkout that leaves out `.asbuilt/`, the hooks for Claude Code and the commands go by the settings that git has. The hooks
  took it for a project without a vault, and said nothing about any note. The commands asked which folder holds the notes.
- Without any settings, `verify` and the other commands end with 2, for "could not check". They ended with 1, which says that a note needs
  somebody.
- `init` and `new-vault` don't write new settings where `config.json` is only missing from the checkout and git still has it. They say how to
  bring it back, and so do the other commands if it was deleted.
- `init` replaces a recorded `asbuilt.launcher` that is a copy made by `uvx`. It kept it for as long as uv did, so Obsidian's commits went on
  with that version whatever was installed later.
- `coverage` also says of a mention that it waits for a `.toml` file which isn't `git add`ed yet, as it did for `.json` and code.
- Names in a file with a line break in its path are found.

**A vault with names of its own**

`brief` finds the home note, the decision log and the session logs by the names that vaults have, and still needs no setting. A vault that
uses others can say so in `.asbuilt/config.json`, with paths in the vault. Each of these can be left out:

```json
"memory": {
  "home": "guide/Front page.md",
  "decision_log": "adr/Log.md",
  "sessions_dir": "journal",
  "templates_dir": "forms",
  "home_max_words": 3000
}
```

- `brief` reads those, and the gate goes by them when it says that a home note has grown too long to read first. That is at 2,000 words
  without the setting, and never with `0`.
- What a setting names is all that counts. If there is no note there, `brief` says so, and doesn't take another one for it.
- `new-vault` makes the notes and folders in those places if the settings are there before it runs, and leaves the logs and templates
  there unchecked. Obsidian's templates point to the same folder.
- `new-vault` refuses places that can't work, and then writes nothing: a home note or a decision log whose name doesn't end in `.md`, that
  is in `.trash/`, or that would be among the session logs or the templates, where nothing checks it; two things in one place; and names
  that differ only in upper and lower case (`docs/` and `Docs/`, or `sessions` where the vault has `Sessions`), because a Mac takes them
  for the same.

**`brief`**

- It names notes that it passed over without a word: those that were stamped as a dated record and no longer are one, so that nothing
  checks them until `asbuilt ack` does, and those that the check can't say anything about.
- A note that was bound as found, and that nobody ever read against its code, isn't listed as checked because a comment in that code
  has changed.
- A decision log or a template in a folder of session logs, and what is in `.trash/`, isn't shown as a session log. The decision log
  could be, and with another branch the other two as well.
- With a merge conflict in the stamps it says that nothing was checked, and prints everything else, as with one in `drift.lock`. It
  printed only the error.
- When something goes wrong in it, it ends at once. It could wait three minutes for drift first.

**Commands that run at the same time**

- One lock for the whole checkout. The old one was the vault's, though `drift.lock` belongs to all of them, and `ack`, `compact`,
  `rebind` and the gate read the records, or staged them, outside it: what another command wrote in between could be lost. Now each
  holds the lock from its first look to its last write. An `ack` made while a commit is being checked waits, where the commit could undo it.
- A commit that has nothing to do with the notes, their records or code they mention waits for nobody.
- The lock doesn't depend on how the folder is written. Reached through a link (`/var/…` and `/private/var/…` on a Mac), a process
  waited a minute for itself and gave up. Threads of one process wait for each other too.
- It is `asbuilt-write.lock` in git's own folder. Each worktree has its own. **0.5 and 0.6 don't wait for each other,** so
  upgrade everything that works in a checkout together.
- A command that finds the records busy for a minute says so and ends with 2. `compact` ended in a traceback.
- `drift.lock` and the stamps are replaced whole. The gate and `ack` wrote over them, so an interruption could leave half a file.
  And where drift itself fails or is killed halfway, `drift.lock` is put back as it was.
- If git can't stage the records, `ack` and `stamp --all` say so and what to do, and `ack` no longer says "acked and staged" first. If the
  records came from a copy of what is staged, the ones that were there stay, on disk and in git's index: with `*.lock` in `.gitignore`, a
  commit that was blocked could still drop bindings from `drift.lock`, and with `*.jsonl` in it `drift.lock` was staged without the stamps.
- A rename that can't be written to the stamps isn't written to `drift.lock` either.
- Commands that write the records need to write in git's own folder now, also `stamp`, `compact` and `rebind`. Where a sandbox doesn't
  allow that, they say that the records can't be locked.

**The gate goes by what is in the commit**

- That holds for the settings too now: a change to `.asbuilt/config.json` that isn't staged no longer decides what a commit is asked
  about. With `ignore_paths` widened, or another `vault`, or the file deleted, and none of it staged, commits passed that should have asked.
- The gate also asked what an edited note binds by the settings of the checkout, where the stamp then went by the staged ones.

**Records**

- Notes and files with `"` or `\` in their name keep their records when a note is renamed or a merge conflict is settled, and
  `check` finds their history. A note with a control character in its name can't be bound to anything, because drift can't write the
  name. Trying it emptied `drift.lock`.
- When `ack` settles a conflict in `drift.lock`, each binding stays with its note. Where two branches bound two notes to the same code, or
  one branch went on to another note, a binding could be lost or go to the wrong note.
- When drift takes too long or is killed while a note is stamped, the command stops, and the note keeps the records it had. It was
  stamped without that binding, and a change to that code passed from then on. The same goes for a binding that is to be dropped. A
  fingerprint that timed out once is asked for again, too.
- `git config asbuilt.drift` counts for its own repository only, also when one process works in several.
- `ack` without a `drift.lock` says to restore it, as the gate does. It made a new one with only its own bindings.
- A stamp whose note is gone no longer makes a command read the whole vault again each time it looks at the stamps.

**What counts as checked**

- `verify` prints nothing but the error when drift is missing or fails, also with `--json`. It printed a summary of notes that were all
  `unknown` first. It still ends with 2.
- `ack` without a note names the files that it can't parse, with their notes, as `verify` does. It said that every note was reconciled
  with the code. Both name all such files; they named one for each note.
- A deleted file that a note is about as a whole doesn't count as moved because one constant that the note names is in another file now.
  The gate acked that by itself.
  A file that is all there under another name still counts as moved, also with other comments.
- A note that was edited past the gate, and whose code has changed as well, is asked about by the commit that changes it, also if that
  commit brings something else that the note was waiting for. The gate acked the note then, "because the code it names arrived".
- Code that is gone from its file, and that another file had at the last commit already, counts as moved only if git's history says that
  the other file didn't have it when the note was last stamped. Otherwise one of two copies may have been removed. `verify` went by when
  the note was first bound to the code, or by when another note was, and passed if the copy had been made after that and the note was
  then edited or acked. And it passed where the history doesn't say, as in a shallow clone. It asks now, so give the CI job
  `fetch-depth: 0`, as in the guide. It also asks about code that moved past the gate after an ack that was only about its decorator.
- The same rule holds in a merge that waits to be committed, for what the other branch did. A note that was broken there was acked by
  the gate when the merge had stopped for a conflict. And a version of a file that can't be parsed counts as one that may have had the
  code.
- A note that was edited past the gate, or that a merge put together, is still compared with code whose name it now writes in another
  way: `load(path)` for `load()`, or `src/store.py#Store.load` for `Store.load`. It counted as no longer named, so its code could change,
  and `ack` stamped the note.
- Code that is gone from a file that can't be parsed doesn't count as moved. drift may only not find it there. The gate asks, and an
  `ack` with a reason settles it.
- A file that can't be parsed is not vouched for along with something else. `ack` without a note, and the gate, acked a comment that
  changed beside it, a note that was edited past the gate, or a name that had arrived, and that covered the file as it was then. If the
  file could be parsed again, after an upgrade of Python for example, nothing asked about it. Now it stays bound as it was when somebody
  last read the note, and `verify` names it. That holds as well if another file has something of the same name. The same goes for code
  that drift says nothing about, also in `rebind`.
- `check` shows the code that was stamped, or none. After an ack of a new decorator it could show the code from before that ack as what
  the note was checked against.
- `"code_roots": [""]` stops every command with a message, and so do `"/"`, `"."` and paths that lead out of the repository. No file is
  in such a folder, so every code file was left out, without a word. `"./src"` works like `"src"`.
- `verify` searches git's history once for code that several notes are about. It did so for each of them.
  In `--json`, `base_commit` can therefore be another commit than before with the same code in it.

**Gone**

What was only there for the experiments behind the design:

- `asbuilt survey`, `asbuilt replay` and `asbuilt grade`. The last two are in the repository as `eval/replay.py` and `eval/grade.py`.
- `init --bypass-log` and its hook. After the upgrade, `asbuilt init` takes the hook out of `.claude/settings*.json`; until then
  it logs nothing, and prints a usage error.
- The log that the gate kept in `<vault>/.asbuilt/cache/precommit.jsonl`. You can delete that file, and `bypass.jsonl`
  and `write.lock` beside it.
- The gate took staged files of `.asbuilt/cache/` out of a commit. The `.gitignore` that `init` writes keeps them out, unless somebody adds
  them with `git add -f`.
- `asbuilt install-hooks`, an old name for `asbuilt init`.

And everything that read what livedocs wrote: see the beginning.

For scripts that read `check`, `affected` or `verify` with `--json`: the key `refined` is gone. It listed what had changed around the names
in a note without changing any of them, such as another method of a class.

## 0.5.1

Fixes from moving eleven projects off livedocs.

**Fewer needless questions**

- A new setting for repositories where a bot updates actions. With `"action_versions": "pass"`, a workflow that only uses other
  versions of the same actions doesn't ask about the notes that name it, unless a note writes one of those versions out
  (`v5`) or names the whole file as `ci.yml#*`. `verify` says what it let through. The job needs `fetch-depth: 0`, as in the
  guide. Without the setting it asks, as before, and `asbuilt check` says that only the versions changed.
- `rebind` leaves a name that is bound to one file where it is, as long as that code is there, as a commit does. And it binds
  no unbound plain word (`kind`, `flush`) to code that was written after the note. 0.5.0 bound such words to unrelated code,
  and moved some names away from the code they were about. **What 0.5.0's `rebind` got wrong stays as it is.** Where a note is
  asked about code it doesn't mean, write the name in full, as `Store.flush`. `asbuilt coverage` lists the words that only
  newer code has, with what to write if the note means that code. Editing the note binds them, as before. (Where something of
  that name has gone since, or in a shallow clone, nothing says which code is newer, and the word is bound as before.)

**Reasons that are right**

- A path that stops being checked because its file grew past 600 lines, because the settings leave it out, or because its
  `tsconfig` alias was renamed, is no longer called "gone".
- A name that meant a file's default export (`Header`, for `Header.tsx`) goes to the function that has the name now, when the
  export is renamed or another takes over its name. Until now `ack` and `rebind` dropped it as "gone". A short field name
  (`kind`) stays bound when its file, or the note about it, is renamed. (A note that is renamed and edited in one commit is
  bound anew.)
- When a name comes to mean other code in the same file, the commit, `ack` and `rebind` say so, as they do for another file.
- `coverage` no longer lists a name as dangling that is bound.
- `rebind` says what nothing checks any more, and why. Until now it dropped those without a word. `check` no longer says of a
  file that is there that it doesn't exist.
- `ack` without a note no longer says that every note is reconciled when some were never stamped, or have a merge conflict that
  isn't settled.
- `check` names what changed also for a note whose last edit was committed past the gate, as `verify` does.
- `verify` says why each note is `unknown`, and names the changed notes that nobody has to look at.
- `compact` names the notes that are gone and whose stamps it drops, and refuses a sparse checkout, where notes that are only
  left out looked gone.
- The instructions `init` writes to `AGENTS.md` said that a path to any module binds the whole file. A path to a Python file
  binds nothing by itself. Run `asbuilt init` once to correct them; it works on files with Windows line endings too.
- `rebind --by` is recorded, and `rebind` keeps the reason of an ack that isn't committed yet. Both were lost.

**Moving from livedocs**

- `init` leaves the next tool's section in `AGENTS.md` as it is. 0.5.0 put a blank line at the top of a block that begins
  with a marker, such as Baesian's.
- `init` also names files that build the old path in parts (`ROOT / ".livedocs"`) and Python files that import `livedocs`.
- `init` no longer calls the gate inactive when a clone's own hook hands over to the one in `.githooks/`, as Baesian's does.
- The guide says how to merge a move into a branch from before it.
- After a pull or a merge that brings the move, the cache in the old folder follows by itself. The cache is never committed,
  also not on a branch from before the move.

For scripts that read `--json`: with that setting, findings can have a new kind, `action-versions`, and `coverage` has a new
key, `later`.

## 0.5.0

The first release as asbuilt; until then the tool was called livedocs. 0.3 and 0.4 were not released on their own.

- `asbuilt brief`: where a project stands, what changed since, and which notes to trust, for whoever starts work on it.
- `asbuilt ack`: say that several notes are still right, with one reason, and stage the records.
- Config files are bound by key, a name that several files define binds none of them until the note says which, and code that
  arrives later is bound to the notes that already name it.
- Settings can ask once per branch instead of at every commit.
- `init` moves a livedocs project.
- **Notes that 0.2.2 passed can now fail.** 0.2.2 called some notes `unknown`, and passed, although their code had changed,
  mostly after merges. `verify` reports them as changed. Read each against its code, then edit or ack it.
- **Don't use livedocs 0.2.2 beside it.** 0.2.2 crashes on records that asbuilt has written, and in a project that has moved
  its hook lets every commit through without checking anything or saying so. Update every machine, CI job and virtual
  environment that still has it.

## livedocs 0.2.3

The last version under the old name.

- The stamps file keeps one line per note instead of every line ever written. `compact` shrinks an existing file.
- Notes that had stopped being checked without a word, mostly after merges, are named again.
- Hashes made on Python 3.12 to 3.15 agree.
- It reads records that asbuilt has written.
