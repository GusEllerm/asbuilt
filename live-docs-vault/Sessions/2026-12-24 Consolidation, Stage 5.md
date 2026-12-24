---
type: session
status: active
authority: log
summary: "Stage 5 of the 0.6.0 consolidation (D39): the engine is split into moves, planner, checker and audit with no import in a circle, every report has one of eleven dispositions that all commands go by, and tests hold the layers in place. What changed for users, what an independent review found, and what is left for stage 6."
created: 2026-12-24
updated: 2026-12-24
reviewed: 2026-12-24
tags: [live-docs, session]
---

# 2026-12-24 Consolidation, Stage 5

Follows [[2026-12-24 Consolidation, Stage 4]].

## Goal

The user passed on the architect's brief for stage 5 (D39): break the circle of `affected`, `arrivals`, `check` and `stamp`, fix the engine's known faults on the way, and hold the result in place with tests. On a branch of its own, `consolidation/stage-5-engine-dag`, up to a pull request that waits for review. No new version. It was merged the same day, after an audit (D41).

## What was done

**The layers,** from the bottom up. A module uses only what is below it:

| Layer | Modules |
|---|---|
| primitives | `config`, `gitx`, `mentions`, `names`, `workflows`, `writer` |
| languages | `langs/*`, `astdiff` |
| records | `drift_io`, `stamps`, `staged`, `workspace` |
| engine, each on the one before | `symbols` → `moves` → `planner` → `arrivals`, `checker`, `stamp` (none of these three uses another) → `audit` |
| commands | everything else |

- **`moves.py`** says what stamped code looked like and where it is now. Its `CodeView` is the code of one tree for one run of a command. `check`, the stamps and `was_waiting` get the same one, so after a merge they choose between two branches' stamps in the same way.
- **`planner.py`** works out what a note's text binds, and writes nothing. `stamp.py` only writes.
- **`checker.py`** (was `check.py`) says how one note stands. `classify_report` turns a report into a `ReportDisposition`, and the gate, `verify`, `ack` and `rebind` all go by that. Each had rules of its own.
- **`audit.py`** (was `affected.py`) does that for many notes. `audit_vault` is the only place that checks a whole vault. `rebind` moved here from `stamp.py`.
- **`tests/test_architecture.py`** reads the source of the whole package. No import in a circle, also not in a function or for types only; nothing private of another module; each module in its layer; and `--version` and a commit that changes nothing load no parser and none of the engine.
- Strict mypy covers all of these modules now, and `workflows`.

## What changes for users

Also in the changelog.

- `verify` prints only the error when drift fails, also with `--json`.
- `ack` without a note names the files that can't be parsed. It said that every note was reconciled.
- A deleted file isn't "moved" because one constant of it is in another file. The gate acked that by itself.
- `check` doesn't show a text with another decorator as what was stamped.
- A `code_roots` entry that no file can be in stops every command.
- A note bound to asbuilt's own settings by mistake isn't told that it loses them.
- In a shallow clone, code that is gone from its file and is in another one asks, where it counted as moved. The history can't say there whether a second copy existed all along.
- A file that can't be parsed is never vouched for along with something else. It stays bound as it was until a person acks or edits the note.
- The gate no longer acks a note that was edited past it and whose code changed as well, because something else that the note names has arrived.

## Decisions

Agent decisions; the user can change each.

