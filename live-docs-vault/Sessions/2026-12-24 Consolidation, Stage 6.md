---
type: session
status: active
authority: log
summary: "Stage 6 of the 0.6.0 consolidation (D42): vault.py holds what notes say and which note is which, a vault can name its own home note, decision log and folders under `memory`, and brief takes what it says about trust from audit_vault. What changed for users, what was checked, and what is left for stage 7."
created: 2026-12-24
updated: 2026-12-24
reviewed: 2026-12-24
tags: [live-docs, session]
---

# 2026-12-24 Consolidation, Stage 6

Follows [[2026-12-24 Consolidation, Stage 5]].

## Goal

The user passed on the architect's brief for stage 6 (D42): move the Markdown and the conventions of a vault out of `brief.py` into a module that knows no git, records or code; let the five settings under `memory` count (D8 of the blueprint); have `brief` go by `audit_vault`. On a branch of its own, `consolidation/stage-6-memory-vault`, up to a pull request that waits for review. No new version. It was merged the same day, after a review (D44).

## What was done

- **`vault.py`** has the parsers (sections, items, dates, rows, links, the words of a task), the names that vaults have (`HOMES`, `STATUS`, `DECISIONS`, …), and `Vault`: the notes, with `home`, `decision_log` and `session_logs`. It imports `config`, `mentions` and `names`; it has a layer of its own above the primitives, and a test names those three.
- **A setting under `memory` is all that counts for its kind of note.** With `home` set and nothing there, `home` is None. No `Home.md` stands in for it.
- **`brief.py`** makes one `Workspace` and so reads the settings once; it read them for each note, up to three times. What it says about trust comes from one `audit_vault`, in a thread that has a `RecordStore` of its own.
- **`grown`** gets the settings of the staged tree from the gate.
- **`new-vault`** makes everything where `memory` says, if config.json is there before it runs: notes, folders, `snapshot_globs`, Obsidian's templates folder, and the names in the text that it writes.
- Strict mypy covers `vault` and `brief`.

## What changes for users

Also in the changelog. Without `memory`, `brief` and `new-vault` print and write what they did, but for this:

- `brief` names notes that were stamped as dated records and no longer are, and notes that the check can't say anything about. They were in none of its lines, though it counts all the others, so nobody could tell that nothing checks them.
- A note that was bound as found stays "never checked by anybody" when a comment in its code changes. It moved to the checked ones until the next commit of that code.
- With a merge conflict in the stamps it says that nothing was checked and prints the rest. It ended with 2 and only the error.
- An error in it doesn't wait for drift.

## Where this differs from the brief

- **A daemon thread, not an executor with `shutdown(wait=False)`.** With that, the error leaves `render()` at once, but Python waits for an executor's threads when it ends, so the command still hung until drift was done: 25 s with a drift that takes 25 s, and that can be 180 s. A test runs the command and measures it. Such a thread tidies nothing up when the command ends, so the copy that a sparse checkout needs is made, and removed, by the main thread.
- **`brief` says when a setting leads to no note.** The brief only asked for None. A misspelt path would have looked like a vault without a status.
- **`new-vault` refuses settings that can't work,** first of two kinds: a `home` or `decision_log` that doesn't end in `.md`, which would be no note, and a path that a Mac finds only because it ignores case. `sessions/*` matches nothing in `Sessions/`, so the logs there would be checked, and stop commits. The architect asked for more of this; see below.
- **A home note, a decision log or a template that the settings put in `sessions_dir` isn't a session log.** Otherwise the decision log could be shown as the newest one.

## What an independent review found

An agent compared old and new on about 14,600 generated vaults, 171 small repositories and 84 cases of `new-vault`. What it found is fixed, each with a test:

1. `new-vault` failed where `config.json` was an empty file. It had worked before.
2. In a sparse checkout `brief` counted unchecked notes that the checkout leaves out.
3. The note that was bound as found, above. The version before had that fault as well.
4. The new lines were wrong in two cases. A folder of session logs without a log yet was "not there", and a dated record whose edit isn't committed was said to need an `ack`, where the commit stamps it.
5. An interrupted `brief` left the copy of a sparse checkout behind.
6. A template could be shown as another branch's session log, and a misspelt `templates_dir` was passed over.
7. One of the new tests accepted "checked" for every kind of note.

