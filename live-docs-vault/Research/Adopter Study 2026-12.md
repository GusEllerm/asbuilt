---
type: research
status: active
authority: log
summary: "What eleven projects show after up to three months on livedocs: the vault is used first as memory a fresh agent reads; the gate catches real drift but 36% of hand acks had no named symbol change; stamps.jsonl is outgrowing git; status claims go stale unseen."
created: 2026-12-22
updated: 2026-12-22
reviewed: 2026-12-22
tags: [live-docs, research, adopters]
---

# Adopter Study 2026-12

> **Provenance.** Gathered 2026-12-22 on livedocs 0.2.2 from the stamps files, vaults and git histories of the eleven projects that use livedocs on the user's machine, local Claude Code transcripts, and written answers from agents working in four adopters and in hpc-bridge (which has a vault but not livedocs). Counts were computed from the files. Agents' answers are marked as reports; they were not all checked. This repository is public, so private projects are described, not named. All of the projects belong to the user, so this is one person's way of working.

> **Correction (2026-12-23):** the 987 hand acks below are said to be of nine projects, but a recount gives 990 without gravity-works (the row after it) and 1,704 with it. Over all 1,704, the changed code was a named symbol in at least 633 and a whole file, a neighbour or nothing in most others.

## Takeaway

1. **The vault is the product people reach for; the gate is what makes it trustworthy.** The user's own account (2026-12-22): the value has been long-term memory, and being able to tell an agent "contextualise yourself using this".
2. **The gate works, and costs more than it should.** It catches real drift, but over a third of hand acks were for changes to nothing the note names.
3. **The gate can't see what a new reader relies on most:** "built", "not built", "next", "as of".
4. **The stamps file does not scale.** One adopter's will reach GitHub's file limit in weeks.

## How it is used

- **Memory first.** 723 live notes across the eleven vaults; 254 (35%) bind any code. The rest are plans, findings, decisions and status.
- **Everyone builds the same thing by hand.** All eleven added a Decision Log, which `livedocs new-vault` does not create. Ten of eleven put a dated status and a reading order in `Home.md`. Four wrote a Working Agreement.
- **A fresh agent spends 18–23 calls and 50–70k tokens getting its bearings** (two sessions given "get contextualised" on 2026-12-22). Each rebuilt the same picture: `Home.md`, note sizes, git log, open pull requests, the newest session log, the tail of the Decision Log.
- **Vaults outgrow "read this first".** `Home.md` passes 2,000 words in six of eleven vaults, and 6,000 in one. One Decision Log is 425 KB.
- hpc-bridge's agent disagrees with the premise: a brief naming three to five files works better than "get up to speed from the vault", which it uses as a place to look things up.

## What the gate gets right

- **Real catches.** In Baesian (2026-11-14), changing what account deletion erases flagged two notes that described it wrongly afterwards; both were edited. The personal website's deploy note was flagged when the build gained a step.
- **The message.** Agents report that it says what to do, and that stamping notes in the commit that contains them is right.
- **Snapshots.** Dated records cost nothing, and every adopter uses them.

## What it costs

| Finding | Evidence |
|---|---|
| **Acks for nothing the note names** | Of 987 hand acks in nine projects, 358 (36%) followed no change to a named symbol: a whole file, a config file, or nothing. A version bump in Baesian flagged eight notes. |
| **One hub file** | In gravity-works, still on pre-0.2 stamps, `src/boot.ts` was behind 515 of 714 hand acks. |
| **Same name, different thing** | "The note's `run()` is another command's" and similar reasons recur in four projects. |
| **Late binding** | A note written before its code stays unbound when the code arrives. One adopter runs `rebind` as routine and wrote its own check for it; 1,027 of its 1,043 `rebind` stamps changed nothing. |
| **Two-pass commits** | Blocked, ack each note, re-add two files, commit again. Agents script it in loops. |
| **The wrong heads-up** | The Stop hook tells an agent to update or ack a note it has just edited, which the commit will stamp anyway. |

## Where it breaks

- **`stamps.jsonl` grows without limit.** A private Python service's is 49.9 MiB after eight weeks, and grew about 23 MiB from 1 to 20 December. GitHub refuses files over 100 MiB. The latest stamp of each note is 0.4 MB of it.
- **It conflicts between branches.** Two adopters wrote merge rules for it; one of them set `merge=union`.
- **`verify` is slow at size:** 21–26 s for 117 notes there. Profiled: 2,863 parses, because nothing caches a parsed file.
- **Hashes changed in Python 3.15.** Import nodes gained an `is_lazy` field, which `_stable_dump` includes, so a function with an import inside it reads as changed between 3.12 and 3.15. This breaks P32's claim that `py2` hashes are stable across versions.
- **`init` and `new-vault` overwrite** an adopter's own hook and settings, and `livedocs.launcher` is shared by all worktrees of a clone.

## What it can't see

- **Status claims.** One adopter's Home was five merged pull requests behind, and one design note said both "nothing else is built" and that later parts were.
- **Claims that were never true.** Baesian's privacy policy said a record was kept a day; the code kept it indefinitely on a quiet project. Found by a hand audit.
- **Results.** A private research project's plan drew a conclusion its own data contradicts. Its agent's suggestion: many claims there are numbers from a named script and a data file, and could be anchored to both.
- **Notes that contradict each other.** Reported by the website, hpc-bridge and the private service.
- **Code elsewhere:** other repositories, git-ignored clones, data files, runs, Lean, CI configuration.

## Not answered

The long-running sessions of two private projects did not reply; their successors, which had just read their vaults cold, answered instead. Neither had made a commit, so neither could speak to the gate first-hand. No adopter has measured whether notes help an agent do better work.

## Implications

See [[Roadmap]].
