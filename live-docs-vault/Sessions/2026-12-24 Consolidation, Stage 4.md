---
type: session
status: active
authority: log
summary: "Stage 4 of the 0.6.0 consolidation (D36): one lock per checkout for whoever writes the records, records replaced whole, and Workspace, RecordStore and SnapshotSession in workspace.py. What changed for users, what was measured about drift, and what is left for later stages."
created: 2026-12-24
updated: 2026-12-24
reviewed: 2026-12-24
tags: [live-docs, session]
---

# 2026-12-24 Consolidation, Stage 4

Follows [[2026-12-24 Consolidation, Stages 1 to 3]].

## Goal

The user passed on the architect's brief for stage 4 (D36): one lock for all writers, atomic writes, names escaped as TOML in one place, `Workspace`, `RecordStore` and `SnapshotSession`, and four faults in caches and hooks. On a branch of its own, `consolidation/stage-4-store-locks`, up to a pull request that waits for review. Not merged, no new version.

## What was done

- **One lock per checkout** (`stamps.writing`), because `drift.lock` belongs to all its vaults. The file is `asbuilt-write.lock` in git's own folder, found by its real path. Threads of a process take turns on an `RLock`, and the one whose turn it is holds `flock` for the process. A copy of what is staged has no git folder, so its lock is in the vault's cache.
- **`ack`, `compact`, `rebind`, `stamp --all` and the gate hold it from their first look at the records to their last write.** The gate looks once before that (D37): if the commit has nothing to do with the notes, it is done.
- **`src/asbuilt/workspace.py`** has three things. `Workspace` is one tree of files with its settings, and where git is asked about it. `RecordStore` is that tree's `drift.lock` and stamps: read, moved, dropped and staged together, and read again after each write and each time the lock is taken. `SnapshotSession` makes records in a copy of what is staged. The gate starts from the staged records and drops its own when it blocks; `ack` starts from the checkout's and keeps what it acked, also when it ends with 1.
- **Every write of a record replaces the file** (`writer.replace_file`). drift itself writes `drift.lock` in place, so when drift fails or is killed, the old file is put back.
- **Names are quoted for TOML in one function,** `gitx.toml`, the way drift does it. `drift_io.rename` changes only the lines of the renamed note.
- **A conflict in `drift.lock` is read once as each side has it.** Read as one list of lines, a binding could go to another note or be lost, because git leaves out of a conflict what both sides share.
- **Caches:** `drift.lock` is no longer kept for the life of the process, fingerprints are kept by the hash of the text and never after a timeout, and each repository has its own `asbuilt.drift`.
- **`hooks.deadline`** writes its answer with `os.write`, puts back the handler and the alarm that were set before, and does nothing where there is no such signal or off the main thread.

## What changes for users

Also in the changelog.

- 0.5 and 0.6 don't wait for each other: their locks are in different places.
- The gate goes by the settings that are staged, `vault` included. An `ignore_paths` that was widened but not staged, or a `config.json` that was deleted but not staged, let commits through.
- When drift takes too long while a note is stamped, the command stops and the note keeps the records it had. Until now it recorded a stamp without that binding, and nothing checked that code from then on.
- In a sandbox that may not write to `.git`, commands that write the records say that they can't be locked.

## Measured about drift 0.10.1

