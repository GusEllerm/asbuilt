---
type: session
status: active
authority: log
summary: "Stage 7 of the 0.6.0 consolidation (D45): asbuilt reads only what 0.5 and later wrote, and refuses anything older with the commands that bring it up to date; damaged stamps and notes that aren't UTF-8 are named; the section in AGENTS.md stands between markers; mypy is strict for everything. What was checked, where this differs from the brief, and what is left for stage 8."
created: 2026-12-24
updated: 2026-12-24
reviewed: 2026-12-24
tags: [live-docs, session]
---

# 2026-12-24 Consolidation, Stage 7

Follows [[2026-12-24 Consolidation, Stage 6]].

## Goal

The user passed on the architect's brief for stage 7 (D45): take out everything that reads what livedocs and the versions before 0.5 wrote, in one step, and refuse such things wherever they are found, so that nothing passes unchecked for it. With it two leftovers of stage 6 (cut-off stamps, notes that aren't UTF-8), markers around the section in `AGENTS.md`, and strict mypy for the last five modules. On a branch of its own, `consolidation/stage-7-legacy-cutover`, up to a pull request that waits for the Gate D review. No new version. It was merged the same day, after that review (D47).

## What was done

- **`names.py` is gone.** `config.py` has the names of the folders, and `file()`, which says where the settings are and refuses `.livedocs/config.json`. `from_livedocs()` there words every refusal of the old folder, and `bridge()` writes the commands for 0.5.1.
- **Stamps:** every line is looked at when the file is loaded, also those of notes that nobody asks about. Few are parsed: one whose beginning doesn't say its format, that may have an old hash in it, or that doesn't end as a stamp does. `Stamp.from_json` turns every way in which a line can be wrong into `Unreadable`, with the note's name. `read_note` does it for notes.
- **Hashes:** only `py3:`, `ts1:` and `json1:`. The code for 0.1's and 0.2's is gone from `langs/python.py`. `_ADDED_FIELDS` and the dump without empty fields stay, because hashes on Python 3.15 depend on them.
- **The gate and `init` ask git's index** for the two old files too.
- **`AGENTS.md`:** `init` replaces what is between `<!-- >>> asbuilt >>> -->` and `<!-- <<< asbuilt <<< -->`. A section of 0.5.0 or 0.5.1 without them is recognised by a hash of its words and gets them.
- **Also gone as dead code:** `Writer.move`, `Writer.remove` and what only the move out of `.livedocs/` needed.
- `src/` has about 220 lines less.

## What changes for users

In the changelog, at the beginning of 0.6.0. In one sentence: a project from before 0.5 runs `init`, `compact` and `rebind` of 0.5.1 once, and until then this version stops and says so.

## Where this differs from the brief

- **The remedy for old hashes is `compact` and `rebind`, not `rebind` alone.** `rebind` leaves the stamps of deleted notes and the older of two stamps of one note, so with it alone the message comes back for ever. It also leaves notes whose code changed, so the message names 0.5.1's `ack` too.
- **With settings in both folders the message doesn't name 0.5.1.** Its `init` leaves that to whoever knows the project. It says to take over what is needed and delete the old file.
- **With a link between the two folders it says to delete the link.** 0.5.1 would join the two and then delete the only one there is.
- **`LIVEDOCS_VAULT` is refused** if it names another vault than the settings do. The brief only said not to read it. Then the gate would have passed without checking anything.
- **`init` and `new-vault` don't stop for a note that isn't UTF-8.** They set up and say nothing about any note.
- **`"file_anchors": null` is let be,** like every other key that is null.
- **`githook.runs_gate` looks at the end of a path.** `…/asbuilt/.venv/bin/livedocs` counted as asbuilt.
- **`eval/replay.py` moves old settings** to where today's code reads them, so that a history that begins with livedocs can still be replayed.
- The two agent hooks cut an error off after 200 characters, in the middle of the commands. They don't any more.

## What an independent review found

An agent tried states that the tests missed, with the sources of real old versions. It found no old record that `verify` or the gate reported as fine. It did find advice that led nowhere, which is fixed, each with a test: the first three points above, `git add -A` as the remedy in a sparse checkout, `init` writing new settings beside old ones that only git had, `LIVEDOCS_VAULT` beside a setting, hooks that cut the message, paths in git hooks, a message that said "before 0.2.3" where "before 0.5" is right, and a section in a file with both kinds of line ends, which was never updated.

Two of its findings stay, because the brief asks for what causes them:

- **A leftover cache can be committed.** Whoever pulls the move out of `.livedocs/` keeps the untracked `<vault>/.livedocs/cache/`, whose ignore rule has moved. The gate took it out of a commit until now. `git add -A` stages it.
- **The history of stamps begins with `.asbuilt/`.** `changes` no longer looks for commits that changed `.livedocs/stamps.jsonl`. In one case, two copies of a TypeScript file of which one was removed before the move, `verify` said "broken" and says "changed" now. Both fail.

