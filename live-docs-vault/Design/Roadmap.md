---
type: design
status: active
authority: specifies
summary: "Roadmap from the adopter study. Steps 1–4 (fixes, the name asbuilt and a new README, a quieter gate, a briefing for fresh agents) are built as 0.2.3–0.5.0, with what they measured. What came after them is 0.7.0, in three stages: a better brief, a warning about merged pull requests, and tested instructions for an audit."
created: 2026-12-22
updated: 2026-12-25
reviewed: 2026-12-22
tags: [live-docs, design, roadmap]
---

# Roadmap

Proposed by an agent from [[Adopter Study 2026-12]]; the user accepted the order on 2026-12-22 and asked for steps 1–4 to be built (D25). Of step 5, only what [[#5. Later]] says is built, as part of 0.7.0 (D61). The IDs are rows in [[Decision Log]], which also says how each was built.

**Status, 2026-12-23: steps 1–4 are built** as 0.2.3 to 0.5.0, and released. What each step measured is in its section.

## The position

**A memory your agents can trust, because every note about code is tied to the code.** Until now the project led with the guarantee (D5). Adopters lead with the memory and need the guarantee so they can believe it. Both stay. The order in which we explain and build them changes.

## 1. Fix what breaks (0.2.3)

- **P37: bound the stamps file.** Keep only the stamps still needed (the latest per note, about 1% of the largest file); older ones stay in git history. Write `merge=union` for it. Decide in step 2 whether to move to one small file per note, which would end most merge conflicts.
- **P38: hashes that survive Python 3.15.** Leave out the new import field when it is unset. Hashes made on 3.12 don't change. (As built, those made on 3.15 are still recognised too.) Test on every supported Python.
- **P39: small fixes.** Skip `rebind` stamps that change nothing; cache parsed files; no Stop heads-up for a note just edited; `livedocs --version`; accept a note path from the repo root; list what `init` and `new-vault` will write, and never overwrite a hook they didn't write; template examples that don't read as dangling.

## 2. Name and front page (0.3)

- **P40: rename** the tool, package and repository together, with the old command, folder, frontmatter key and git settings still read. Any change to the stamps layout ships here, so adopters migrate once.
- **P41: a new README**: a front page of about 1,100 words, with the detail moved to a guide. Outline below.

## 3. A quieter gate (0.4)

- **P42: config files bind by key,** never whole, unless the note asks for it. A version bump asks nothing.
- **P43: ambiguous names ask to be qualified** when written, instead of binding every match.
- **P44: bind late.** When a commit adds code that an existing note already names, bind it then.
- **P45: one command to reconcile:** ack several notes with one reason each, and stage the two files.
- **P46: pull-request mode.** Ask once when a branch is ready, for projects that squash-merge.

Measure: the share of hand acks where no named symbol changed, 36% in the study.

**Measured (2026-12-23), going back over nine adopters' stamps** (1,704 hand acks, 3,674 note edits):

| | Hand acks | Note edits |
|---|---|---|
| Not asked any more (P42, P43) | 209 (12%) | 99 (3%) |
| Still asked: a named symbol or key changed | 499 (29%) | |
| Still asked: a whole small code file changed (D18's path rule) | 776 (46%) | |

- P42 and P43 remove less than hoped. What is left is mostly the 600-line path rule, which D18 chose for its recall, and gravity-works' whole-file stamps from before 0.2, which `rebind` replaces.
- **The larger saving is P46.** 65% of hand acks (1,149 of 1,764) repeat a note acked earlier the same day.
- Verdicts on six real vaults are the same under 0.2.3 and 0.5.0, and checking them takes as long or less.

## 4. A briefing for a fresh agent (0.5)

- **P47: a `brief` command.** In about 2–3k tokens: the status and its age, what merged since, the newest session log, recent decisions and open questions, notes that changed or can't be trusted, and each key note's size and summary.
- **P48: scaffold what everyone adds:** a Decision Log, a dated status, a reading order, a session protocol, and a warning when `Home.md` grows past what an agent will read.
- **P49: status claims that expire.** A "not built" line can name the symbol whose arrival makes it false.

Measure: calls and tokens before a fresh agent starts work, 18–23 calls and 50–70k tokens in the study.

**Measured (2026-12-23), one run each way on two projects.** The agent was asked to get its bearings, with and without `asbuilt brief`. Tokens are the whole session's:

| | Calls | Tokens | Time |
|---|---|---|---|
| Baesian, without → with | 21 → 13 | 129,331 → 76,156 (−41%) | 114 s → 155 s |
| A private service, without → with | 14 → 10 | 125,861 → 89,626 (−29%) | 84 s → 58 s |

The accounts they gave were about as good. Two runs are a hint, not a result: the time went one way each.

## 5. Later

**0.7.0 has three stages (D61),** each a pull request that waits for the user's architect:

1. `brief` ranks notes by section, fits the room of a hook, and can start every Claude Code session. Merged (D58).
2. **P53: `verify` warns about merged pull requests that a note still calls open.** From git alone, without failing. Merged (D62).
3. Instructions for an audit in the guide, a plain count where `brief` warned about many acks (D63), the docs, and the release. Built, and waits for its review.

What step 5 proposed at first, and what became of it:

- **P50: freshness per claim,** not per note: which code a sentence depends on, and when it was last confirmed. Measured on 2026-12-25: 55% to 86% of the edits that came with a code change left a claim about that code as it was ([[2026-12-25 Adopters on 0.6.1]]). **Deferred (D61):** as a pointer to what an audit should read, the age of a claim said next to nothing about where the faults were ([[Note Audits 2026-12]]).
- **P51: anchors beyond this repo's code:** another repository at a pinned commit, CI configuration, and numbers (the script and the data file they came from). **The CI configuration part, P51a, is deferred (D54):** 5 of 828 acks by hand were about a workflow file.
- **P52: an audit command** that hands an agent a note's claims and the code behind them, for claims that were never true and notes that disagree. **Cut (D61):** a plain second audit found more than the packet did, and needs no code.

## Not proposed

- An LLM judge inside the gate (D13 stands). An audit is run on request, by the guide.
- Tracking decisions. That is Baesian's job; the scaffold only gives them a place.

## README outline (P41, built)

From the README research done for Baesian and hpc-bridge (about forty READMEs; Posting, VHS, uv and tldraw the closest models):

1. Wordmark, one bold line, a row of links.
2. A recording: a code change, the blocked commit, the note edited, the commit passing.
3. Two short paragraphs: memory for agents, and why it stays true.
4. Quick start in one command.
5. How it works, in four steps with one figure.
6. What it catches and what it can't, with the measured numbers.
7. Side paths folded or linked: languages, CI, snapshots, secret scanners, upgrading.

One image that works on light and dark pages (hpc-bridge found that `<picture>` follows the browser, not GitHub's theme). Every claim checked against evidence before it goes in.
