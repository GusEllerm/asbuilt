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

The user passed on the architect's brief for stage 5 (D39): break the circle of `affected`, `arrivals`, `check` and `stamp`, fix the engine's known faults on the way, and hold the result in place with tests. On a branch of its own, `consolidation/stage-5-engine-dag`, up to a pull request that waits for review. No new version.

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
- The gate no longer acks a note that was edited past it and whose code changed as well, because something else that the note names has arrived.

## Decisions

Agent decisions; the user can change each.

- **An eleventh disposition, `UNKNOWN`.** The brief names ten. A note that is gone, that was never stamped, or that drift leaves out fits none of them. As `CHECKER_ERROR` it would make `verify` end with 2 where it ends with 0 today.
- **A whole file counts as moved if all of it is at the new path** (drift's fingerprint, or in TypeScript and JavaScript the hash without comments). The brief asked never to call a file moved when its anchor has no hash for the whole. That would have made every renamed component file "broken", which two older tests forbid.
- **`code_roots` refuses more than the brief asked:** also `"."`, absolute paths and `..`. They leave out every file in the same way. `"./src"` is read as `"src"`, where it matched nothing.
- **Notes share the text that was stamped only if their hashes say all there is to know about it.** Each name that the note uses has a hash, and none is from before 0.5. An older one covers only a name's first definition, so two notes can have the same one for different texts. A whole file has only drift's fingerprint, which doesn't see lines added to a string. A search that found nothing is remembered for its own note only.
- **When a note was stamped is never shared.** It decides whether code has moved or one of two copies was removed, and is looked up in the note's own history, whatever the decorators were: an ack of a decorator leaves no trace in `drift.lock`. If the history doesn't say, the last commit decides.
- **`ack` still ends with 0 when a file can't be parsed,** as `verify` does. It says so and doesn't call the vault reconciled.
- **In a sparse checkout `verify` lists unstamped notes that are left out,** because the whole audit reads the completed copy.

## Verification

- ruff and mypy are clean (37 files). 1000 tests pass and 1 is skipped; 297 of them are unit tests, which take seconds. The package builds. CI runs the tests on 3.12 to 3.15.
- **An independent review found three ways in which a real change passed,** all in the first version of `moves.py`. (1) Notes shared the commit of the stamped text, and with it the answer to whether a copy existed when the note was stamped. (2) With the decorator asked for, the commit was often unknown, and unknown counted as "no copy". (3) Notes with hashes from before 0.5 shared texts that differ. All three are fixed, each with a test that fails on the first version. The tests that were there had passed.
- **A table of 960 cases** compares `verify` before this stage and after it: three kinds of code, three kinds of hash, both orders of two notes, eight things that can happen between their stamps, and eight changes past the gate. Every exit code and every state is the same. Twelve differ in one phrase, where the new one is right: a comment changed, and not the decorator. On the first version the same table finds 174 differences, and in 20 of them `verify` ends with 0 where it ended with 1.
- **Random histories didn't find that.** About 400 comparisons on the first version showed only other wording. The cases that matter need two notes, one between the other's stamp and the change, and chance rarely builds that.
- **39 faults of this stage and the 74 of stage 4,** each put back in a copy of its own: a test catches every one.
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
