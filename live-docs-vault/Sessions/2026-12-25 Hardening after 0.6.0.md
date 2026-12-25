---
type: session
status: active
authority: log
summary: "The first work after 0.6.0 (D49), on a branch of its own that is stacked on stage 8: brief reads drift.lock once and knows a note in either Unicode form, signatures lists what an exported namespace exports by itself, and CI also tests with the newest tree-sitter. Merged after two reviews by the architect (D51), after the tag v0.6.0, and prepared for release as 0.6.1 (D52)."
created: 2026-12-25
updated: 2026-12-25
reviewed: 2026-12-25
tags: [live-docs, session]
---

# 2026-12-25 Hardening after 0.6.0

Follows [[2026-12-24 Consolidation, Stage 8]].

## Goal

Three things that stages 3, 6 and 7 left open, by the architect's brief that the user passed on (D49). The branch is `post-0.6/hardening`, on top of `0386436`, the tip of stage 8. It is no part of 0.6.0.

**State at the end: on `main` (`a582ccc`), after the architect's first review (D50) and a second look that passed `d3f563f` (D51).** `v0.6.0` was tagged before that, so nothing of it is in 0.6.0. It goes out as 0.6.1 (D52).

## `brief`, and names with accents

- **`drift.lock` is read once.** `Brief.audit` hands over the bindings that the check has read. In a sparse checkout the check reads a complete copy, so "Read next" and `brief <path>` work there without a `drift.lock`. Before, they went by nothing.
- **A name in either Unicode form.** macOS can keep `é` as two characters where git has one. `brief` matches the two (`Brief.named`), and so do `snapshot_globs` (`config.dated_by`), links in a reading order, and the words of a task.
- **The same fault was worse in `ack`,** which the brief didn't mention. The shell completes a name with the two characters. `ack` then said "acked and staged", made records under a second name, and the commit was still blocked. `gitx.spelled` asks git how it writes the name, and only if there is a letter outside ASCII in it. `ack`, `check`, `stamp`, `coverage` and the hook for a note that is read use it.
- **Records under a second name are settled** (`RecordStore.one_name`) by `ack`, by the gate, by `compact`, and since the architect's review by `rebind` and `stamp --all`. At first they were dropped if git's name had records too. That was wrong: see below. The review found that this was needed. With `ack` going by git's name, no ack got to the second name any more, and the gate asked about it for good.
- **A pattern that leaves the home note unchecked is said,** or the decision log, if `memory` names it.

**The last is narrower than the brief asked for.** It said to warn whenever `is_snapshot` matches the home note or the decision log. Of eight vaults here, four have a decision log that is a dated record on purpose: three say so in the note, and one names it in `snapshot_globs`. They would have had the line in every session. So only patterns count, not what a note says of itself. A decision log counts only where `memory` names it, and a home note only if it is one by the settings or by its name.

## Namespaces in `signatures`

A namespace was one signature with all that is in it. Now it is only its name, and what it exports has signatures of its own: `Geo.area`, `Geo.Units.km`. That is how the members of a class are listed. A rule of an adopter for `Geo` has to look for `Geo.` too.

- The walk for `signatures` keeps each declaration by itself (`Module.parts`, `Module.spaces`). What notes bind is as before, and so are its hashes: the same on 4,897 real files.
- By TypeScript's rules: `namespace A.B`, `declare namespace`, several blocks of one namespace, a namespace beside a class, function, enum or interface, and exports that are no declaration there (`export { x }` from outside, `export import`, destructuring).

**Three things changed outside of namespaces too,** because one walk serves both, and each was wrong there as well:

- **A value and a type of one name** (`export const Info`, `export type Info`) count each by itself. The kind of the first was taken for both. Inside a namespace that would have been new: a change that was listed before, as one of the whole namespace, would have been gone.
- **In a `.d.ts` module all is exported without the word,** unless a list says what is.
- `export { f, f as g }` lists both, names with letters outside ASCII are listed, and where the word `export` is doesn't matter.

**Checked against TypeScript's own compiler:** 2,869 files with namespaces from the packages that are installed here, 58,128 exported names. They differ in 25 files, all with `export =`. And 2,835 declaration files taken at random: the names at the top differ in 39, again all with `export =`. Before, it was 119.

**Left as it was:** `export = X`, and `export const { GET, POST } = handler` at the top of a module.

## The architect's review (D50)

Five must-fixes and some small points. Each could be reproduced, and each has a test that fails on the code before it.

1. **Records under two names are joined, not dropped.** The second name's are often the newer ones, because `ack` made them. Dropped were a newer ack, a newer binding (and the gate let a change through), and the only stamp or binding where `drift.lock` had one name and `stamps.jsonl` the other. `RecordStore.rename` now treats the two like the branches of a merge: all stamps stay, and `stamps.vouched` says what they come to.
2. **A vault whose own folder has an accent.** `config.inside` asks which folder it is, and not how it is written. The review named `find_note`, and took the hook for a note that is read as the example to follow. That hook had the same fault, and said nothing about any note of such a vault.
3. **What waits for code** is looked up in the gate before the records have one name, so it moves along.
4. **Comments in `export import S = Other.S`** are no names.
5. **`export default function V`** exports only the function, not a type or a namespace called `V`.