- It writes `drift.lock` over the old file, sorted by note and then target. It escapes `"`, `\` and the usual five control characters, leaves other text as it is, and can't read `\u00e9`.
- A name with another control character makes `drift link` fail **after** it has emptied `drift.lock`. asbuilt refuses such names.
- It says "cannot compute fingerprint" or "target not found" for code that has none. Everything else it may say is about drift or the file system, so it isn't kept as an answer.

## Verification

- **Faults put back.** 74 faults, each in a copy of its own, are each caught by a test: the old ones that the brief names, the ones that two reviews and the audit found, and 20 ways to get the fixes for the audit wrong.
- **Real commits next to real acks.** While another process held the lock, `git commit -a` of a README went through in about a second. Before the audit's change it was still waiting after eight.
- **Old and new on real projects.** On copies of ten projects, 186 commands that read or write records gave the same output, exit code, `drift.lock` and stamps as before stage 4. One run of the Stop hook met its limit of 15 s on a busy machine; with more time, its answer is the same too. No command takes noticeably more CPU.
- **The whole suite** passes: 921 tests, 244 of them unit tests that take a few seconds. Before the audit's fixes it also passed with tree-sitter 0.27.0.
- **Two independent reviews,** one of the locking and one of names, settings, caches and the tests. Neither found a loss of records in the lock itself: 24 interrupted acks, parallel commits with acks and `compact`, and about 960 random operations compared with the old code. What they found is fixed, each with a test:
  - The lock of a copy was looked for in every folder above it. A `.git` above the temporary files (a home folder that is a repository, an empty `/tmp/.git`) blocked every commit.
  - The staged settings were read as git stores them, which with git-lfs or git-crypt isn't JSON.
  - `vault` still came from the file in the checkout.
  - A note at which drift stopped kept some of its new bindings and no stamp, and `stamp --all` then passed over it.
  - One of the new tests failed about once in 40 runs, and four faults could be put back without a test noticing.
  - Older faults: a commit that was blocked could drop bindings when `drift.lock` is ignored by git, `ack` after `git rm drift.lock` made a nearly empty one, and the conflict with shared lines above.

## The architect's audit

Of the pull request at `63d9eab`, by two reviewers. All of it is in the branch, each fault with a test:

- **One record could stay staged when git refused the other.** `drift.lock` and the stamps were staged one after the other. With `*.jsonl` in `.gitignore`, a blocked commit left `drift.lock` in the index, in the worst case as a file that no longer existed. The audit asked for one `git add` with both paths. **That isn't enough:** given an ignored path, `git add` fails and stages the others all the same (git 2.54 and 2.56). `git add --dry-run` fails in the same way and stages nothing, so `staged.stage_records` does that first. It costs 10 to 20 ms, only when records are written.
- **Asking whether the lock is held could write.** For a folder without `.git`, `stamps.lock_path` made the cache folder, and in a read-only one it ended in a `PermissionError`. Now only taking the lock makes the folder, and if that fails, the records are "busy".
- **The gate looks before it locks** (D37, the open question of this log). `_unrelated` in `hooks/pre_commit.py` writes nothing and can only say that the commit has nothing to do with the notes. Otherwise, or when `drift.lock` can't be read because drift is halfway through writing it, the gate takes the lock and reads everything again.
- **Smaller ones:** a drift that stops while a binding is dropped stops the stamp, as when it binds; a rename changes both records or neither, and writes no stamps if the note has none; `stamp --all` says what to run when git can't stage the records; which notes waited is read from the staged records; the temporary file of a record starts with a dot; and two places in the lock's own bookkeeping.

## Decisions

Agent decisions; the user can change each.

- **`rebind` holds the lock for as long as it runs,** as the brief says. In a big vault that can be longer than the minute that others wait, and they then stop with "busy".
- **`asbuilt stamp` locks twice:** once for the quick refusal ("nothing changed since the last stamp"), and again after it has read the code, so that others don't wait for that. What it recorded is decided under the second.
- **A timeout stops `stamp` and `rebind`** where the brief asked only that it isn't remembered as "no fingerprint". The stamp without the binding was the same fault one step further on.
- **`LOCK_WAIT_S` stays 60 s.**

## Open threads / next steps

1. **An `ack` that meets a `git commit -a` or `git commit <path>` can't stage its records.** git keeps the index to itself until the hook is done. The `ack` ends with 2 and says what to run; the records are written. A commit that has nothing to do with the notes no longer waits for the `ack`, so that window is now about a second (the start of the gate), and not up to a minute. It was so in 0.5.1 too. Trying `git add` again for a few seconds would close most of it. Not built: the audit didn't ask for it.
2. **The architect's last look,** then the merge. Stage 5 (`moves.py`, `planner.py`, `checker.py`, `audit.py`, and the import cycle of `affected`, `arrivals`, `check` and `stamp`) isn't started.
3. **A reader can still meet a `drift.lock` that drift is writing,** because drift writes in place and reading takes no lock. `verify` or a hook then says that it can't be read. It is only possible while another command stamps in the same checkout.
4. **The two files aren't replaced as a pair.** An interruption between them leaves one new and one old, which the next check reports as changed.
5. **On Windows only threads take turns,** because there is no `flock`.
6. Older and left as it was: in one of the ten projects the Stop hook takes about 15 s of CPU, so on a busy machine it meets its limit and says that it knows nothing. A `drift.lock` that is committed with CRLF line ends has no history for `check` to show.
7. Everything that livedocs and 0.1 wrote is still read, until stage 7.

## Notes for the next agent

- To write a record, go through a `RecordStore`, inside `records.writing()` from the first thing you read. Tests follow the commands that write: they fail on a write without the lock, and when `ack`, `compact`, `rebind`, `stamp --all` or the gate locks more than once.
- A new test about the lock goes in `tests/test_records.py`.
