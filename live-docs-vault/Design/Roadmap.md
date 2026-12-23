---
type: design
status: active
authority: specifies
summary: "Proposed roadmap from the adopter study: fix what breaks at scale, rename and rewrite the README, quieten the gate, then build a briefing for fresh agents. Later: per-claim freshness and anchors beyond this repo's code."
created: 2026-12-22
updated: 2026-12-23
reviewed: 2026-12-22
tags: [live-docs, design, roadmap]
---

# Roadmap

Proposed by an agent from [[Adopter Study 2026-12]]; the user accepted the order on 2026-12-22 and asked for steps 1–4 to be built (D25). Step 5 is still a proposal. The IDs are rows in [[Decision Log]], which also says how each was built.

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

Measure: the share of hand acks where no named symbol changed, 36% today.

## 4. A briefing for a fresh agent (0.5)

- **P47: a `brief` command.** In about 2–3k tokens: the status and its age, what merged since, the newest session log, recent decisions and open questions, notes that changed or can't be trusted, and each key note's size and summary.
- **P48: scaffold what everyone adds:** a Decision Log, a dated status, a reading order, a session protocol, and a warning when `Home.md` grows past what an agent will read.
- **P49: status claims that expire.** A "not built" line can name the symbol whose arrival makes it false.

Measure: calls and tokens before a fresh agent starts work, 18–23 calls and 50–70k tokens today.

## 5. Later

- **P50: freshness per claim,** not per note: which code a sentence depends on, and when it was last confirmed.
- **P51: anchors beyond this repo's code:** another repository at a pinned commit, CI configuration, and numbers (the script and the data file they came from).
- **P52: an audit command** that hands an agent a note's claims and the code behind them, for claims that were never true and notes that disagree.

## Not proposed

- An LLM judge inside the gate (D13 stands). P52 is run on request.
- Tracking decisions. That is Baesian's job; the scaffold only gives them a place.

## README outline (P41)

From the README research done for Baesian and hpc-bridge (about forty READMEs; Posting, VHS, uv and tldraw the closest models):

1. Wordmark, one bold line, a row of links.
2. A recording: a code change, the blocked commit, the note edited, the commit passing.
3. Two short paragraphs: memory for agents, and why it stays true.
4. Quick start in one command.
5. How it works, in four steps with one figure.
6. What it catches and what it can't, with the measured numbers.
7. Side paths folded or linked: languages, CI, snapshots, secret scanners, upgrading.

One image that works on light and dark pages (hpc-bridge found that `<picture>` follows the browser, not GitHub's theme). Every claim checked against evidence before it goes in.