## What the architect's review found

Gate D of `53e1244` asked for three fixes and seven small ones (D46). Each was tried on the old code first, and has a test in the file that owns its subject.

- **The two agent hooks said nothing in a sparse checkout that leaves out `.livedocs/`.** They took it for a project without a vault. Leaving out today's `.asbuilt/` did the same, in 0.5.1 too. Both hooks now ask git's index when they find no vault, as the gate does (`workspace.staged_config`). They ask only then: between the move by 0.5.1 and its `git add`, git still has the old settings, and nothing is wrong.
- **`fp` and `deco` in a stamp could be a list or an object,** and `verify` ended in a traceback. All other fields were tried with every wrong type as well, and held.
- **`ack` ended in a traceback for a byte that isn't UTF-8,** because `staged.join` looks for a conflict before anything reads the records. The review proposed to pass over such a file. But if it has git's conflict markers too, the message would say to run `ack`, for ever. So `join` settles the conflict and leaves the byte as it is, and whatever reads the file next names it.
- **The small ones:** `gitx.tracked` takes a path and not a pattern, `runs_gate` isn't fooled by a folder `asbuilt.git/`, a vault may be called `path`, a damaged hash of a note that is gone is `Unreadable`, `LIVEDOCS_VAULT` is named when it points outside the repository, the test of a hook with a byte that isn't UTF-8 has something to replace, and `eval/replay.py` keeps the newer settings of two.

Looking for more of the same kind found two:

- **`drift.lock` with a number or a date where text belongs** ended `verify`, `ack`, `brief` and others in a traceback. `parse_lock` refuses it now.
- **Commands that read a sparse checkout through a complete copy** said to move the old records with 0.5.1, which can't see them there. They now say what the gate says: `git sparse-checkout disable` first. Followed word for word with the real 0.5.1, that ends with a `verify` that passes.

## Verification

- 1264 tests pass, 1 is skipped. 495 of them are unit tests, which took one second. ruff is clean, and so is mypy with `strict = true` for the whole package.
- **71 guards taken out, one at a time,** each in a copy of its own: a test notices every one. In the first run, with 55, a test was missing for one, that `init` parses each stamp.
- **Every field of a stamp with every wrong type** under `verify`, `check` and `brief`, and **every field of `drift.lock` with nine wrong values, and a wrong byte in seven places of the two files,** under ten commands and the gate: nothing ends in a traceback.
- **Projects made with each of the nine released versions before 0.5.1,** with a note whose code had changed, one that was edited past the gate, and an old branch merged after the move. Doing word for word what the messages said led to records that this version reads, also through the merge conflict.
- **Copies of ten real projects:** all ten had stamps in the old format and were refused. `compact` and `rebind` of 0.5.1 were enough for nine, and one needed two notes acked. After that `verify`, `verify --json`, `coverage` and the gate print the same as `main`. *Corrected in stage 8: this said `brief --json` too, which doesn't exist, so two equal usage errors were compared. Repeated with `brief`, it prints the same in all ten.* These copies are from before the last updates of the projects, so they don't say what the projects need today.
- **Python hashes** of 9,045 names in 154 files of the standard library are the same as before. The golden hashes in the tests have names with several definitions now, made with 0.5.1.
- The wheel and the sdist have no `eval/`, and `asbuilt` is the only command.

## Open threads / next steps

- **Stage 8 waits for the architect's brief.** Nothing of it is started. Gate D of the blueprint is passed.
- **For stage 8:** `docs/guide.md` still describes the way from livedocs as if this version read old projects, and says nothing of `memory` or the markers. README mentions livedocs once. The version is still 0.5.1.
- **For stage 8, before the release:** which adopters still have old stamps. Each of them needs 0.5.1's `compact` and `rebind` before 0.6.0, and its CI must not get 0.6.0 first.
- Left from stage 6: `brief` reads `drift.lock` twice, a file name in decomposed Unicode counts as not bound there, and `memory` changed by hand can put the home note among the session logs.
- What somebody writes between the two markers is replaced by the next `init` without a word. The changelog says so.
- A project whose vault is known only from `ASBUILT_VAULT` has to add `--vault` to the commands for 0.5.1. That version says so itself.

## Notes for the next agent

- To test the way from an old version, use its real source: `git archive v0.2.2 src`, and run it with `PYTHONPATH`. Records that a test makes up have only the faults that somebody thought of.
- After writing a message that names a command, run that command in the state the message is about, and then again. Three of ours led in a circle.
