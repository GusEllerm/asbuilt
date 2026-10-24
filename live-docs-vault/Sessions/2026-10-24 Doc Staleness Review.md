---
type: session
status: active
authority: log
summary: "Stale public docs fixed at the user's request (relayed by the ellerm.com session, whose livedocs page links here): the repo is public (D22, superseding D17's 'private'), wrong figures in 1b Run 1 corrected from the artefacts, the README's flag-precision figure attributed to its runs, the calibration pass marked not done, a version line on every results note, and a staleness pass over the rest."
created: 2026-10-24
updated: 2026-10-24
reviewed: 2026-10-24
tags: [live-docs, session]
---

# 2026-10-24 Doc Staleness Review

## Goal

The user asked, through the personal-website session, for out-of-date documentation in this repository to be fixed: ellerm.com's livedocs page links to the README, [[1a Run 1]], [[1b Run 1]] and [[2026-10-23 TypeScript Support]]. Also a standing request: review the docs for staleness generally. None of those paths changed.

## What was done

- **Visibility (D22).** GitHub's event log shows the repository made public on 2026-09-23 at 00:10 UTC by the user, the minute its remote was recorded; it has been public since. The vault said "private" from then on, and D17 (2026-09-24) said "the repo stays private" on the belief that an install had failed for that reason. D22 records that the repository is public and supersedes D17's visibility half (marked there, not rewritten). [[Start Here]] and [[2026-09-24 PyPI Release]] carry a correction.
- **[[1b Run 1]].** Recounted from `results/1b/run*/`. The tables were right; the text was not: 30 hand-written reconciliations (8 updates, 22 acks), not "25"; $0.29–0.52 per task, not "$0.30–0.55"; mechanical acks 44 of 74, not "of 78". Corrected inline with a dated correction line stating the old figures.
- **README.** "~5% of flags" now says which run it comes from: 2.7% (22 of 830) in run 1, 5.1% after run 2's fixes. The TypeScript result is beside it, the call-graph miss figure is attributed, the pre-commit example pins `v0.2.1`, and the editable-install advice carries the caution D20 came from.
- **[[1a Run 1]].** The calibration pass was never done (no user verdicts in `results/1a-run1/verdicts/`); the note now says so, and that it is open for the user.
- **Versions.** Every results note opens with the code it was measured on: run 1 at `1a763de`, run 2 at `ba54e61`, 1b at `f7c1ee3`–`a4bffd5` (all before 0.1.0), TS Run 1 on 0.2.0 development against 0.1.4.
- **Staleness pass:** [[Vault Conventions]] ("code anchors come later" → this vault is not checked against code, though CI runs `verify` on it as an example); [[Implementation Plan]] (marked historical, pointing to [[TypeScript Support]]); [[TypeScript Support]] (0.2.1 additions); [[Start Here]] (0.2.1, this session, open proposals P33–P36); the 2026-10-23 session log says 0.2.1 shipped. Research notes are a month old and were left as they are.

## Decisions

- **User:** D22 records the user's own action (making the repo public), found today. D23: release 0.2.2.
- **Agent:** none proposed.

## Open threads / next steps

- The calibration pass for run 1 (the user's).
- Released 0.2.2 the same session (D23): the coverage hint for files not yet `git add`ed. The docs fixes went to `main` first.
