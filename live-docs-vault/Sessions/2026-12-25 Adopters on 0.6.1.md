---
type: session
status: active
authority: log
summary: "0.6.1 is on PyPI. The user's machine and the seven adopters that were named for it moved to 0.6.1, in local commits that nobody has pushed (D53). Before that, three measurements: 0.6.1 on clones, how often a workflow file is what an ack is about (P51a deferred, D54), and how many claims an edit leaves as they were."
created: 2026-12-25
updated: 2026-12-25
reviewed: 2026-12-25
tags: [live-docs, session]
---

# 2026-12-25 Adopters on 0.6.1

Follows [[2026-12-25 Hardening after 0.6.0]].

## Goal

By the brief of the user's architect, which the user passed on: measure three things without touching a project, then bring the user's global tool and seven adopters to 0.6.1. Everything stays in local commits. Then stop before 0.7.

## The release

0.6.1 is on PyPI, from the tag `v0.6.1` on `0a3e800`, the merge of `release/0.6.1`.

## Measured first, on clones

**0.6.1 against 0.6.0 and 0.5.1,** on ten branches of the seven projects: `verify`, `coverage` and `brief` say the same. None of the projects has a path with letters outside ASCII, or a TypeScript namespace, so what 0.6.1 added has nothing to do there yet.

**How often is a workflow file what an ack is about?** This decides on P51a, anchors for single keys in YAML.

- 828 acks were made by hand in the seven projects. 5 of them (0.6%) followed a change to a workflow file, and none followed another YAML file.
- `"action_versions": "pass"` covers 4 of the 5. P51a would have saved one ack, 0.1%.
- Of 13 recorded changes to YAML that a note names, 8 ended in an edit of the note. So those questions were mostly worth asking.

**How much does an edit leave as it was?** This is about P50. The gate stamps a whole note when it is edited. Counted are commits that changed code and edited a note that names it, and then the claims about that code. A claim is a paragraph, a list item or a table row that names code.

| | Edits that left at least one such claim as it was | Claims at the tip that are older than their code |
|---|---|---|
| hpc-bridge, without the gate | 86% | 42% |
| A gated adopter, Python | 55% | 27% |
| A gated adopter, TypeScript | 82% | 50% |

- **In the two gated ones, `verify` calls the notes with these claims up to date** for all of the older claims in the first, and for more than half in the second.
- Older doesn't mean wrong. Nobody has checked how many of them are.

## The upgrade (D53)

- **`verify` ends in all seven as it did before.** One has ten notes that are out of date with either version, as was known.
- **Four were the guide's steps and nothing else:** the tool, `asbuilt init`, a commit. It changed the section in `AGENTS.md` and git-ignored settings. In a fifth, a hook and a skill of the project's own still called `livedocs`.
- **Two had an older default branch.** For both, the newer working branch was merged into it first. One had conflicts, which the user decided, and needed 0.5.1's three commands before that.
- **Two pin the version.** The pin, and the notes that name it, changed in the same commit as the tool. In the one with asbuilt in CI, `"action_versions"` is now `"pass"`.
- **One has a rule of its own against `asbuilt init`,** so it was left out there. Its own steps were followed instead, on a branch, because its changes need a review.

**Nothing is pushed.** That is the user's to say, project by project.

## Key findings

What the clones didn't show, because only asbuilt's own commands had been run on them:

- **0.6 has no `livedocs` command any more, and the Stop hook of older projects calls it.** It is in `.claude/settings.local.json`, which git ignores, so no diff shows it. `asbuilt init` puts it right. Until then each session ends with a message that says to install `livedocs`, which would be the old version. **Upgrading the global tool does this to every project on the machine,** also to those that nobody meant to touch: four more adopters here have it now. Their commit gate works, and `verify` says the same as with 0.5.0.
- **A project's own script imported asbuilt's internals,** and two of them had moved in 0.6.0. Only that project's own checks found it.
- **The section that `init` writes isn't as Prettier wants it.** Prettier asks for a blank line below `<!-- >>> asbuilt >>> -->`, and the next `init` takes it out again. A project that checks its formatting in CI fails there. What works for now: `<!-- prettier-ignore-start -->` above the section and `<!-- prettier-ignore-end -->` below it, outside of asbuilt's two lines.

## Decisions

The user's: D53 and D54 in [[Decision Log]].

## Open threads / next steps

- **The pushes,** and what the four other adopters need: `asbuilt init` and a commit in each.
- **0.7 isn't started.** The user has a briefing for it. Its plan is reviewed first, and then the architect's brief for the first stage is waited for.
- Agent proposals for a next small release, not decided: a blank line below the first of the two lines in `AGENTS.md`, and a sentence on the Stop hook in the guide's "From 0.5".

## Notes for the next agent

- After an upgrade, run each project's own checks, and not only `asbuilt verify`. Formatting, a script and a hook were what broke, and `verify` said nothing about any of them.
- Before the global tool changes, look for every project on the machine that uses it, not only for those that are to be upgraded.
- This repository's own `.venv` may be first on `PATH`, with an older asbuilt. `asbuilt --version` then says nothing about the global tool.