The small ones: `export type { V }` takes no value along, `rebind` and `stamp --all` go by one name, `brief` reads a damaged `drift.lock` once and finds the notes about a code file with an accent, and an `ack` that fails halfway leaves the records as they were.

**Otherwise than the review says, or beyond it:**

- **`default` in a signature.** The review asks to take the word out, so that `export default function f` and `function f` with `export default f` are the same. They are. But without the word, `export function f` that becomes the default export is no change any more, and each `import { f }` breaks with it. So being the default export counts, however it is written, and the text says so.
- **A constant that `export type { V }` names, with no type `V` beside it,** is still listed: TypeScript exports it, for a `typeof V`.
- **A stamp that says "bound as it was found"** gives way to one that somebody made under the other name. It would have answered for a change that nobody has read about.
- `verify`, `brief` and `stamp --all` took a note with records only under the second name for one that was never stamped.
- `export default f` beside `export { f as g }` is listed under both names, as with `export default function f`.

## CI with the newest `tree-sitter`

The job installs from the lock, and then upgrades that one package in the environment. `uv sync --upgrade-package` would write `uv.lock`, and with `--frozen` it does nothing. The whole suite passes with 0.27.0.

## Verification

- 1369 tests pass, 1 is skipped. 551 of them are unit tests. ruff and mypy (`strict`) are clean.
- **The new tests on the code before the review's fixes:** 33 fail.
- **An independent review** of the first version, by an agent that hadn't seen the work, found four real faults, and all are fixed. The two worst: records under a second name that no `ack` could reach any more, and changes in a namespace that weren't listed because a type and a value share a name. Its own inputs were run again on the new code.
- **Each new guard was taken out,** 118 in all with those of the fixes, and in the end a test failed each time. Where at first none did, a test was added or sharpened.
- **Random records under two names,** about 2,300 states, joined and compared with a rule that was written separately: no answer and no open question was lost. On the version before the review, 131 of 161 were wrong.
- **`signatures` on real history:** 2,189 changed TypeScript files in projects on this machine, 4,824 changes, the same ones as without this branch. In 17 files the text says more, because a constant and a type share a name. The review's fixes, on 3,500 changed files with 6,422 changes: again the same ones are listed, and 109 texts differ, only by the word `default`.
- **`brief`, `brief <words>`, `brief <path>` and `coverage`** on copies of ten real projects, brought up to date with 0.5.1: the same as before in all of them. In a sparse checkout without `drift.lock`, `brief <path>` is now the same as in a full one in all ten. Before, it differed in eight.
- **The CI job's steps,** run in a clean clone: `tree-sitter` 0.27.0, the TypeScript grammar still 0.23.2, `uv.lock` unchanged.

## The release of 0.6.1 (D52)

Only the version, `uv.lock`, the heading in the changelog and the hook's `rev:` in the guide change, on the branch `release/0.6.1`. `src/` is as it was merged with `a582ccc`.

- 1369 tests pass, 1 is skipped. 551 of them are unit tests. ruff and mypy (`strict`) are clean.
- The wheel and the source archive have nothing of `eval/` or of this vault. Each was installed in a fresh environment and says `asbuilt 0.6.1`.
- The tag `v0.6.1` goes on the merge commit, when CI on `main` has passed. It publishes to PyPI.

## Open threads / next steps

- **`export = X`** is not listed by `signatures`, and neither is `export const { GET, POST } = handler` at the top of a module. Both were so before.
- **Accents, what is left:** a note that is deleted leaves its stamp under a second name until `compact`. CI runs on Linux, where disk and git agree, so the tests of this say most on a Mac.
- **A note that names `größe`** still binds nothing: code with such a name is no symbol to notes. Only `signatures` lists it.

## Notes for the next agent

- `uv pip` goes by `VIRTUAL_ENV` and `UV_PYTHON`, not by the folder that it runs in. Name the environment: `--python .venv`.
- Copies of real projects need the bridge first, or both versions end with 2 and look the same. That happened here with `coverage`: again two equal errors.
- For what TypeScript exports, ask its compiler (`checker.getExportsOfModule`), over all packages at hand. The tests that were written by hand had missed names from outside a namespace. But the compiler says only which names there are. That a change of one goes unnoticed took a reviewer.
- A command that starts to go by another name leaves what was recorded under the old one. Look for who has such records already.
- Where records can be there twice, dropping one of them needs a reason why it is the worse one. "The other has git's name" was none.
- A word that is taken out of a comparison takes every difference along that it stood for. Look for what else it told apart.
- A fault that a test "notices" proves nothing if the test fails without it. Run the tests on the real code first.