## The architect's review of `650160a`

The user passed it on (D43): three must-fixes and some polish, before the merge. Each was real, and each has a test in the file that owns the subject.

1. **What is a session log.** `brief` asks that of paths from another branch, which `Vault.load` has not sorted out. So a branch that only added `Sessions/Templates/Session log.md`, or something in `.trash/`, had that shown as its session log, and a `Decision Log.md` in `Sessions/` was both. `is_session_log` now asks the same functions as everything else: hidden, home note, decision log, template.
2. **Places that get in each other's way.** `new-vault` made vaults in which `brief` missed what had just been made, or in which nothing checked the home note. `_fit_together` goes through all the paths it plans, compares them as a Mac does (on every system, because a Mac may check the repository out), and refuses before anything is written. Beside what the review listed it stops five more: a name that is a note and a folder, where the old code gave up halfway and left half a vault; `Reference/Review ….md`; a folder for logs or templates that is `Modules/`; session logs inside the templates, where `brief` finds none; and one that has the usual name of the other, such as `decision_log: "Home.md"` beside an `Index.md`.
3. **The test with a slow drift** left a `sleep` running. It ends exactly that process now, by its id.

Polish: the usual names only count for `.md` files, `./Home.md` is `Home.md`, a decision log with a name of its own has that as its title, and the test about a sparse checkout no longer runs drift beside the removal of its copy.

What `new-vault` can't stop: somebody who changes `memory` later by hand can still put the home note among the session logs.

## Verification

- 1128 tests pass, 1 is skipped. The unit tests are 362 of them (303 before this stage) and take 2 to 9 seconds, depending on what else the machine does. ruff and strict mypy are clean, and neither package has `eval/` in it.
- **`brief` and `new-vault` without settings, before and after:** 105 commands on copies of ten real projects and three new vaults, with code and notes changed past the gate, and with `drift.lock` missing or in conflict. The same output and exit codes, and the same files in the new vaults. One line differed, because a commit became a day old between the two runs.
- **76 faults put into the new code,** each in a copy of its own: a test notices every one. The first run had missed four of 66, and those got tests. After the architect's review 26 more, for what it changed: the first run missed one, which has a test now.
- **`new-vault` with 526 random settings,** on a Mac: in the 221 vaults that it made, `brief` finds everything and the commit checks what it should. The 305 it refused have nothing written in them. 160 of those are refused for a name alone, and the other 145 break the code from before the review. An earlier round had found the case of the `Index.md`.
- `asbuilt brief` with an error in it and a drift that takes 25 seconds ends after 0.4 s. On `main` it took 25 s.

## Open threads / next steps

- **Stage 7 waits for the architect's brief.** Nothing of it is started. Gate C of the blueprint, which comes before it, is passed: `brief` without settings as before, the settings working in `brief` and `new-vault`, and `brief` ending with 0 where the records are missing or in conflict. All three have tests.
- **For stage 7:** a line of the stamps that is cut off in the middle, and a note that isn't UTF-8, both end `verify` and `brief` in a traceback, with exit code 1. No commit passes by it, but nobody is told what to do. `main` did the same. `Stamp.from_json` is the place to raise `Unreadable`.
- **For stage 7:** `scaffold._memory` finds `.livedocs/` through `names.folder`, like everything else that has to go.
- A file name that a Mac keeps in decomposed Unicode counts as not bound in `brief`. It did before too.
- `new-vault` refuses a home note or decision log under `sessions_dir` or `templates_dir`. If the settings are changed later by hand, nothing says that such a note isn't checked.
- With `sessions_dir` set, a log that has the name of its own folder (`journal/monday/monday.md`) counts as the note about that folder, by the rule in the brief.
- `brief` reads `drift.lock` twice: in the audit, and for "Read next".
- `docs/guide.md` says nothing of `memory` yet. That is stage 8.

## Notes for the next agent

- An executor's threads keep Python alive at its end, whatever `shutdown` was told. Test such a thing on the command, not on the function.
- A job that a shell starts with `&` ignores SIGINT, and so does the Python in it. A test of an interrupt has to run in the foreground.
- A real `drift` on the PATH comes before the one in the git setting. Tests that need a drift of their own set `ASBUILT_DRIFT`.

