---
type: session
status: active
authority: log
summary: "Studied the eleven projects that use livedocs, drafted a roadmap from it (P37–P52), surveyed names for a rename, and found the README research behind Baesian's and hpc-bridge's. No code changed."
created: 2026-12-22
updated: 2026-12-22
reviewed: 2026-12-22
tags: [live-docs, session]
---

# 2026-12-22 Adopter Study and Roadmap

## Goal

The user has time for maintenance and asked for three things: a better name, applied everywhere; a better README, using research done in another project; and a roadmap drawn from how the adopting projects really work.

## What was done

- **[[Adopter Study 2026-12]]:** stamps, vaults, histories and transcripts of eleven projects, and answers from five agent sessions.
- **[[Roadmap]]:** a draft in five steps, with a README outline.
- **Names.** About 75 candidates checked on PyPI, npm and Homebrew, and the likelier ones on GitHub. Reasons to rename: "Livedocs" is a company with an AI data notebook, PyPI and npm both list the name, and an agent in one adopter's first session took "livedocs" for Claude Docs. Free on PyPI and npm: `asbuilt`, `moored`, `notebound`, `trueup`, among others. `stilltrue` is free on PyPI only.
- **README research located:** about forty READMEs surveyed for Baesian on 2026-11-06, reused by hpc-bridge (its PR #256).

## Key findings

- A bug: Python member hashes differ between 3.12 and 3.15 (P38).
- One adopter's stamps file is within weeks of GitHub's limit (P37).
- A first pass at classifying acks read the wrong field (`sig`; stamps on disk use `fp`) and overstated "nothing changed". The published figures are from the corrected run.

## Decisions

- **User:** the project needs a new name, applied to the tool and the repository. The name is not chosen.
- **Agent:** P37–P52 proposed.

## Open threads / next steps

- The user: choose the name; accept, change or reject the roadmap's order.
- The private service asked that any change to its stamps file or history go to its owners as a proposal first.

## Notes for the next agent

- This repository is public. Describe private adopters, don't name or quote them.