- **An eleventh disposition, `UNKNOWN`.** The brief names ten. A note that is gone, that was never stamped, or that drift leaves out fits none of them. As `CHECKER_ERROR` it would make `verify` end with 2 where it ends with 0 today.
- **A whole file counts as moved if all of it is at the new path** (drift's fingerprint, or in TypeScript and JavaScript the hash without comments). The brief asked never to call a file moved when its anchor has no hash for the whole. That would have made every renamed component file "broken", which two older tests forbid.
- **`code_roots` refuses more than the brief asked:** also `"."`, absolute paths and `..`. They leave out every file in the same way. `"./src"` is read as `"src"`, where it matched nothing.
- **Notes share the text that was stamped only if their hashes say all there is to know about it.** Each name that the note uses has a hash, and none is from before 0.5. An older one covers only a name's first definition, so two notes can have the same one for different texts. A whole file has only drift's fingerprint, which doesn't see lines added to a string. A search that found nothing is remembered for its own note only.
- **When a note was stamped is never shared.** It decides whether code has moved or one of two copies was removed. Two commits count: the one that bound the note to the code, by its own entry in `drift.lock`, and the last later one that changed the note's stamp while the code was still in its place. An edit of the note or an ack leaves `drift.lock` as it is, so the first alone would be too early. If the history doesn't say when the note was bound, the last commit decides.
- **`ack` still ends with 0 when a file can't be parsed,** as `verify` does. It says so and doesn't call the vault reconciled.
- **In a sparse checkout `verify` lists unstamped notes that are left out,** because the whole audit reads the completed copy.

## The architect's audit of `ff36e88`

The user passed it on. It accepted the eleventh disposition, the rule for renamed files, `code_roots`, and the gate's answer for a note that was edited past it. It held the merge for three ways in which a real change could still pass, and all three were real:

1. **A copy that was removed counted as moved,** if the copy had been made between the note's first stamp and an ack of a decorator, or if only another note's binding was left in the history. Fixed as asked: the note's own entry, the exact decorator, and otherwise the last commit. That left the same hole for a note that is *edited* or acked with a reason after the copy was made, which is far more common, so the note's stamps in the history count now, too, those that a merge commit made included (`git log -G` passes over merges without `-m`).
2. **A note that was edited past the gate lost the reason that a file couldn't be parsed,** and `ack` stamped it with that file as it was. The reasons stay now, and only a note with no other reason is `UNCOVERED`.
3. **A harmless change was acked with a file beside it that couldn't be parsed.** `mechanically_benign` wants no reasons now. The same happened when a name that the note waits for arrived, which the audit didn't list: the gate and `ack` bind the name, and leave the file bound as it was. `rebind` leaves a note alone if drift says nothing about some of its code.

The cost of (1): after an ack that was only about a decorator, code that really moved past the gate asks once. So does code that moved before its note was renamed, if nobody had acked the move: git shows the note's own entry only from the rename on. The points of polish are in, too.

### A review of those fixes

An independent agent looked for a real change that still passes, and found six ways. All six are on `main` as well, so they are older than this stage. They are fixed in a commit of their own, each with tests:

1. **A mention that an edit past the gate wrote in another way,** `gauge(x)` for `gauge()`, counted as taken out of the note. Its code could change, and `ack` stamped the note. Now a new mention of the same name keeps the binding compared.
2. **A name in a file that can't be read, and something else of that name in another file:** when anything arrived that the note waited for, the gate and `ack` bound the name to the other file.
3. **Code that drift doesn't find in a file that can't be read** counted as moved if another file had the old version. It is broken now, not "can't be parsed", so that nothing gets quieter.
4. **A merge that waits to be committed** went by the last commit of the branch that it goes into. A note that was broken on the other branch was acked by the gate. Now the commit being merged counts, too.
5. **One commit that stamps the note and takes the code away:** the commit before it says what there was.
6. **A version of a file that can't be parsed** looked as if the code wasn't in it.

The agent then looked at those fixes, and found faults in the first version of three:

- After (3), a person's `ack` didn't settle it, and the gate asked again at every commit. Only the gate and bare `ack` hold a name to a file that can't be read now.
- (1) went by any shared part of a name. A note that somebody without the hook corrected together with its code, `Box.fetch` for a renamed `Box.area`, failed in CI. It goes by the last part of the name now, not by another class or file.
- (5) and the audit's (1) took only the newest stamp, so an edit on `main` hid the stamp that a branch had made with both copies there. The last stamp on each branch counts now, but not in a commit that bound the note to the new place.

What stays. The first two were so before this stage:

- An edit past the gate that names **another part** of the same code, `Store` for `Store.load`, or one function for the whole file, is a new claim. Nothing was stamped that it could be compared with.
- A name deleted from a file that can't be parsed: an `ack` doesn't settle that, although it says that it did. Only an edit that takes the name out of the note does.
- After `git merge --squash` and `git restore`, git leaves its `SQUASH_MSG`. Until the next commit, code that moves to a path which that branch had asks once.

## Verification

- ruff and mypy are clean (37 files). 1067 tests pass and 1 is skipped; 303 of them are unit tests, which take seconds. The package builds. CI runs the tests on 3.12 to 3.15.
- **An independent review found three ways in which a real change passed,** all in the first version of `moves.py`. (1) Notes shared the commit of the stamped text, and with it the answer to whether a copy existed when the note was stamped. (2) With the decorator asked for, the commit was often unknown, and unknown counted as "no copy". (3) Notes with hashes from before 0.5 shared texts that differ. All three are fixed, each with a test that fails on the first version. The tests that were there had passed.
- **A table of 960 cases** compares `verify` before this stage and after it: three kinds of code, three kinds of hash, both orders of two notes, eight things that can happen between their stamps, and eight changes past the gate. Every exit code is the same. Twelve differ in one phrase, where the new one is right: a comment changed, and not the decorator. In 54 the code is gone after an ack that was only about a decorator, and the note is broken where it was "moved": that is the cost named above. On the first version the same table finds 174 differences, and in 20 of them `verify` ends with 0 where it ended with 1.
- **Random histories didn't find that.** About 400 comparisons on the first version showed only other wording. The cases that matter need two notes, one between the other's stamp and the change, and chance rarely builds that.
- **156 faults,** 82 of this stage and the 74 of stage 4, each put back in a copy of its own: a test catches every one. The first run after the audit's fixes missed three and showed what the tests left out: a merge that stamps the note, and a stamp made after the code had left.
- **186 commands on copies of ten real projects:** the same exit codes, `drift.lock` and stamps as before. The output differs in the new line about files that can't be parsed, and in `base_commit`.

## Open threads / next steps

1. **For stage 6:** `audit_vault(..., include_ack_counts=True)` has everything that `brief.trust` works out by itself: found but never checked, edited, unparsed, unchecked, and how often a text was acked. `brief` still loads the stamps a second time for that. It passes over a note that was a dated record and no longer is; as `UNCOVERED` it would be named.
2. **An edit after a merge can be told that it settles something that was settled.** Where two branches acked different keys of one JSON or TOML file, and the note is then edited, the gate says that it was waiting on both keys. No commit is blocked. `stamps.vouched` trusts, for a text that no stamp has, only the stamp that `drift.lock` agrees with. It was so before this stage.
3. **After an ack that changed only a decorator, `check` has no earlier text to show.** `drift.lock` doesn't change with such an ack, and the history is searched by `drift.lock`. It names the change without the old code.
4. **A renamed file that a note names by its path is asked about,** as before. A binding of the whole file without any name in it has nothing to follow it by.
5. Everything that livedocs and 0.1 wrote is still read, until stage 7. `astdiff.py` stays a thin front until then.

## Notes for the next agent

- A new module needs a place in `LAYERS` in `tests/test_architecture.py`. If a test there fails, move the shared part down, not the import into a function.
- The commit that `stamped_source` returns is one that has the right text. It is not when this note was stamped: another note may have found it.
- Whoever checks and stamps more than one note makes one `CodeView` and passes it on. It keeps what it has read, so it is for one run and one tree.
- To ask what a note needs, call `classify_report`, and don't compare `state` and `reasons`.
