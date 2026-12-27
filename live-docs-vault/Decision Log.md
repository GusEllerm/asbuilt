---
type: decision-log
status: active
authority: specifies
summary: "Every project decision, with date, who made it (user or agent), and status (accepted, proposed, contested or superseded)."
created: 2026-09-21
updated: 2026-12-26
reviewed: 2026-10-24
tags: [live-docs, decisions]
---

# Decision Log

**Status meanings:**
- **accepted:** the user decided it, or approved an agent's proposal.
- **proposed:** an agent suggested it and the user hasn't confirmed it. Don't build on it as if it were settled.
- **contested:** reviewers disagree, and the user has to call it.
- **superseded / rejected:** kept for history.

For a decision that needs more than one row, write a note from the [[Decision]] template and link it here.

## Accepted

| ID | Date | Decision | By | Source |
|---|---|---|---|---|
| D1 | 2026-09-21 | Core concept: notes in an Obsidian vault act as long-term live documentation for agent-built software. Notes that depend on code embed a fingerprint of it, checked when read. | user | [[2026-09-21 Research and Design]] |
| D2 | 2026-09-21 | The vault at `live-docs-vault/` in the project directory is this project's long-term, cross-session memory; notes go there. | user | [[2026-09-21 Research and Design]] |
| D3 | 2026-09-21 | The project is a git repo (branch `main`) and the vault is versioned in it. Only per-machine Obsidian UI state is ignored. | user | [[2026-09-21 Research and Design]] |
| D4 | 2026-09-22 | Scope is documentation of code only. Decisions, specs and invariants are a different system. (Resolves C1; the user is open to discussing further.) *(Superseded by D55.)* | user | [[2026-09-22 Resolving the Review]] |
| D5 | 2026-09-22 | The product is a guarantee: an agent reading a note about code is told if that code is technically out of date. Whether notes help agents is secondary. | user | [[2026-09-22 Resolving the Review]] |
| D6 | 2026-09-22 | Markdown in the repo; Obsidian is the interface for those files, not a dependency. (Resolves C3.) | user | [[2026-09-22 Resolving the Review]] |
| D7 | 2026-09-22 | Thresholds are strict rather than lenient: 15 points for Phase 2 investment; 1a kill at >10% misses or <50% precision. (Resolves C4; the 1a numbers are the agent's reading of "more strict".) | user | [[2026-09-22 Resolving the Review]] |
| D8 | 2026-09-22 | The Phase 1 testbench is a clone of one of the user's existing projects plus its Obsidian vault, disconnected from the remote or on a never-pushed branch. | user | [[2026-09-22 Resolving the Review]] |
| D9 | 2026-09-22 | Testbench project: **hpc-bridge** (324 commits, 189 Python files, 70-note vault at `docs/hpc-bridge-vault/` with a `Modules/` folder naming real symbols). Detached clone at `live-docs/testbench/hpc-bridge` (origin removed, gitignored). The user delegated the choice; the agent chose because it was the only project meeting all three criteria. | user (delegated) | [[2026-09-22 Resolving the Review]] |
| D10 | 2026-09-22 | 1a grading split: agent grades everything by rubric; user grades every miss plus 25 calibration flags, 25 more if agreement < 85%. (Accepts P19.) | user | [[2026-09-22 Resolving the Review]] |
| D15 | 2026-09-23 | **"Aligned" means stamped against the current code:** an `update` (note edited, then stamped) or an `ack` with a required reason; provably benign changes are acked mechanically. Text edits are not forced — a forced touch invites cosmetic edits and vaguer notes; an ack with a committed reason is reviewable. (The signature-tightening option was offered and not adopted.) | user | [[2026-09-23 Runs 1 and 2]] |
| D14 | 2026-09-23 | **The guarantee is a mechanism of the development framework, not a capability of the agent.** Tier 0, always: a versioned pre-commit hook (`.githooks/`, activated with `core.hooksPath`) plus the same check in CI; works for any agent or human. Tier 1, recommended: the Claude Code Stop heads-up (non-blocking, note names only), installed in `settings.local.json`; the failed commit's own output is the universal fallback channel. Tier 2, opt-in: the read-time gate. Tier 3, measurement only: the bypass log. The `AGENTS.md` instruction block is convenience, not part of the guarantee. Hook commands resolve `livedocs` on PATH, never an interpreter path. | user | [[2026-09-23 Runs 1 and 2]] |
| D13 | 2026-09-23 | **The signal is deterministic, not a verdict.** A flag means exactly "this note has not been edited and code it mentions has changed". Whether the note still reads correctly is the job of the agent who made the change, at commit (D11), where it has the context. Consequences: no separate LLM judge (the committing agent is the judge; the [[Judge]] note becomes optional automation); precision is an overhead measure, not a kill criterion; what matters is recall, reconciliation overhead per commit, and a coverage signal for claims no anchor can see. Member-level suppression is a knob (−40% overhead, −25% catches); the default is annotation. Supersedes the "then C" half of D12. | user | [[2026-09-23 Runs 1 and 2]] |
| D12 | 2026-09-23 | **1a verdict: D then C.** Fix the tooling noise (member-level fingerprints, comment-insensitive hashing, move detection, attribute resolution, dangling-mention warning, file anchors for config files), re-run 1a, then add an LLM judge between the hash and the agent. (Resolves C5.) | user | [[1a Run 1]] |
| D11 | 2026-09-22 | **Write-time posture: block at commit.** A pre-commit hook compares *staged* blobs; `changed` and `broken` notes in the staged tree must be updated or acked before the commit; `unknown` never blocks. CI runs the same check as the backstop for `--no-verify`, merges and rebases. The Stop hook stays non-blocking (a heads-up). Consequence: every commit's notes are vouched for against that commit's code, so the diff base is always the last commit that touched the stamp. Phase 1a stays list-only; 1b tests block-at-commit directly (update / ack / `--no-verify` behaviour). | user | [[2026-09-22 Resolving the Review]] |
| D16 | 2026-09-23 | **MIT licence.** (Recorded 2026-10-23; the choice is in the session log.) | user | [[2026-09-23 Runs 1 and 2]] |
| D24 | 2026-12-22 | **The tool, package and repository are renamed `asbuilt`** (from as-built drawings: the record of what was really built, for whoever works on it next). Chosen over `moored` and `notebound`. Accepts P40; how the old names keep working is the agent's to design. | user | [[2026-12-22 Adopter Study and Roadmap]] |
| D25 | 2026-12-22 | **[[Roadmap]] accepted in its proposed order, and steps 1–4 (P37–P49) are to be built.** Step 5 (P50–P52) stays proposed. | user | [[2026-12-22 Adopter Study and Roadmap]] |
| D26 | 2026-12-23 | **Release livedocs 0.2.3** to PyPI, the last version under that name, before the repository is renamed. | user | [[2026-12-23 Building the Roadmap]] |
| D27 | 2026-12-23 | **The GitHub repository is renamed `asbuilt`, and asbuilt 0.5.0 is released** to PyPI (0.3 and 0.4 had no release of their own). | user | [[2026-12-23 Building the Roadmap]] |
| D28 | 2026-12-23 | **The user's machine runs asbuilt 0.5.0, and nine adopters are moved on local branches,** not merged or pushed. One private project is left out for now. | user | [[2026-12-23 Building the Roadmap]] |
| D29 | 2026-12-23 | **The nine moves are merged** into the branch checked out in each project, without pushing. | user | [[2026-12-23 Building the Roadmap]] |
| D30 | 2026-12-23 | **The personal website's branch is pushed, with a pull request into its `main`.** Merging it is the user's step. | user | [[2026-12-23 Building the Roadmap]] |
| D31 | 2026-12-23 | **The personal website's move is merged into its `main`,** with the site's other open pull requests after it. | user | [[2026-12-23 Building the Roadmap]] |
| D32 | 2026-12-23 | **Every project moves to asbuilt, and the moved ones are pushed; a 0.5.1 follows once that is stable.** In the private service that means a pull request, which its owners merge. | user | [[2026-12-23 Moving the Rest and 0.5.1]] |
| D33 | 2026-12-24 | **0.5.1 stays a finished local branch,** `fix/0.5.1`, for the user to merge and release, as the version to upgrade through to 0.6.0. **0.6.0 is a consolidation of the code by a blueprint that the user handed over.** Its stages 1 to 3 (lint and types, fewer commands, typed settings and language backends) are to be built as stacked local branches. Nothing is pushed, and nothing after stage 3 is started. | user | [[2026-12-23 Moving the Rest and 0.5.1]] |
| D34 | 2026-12-24 | **0.5.1 is released:** merged into `main` through a pull request, tagged and published once CI is green. **Stage 3 gets the three fixes that the user's architect asked for before it is merged,** and stage 4 waits until they are checked. Stages 1 and 2 passed that review. | user | [[2026-12-24 Consolidation, Stages 1 to 3]] |
| D35 | 2026-12-24 | **Stages 1 to 3 of 0.6.0 are merged into `main`,** in order and with merge commits, after the user's architect passed the fixes to stage 3. Stage 4 waits for the architect's brief. | user | [[2026-12-24 Consolidation, Stages 1 to 3]] |
| D36 | 2026-12-24 | **Stage 4 of 0.6.0 is built by the architect's brief, which the user passed on:** one lock per checkout for whoever writes the records, atomic writes, `Workspace`, `RecordStore` and `SnapshotSession`. It ends with a pull request that waits for review. The version stays 0.5.1 until stage 8. The branches that were merged with stages 1 to 3 are deleted on GitHub. | user | [[2026-12-24 Consolidation, Stage 4]] |
| D37 | 2026-12-24 | **The gate looks before it locks.** A look without the lock can only end in "nothing to do", and it writes nothing. For any other answer, or a `drift.lock` that can't be read, the gate takes the lock and looks again. The agent had asked, the architect answered, and the user passed it on. | user | [[2026-12-24 Consolidation, Stage 4]] |
| D38 | 2026-12-24 | **Stage 4 of 0.6.0 is merged into `main`,** with a merge commit, after the user's architect passed the fixes for the audit. An `ack` that meets git's own index lock doesn't try again: it says what to run. Stage 5 waits for the architect's brief. | user | [[2026-12-24 Consolidation, Stage 4]] |
| D39 | 2026-12-24 | **Stage 5 of 0.6.0 is built by the architect's brief, which the user passed on:** `moves`, `planner`, `checker` and `audit` in place of `check` and `affected`, one disposition for each report, and tests that hold the layers in place. It ends with a pull request that waits for review. The version stays 0.5.1 until stage 8. | user | [[2026-12-24 Consolidation, Stage 5]] |
| D40 | 2026-12-24 | **The merge of stage 5 waits for three must-fixes from the architect's audit, which the user passed on.** Whether code moved goes by the note's own binding and the exact decorator, and by the last commit if the history has neither. Nothing is acked by itself beside code that wasn't compared. The architect checks the fixes before the merge. | user | [[2026-12-24 Consolidation, Stage 5]] |
| D41 | 2026-12-24 | **Stage 5 of 0.6.0 is merged into `main`,** with a merge commit, after the user's architect passed the fixes for the audit. The second commit, with six older ways in which a real change could pass, stays in. Stage 6 waits for the architect's brief. | user | [[2026-12-24 Consolidation, Stage 5]] |
| D42 | 2026-12-24 | **Stage 6 of 0.6.0 is built by the architect's brief, which the user passed on:** `vault.py` for what notes say and which note is which, the five settings under `memory`, and `brief` on top of `audit_vault`. No heading pattern and no token budget becomes a setting. It ends with a pull request that waits for review. The version stays 0.5.1 until stage 8. | user | [[2026-12-24 Consolidation, Stage 6]] |
| D43 | 2026-12-24 | **The merge of stage 6 waits for three must-fixes from the architect's review, which the user passed on:** what counts as a session log also on another branch, `new-vault` refusing places that get in each other's way, and a test that left a process running. What is left for stage 7 stays out of it. The architect checks the fixes before the merge. | user | [[2026-12-24 Consolidation, Stage 6]] |
| D44 | 2026-12-24 | **Stage 6 of 0.6.0 is merged into `main`,** with a merge commit, after the user's architect passed the fixes for the review and Gate C of the blueprint. Stage 7 waits for the architect's brief. | user | [[2026-12-24 Consolidation, Stage 6]] |
| D45 | 2026-12-24 | **Stage 7 of 0.6.0 is built by the architect's brief, which the user passed on:** what livedocs and versions before 0.5 wrote is no longer read, and is refused wherever it is found. 0.5.1 is the one-shot bridge, so there is no `migrate.py`. The `livedocs` command, the `livedocs-gate` hook and `file_anchors` are gone. The section in `AGENTS.md` gets markers, and only the unmarked ones of 0.5.0 and 0.5.1 are upgraded. mypy is strict for everything. It ends with a pull request that waits for the Gate D review. The version stays 0.5.1 until stage 8. | user | [[2026-12-24 Consolidation, Stage 7]] |
| D46 | 2026-12-24 | **The merge of stage 7 waits for three must-fixes from the architect's Gate D review, which the user passed on:** the agent hooks in a sparse checkout, stamps with something else than text for `fp` and `deco`, and `ack` with records that aren't UTF-8. Seven small points go with them. The architect checks the fixes before the merge. | user | [[2026-12-24 Consolidation, Stage 7]] |
| D47 | 2026-12-24 | **Stage 7 of 0.6.0 is merged into `main`,** with a merge commit, after the user's architect passed the fixes for the review and Gate D of the blueprint. Stage 8 (guide, upgrade notes, README and the release of 0.6.0) waits for the architect's brief. | user | [[2026-12-24 Consolidation, Stage 7]] |
| D48 | 2026-12-24 | **Stage 8 of 0.6.0 is built by the architect's brief, which the user passed on:** the guide, the way up from 0.5 and from livedocs, README, changelog, and the version 0.6.0. `src/` stays as it is unless a smoke test finds something that blocks the release. It ends with a pull request that waits for the Gate E review: no merge, no tag `v0.6.0` and nothing on PyPI before that, and no adopter is touched. | user | [[2026-12-24 Consolidation, Stage 8]] |
| D49 | 2026-12-25 | **The first Gate E review of stage 8, which the user passed on:** the four things that stage 8 found in `src/` are fixed in the same pull request, before `v0.6.0` is tagged. What is left from stages 3, 6 and 7 goes on a branch of its own, `post-0.6/hardening`, stacked on it as a draft: `brief`'s second read of `drift.lock`, composed and decomposed names, a warning for places in `memory` that nothing checks, namespaces in `signatures`, and CI with the newest `tree-sitter`. Neither is merged, nothing is tagged or published, and no adopter is touched. | user | [[2026-12-24 Consolidation, Stage 8]] |
| D50 | 2026-12-25 | **Stage 8 passes the architect's Gate E, and the merge waits for the user's word.** First the adopters that still need 0.5.1's `compact` and `rebind` are looked at. Then the pull request is merged with a merge commit, CI on `main` is waited for, and the base of the hardening pull request becomes `main`. `v0.6.0` is tagged only when the user confirms that. **The hardening branch waits for five must-fixes** from the same review, with some small ones; the narrower warning in `brief` is approved. The user passed the review on. | user | [[2026-12-25 Hardening after 0.6.0]] |
| D51 | 2026-12-25 | **0.6.0 is released, and the work after it is on `main`.** The user said to go on with all of it at once: stage 8 is merged, `v0.6.0` is tagged on that merge (`f7c550c`) and so is on PyPI as it passed Gate E, and then the hardening branch is merged (`a582ccc`), after the architect passed `d3f563f`. It is no part of 0.6.0. **The user's global tool and the versions that adopters pin stay as they are for now.** | user | [[2026-12-24 Consolidation, Stage 8]], [[2026-12-25 Hardening after 0.6.0]] |
| D52 | 2026-12-25 | **Release 0.6.1:** the work after 0.6.0 that is already on `main` (`a582ccc`), with nothing else in it. A pull request from `release/0.6.1`, merged with a merge commit, and the tag on that merge when CI on `main` has passed. The user's global tool and the adopters stay as they are until the user says so. | user | [[2026-12-25 Hardening after 0.6.0]] |
| D53 | 2026-12-25 | **The user's machine and seven adopters move to 0.6.1,** in local commits only. For two of them the working branch is merged into the default branch first. Nothing is pushed before the user has seen what is ready, and a project that merges by review gets a branch. | user | [[2026-12-25 Adopters on 0.6.1]] |
| D54 | 2026-12-25 | **P51a is deferred:** the part of P51 that binds single keys of YAML, such as CI configuration. 5 of 828 acks by hand (0.6%) followed a change to a workflow, and `"action_versions": "pass"` covers all but one. **0.7 isn't started** before its plan is reviewed and the user passes on the architect's brief for the first stage. | user | [[2026-12-25 Adopters on 0.6.1]] |
| D55 | 2026-12-25 | asbuilt's gate checks only what the code or its git history can settle. It reads the rest of the vault to brief an agent or gather evidence for an audit, and never records what agents do. (Supersedes D4.) | user | [[2026-12-25 0.7.0, Stage 1]] |
| D56 | 2026-12-25 | **What D53 held back is pushed, and 0.7.0 starts.** It is built in five stages, and each waits for the architect's review. The first is `brief` by section, a brief that fits a hook, and a SessionStart hook that is **opt-in** (`init --brief-hook`). The version stays 0.6.1 until the last stage. | user | [[2026-12-25 0.7.0, Stage 1]] |
| D57 | 2026-12-25 | **Stage 1's four questions are answered.** The ranking passes its gate as it was measured, once three faults of it are fixed, and isn't tuned to the held-back tasks. The session hook's check gets 11 seconds and the hook 20. Dated records stay after all other notes. The section in `AGENTS.md` asks for `asbuilt brief` "unless a session hook already gave it to you", in every project. | user | [[2026-12-25 0.7.0, Stage 1]] |
| D58 | 2026-12-25 | **Stage 1 passes the architect's Gate 1 and is merged** (`54a1b8a`, by a merge commit, `51f824c`). The version stays 0.6.1. Stage 2, and the fix for `ack` where the code doesn't parse, wait for the architect's next brief. | user | [[2026-12-25 0.7.0, Stage 1]] |
| D59 | 2026-12-25 | **The fault with files that don't parse is fixed before Stage 2,** in a small pull request of its own that waits for the architect's review. The rule to hold: a syntax error in a bound file never silently drops or takes over a binding while the note still names it. The version stays 0.6.1. | user | [[2026-12-25 A file that does not parse]] |
| D60 | 2026-12-25 | **That fix passes the architect's review and is merged** (`5b15603`, by a merge commit, `7d66547`). Code that can't be found in a broken Python file still stops the commit, as Stage 5 chose. An ambiguous name that a broken file leaves with one meaning is deferred, because no binding is lost by it. | user | [[2026-12-25 A file that does not parse]] |
| D61 | 2026-12-25 | **0.7.0 has three stages, not five.** Stage 1 is merged (D58). Stage 2 is P53: `verify` warns, from git alone, about merged pull requests that a note calls open. Stage 3 is tested instructions for an audit in `docs/guide.md`, a plain count where `brief` warns about many acks, the docs and the release. **P52 is cut, and P50 is closed as a pointer for audits and deferred out of 0.7.0:** the architect's blind audits showed no clear gain from either ([[2026-12-25 0.7.0, Stage 2]]). | user | [[2026-12-25 0.7.0, Stage 2]] |
| D62 | 2026-12-25 | **Stage 2 passes the architect's Gate 2 and is merged** (`0707547`, by a merge commit, `a566388`). A word such as *open* counts only if it is about the pull request, not anywhere in the same clause, and the three smaller choices stand. Stage 3 prepares the release of 0.7.0. It isn't merged, tagged or published before the architect's Gate 3. | user | [[2026-12-25 0.7.0, Stage 2]] |
| D63 | 2026-12-25 | **The guide says how to audit a note, and that a note which passes the gate can still be wrong.** It says to choose notes by how much depends on them. Neither the age of claims nor the number of acks is offered as a sign of faults, so `brief` gives the number of acks and no advice from it ([[Note Audits 2026-12]]). | user | [[2026-12-25 0.7.0, Stage 3]] |
| D64 | 2026-12-25 | **Stage 3 passes the architect's Gate 3, and asbuilt 0.7.0 is released:** on PyPI, from the tag `v0.7.0` on `8c764d0`, the merge of pull request 15. The user's machine and the adopters stay on 0.6.1 for now. | user | [[2026-12-25 0.7.0, Stage 3]] |
| D65 | 2026-12-25 | **The user's machine moves to 0.7.0, and three adopters take it first:** the new line in `AGENTS.md` and the brief at the start of a session (`init --brief-hook`), and the pin in the one that pins asbuilt in its CI. Two of them are pushed or merged, and the third keeps a local commit. The other eight stay as they are for now, and run 0.7.0 only where their hooks call the global tool. Supersedes D64's last sentence. | user | [[2026-12-25 Adopters on 0.7.0]] |
| D66 | 2026-12-25 | **Six more adopters take 0.7.0's line in `AGENTS.md` and the brief at the start of a session.** Two of them are pushed, two have no remote, and two keep local commits. The guide says how to upgrade past an exact version. Baesian, whose check is too slow for the hook, and the private service stay as they are. | user | [[2026-12-25 Adopters on 0.7.0]] |
| D67 | 2026-12-26 | **0.8.0 is about the moment of writing, in two stages.** Stage 1 is *check what you wrote* (P54), a rule in the section that `init` writes to `AGENTS.md`, for every project, and *check what you left* (P55), which a project turns on with `"untouched": "ask"`. It ends with a pull request that waits for the architect's Gate 1, and the version stays 0.7.0. Stage 2 is the guide, the README, the changelog, a note with the results of the architect's trail runs 7 to 9, and the release. | user | [[2026-12-26 0.8.0, Stage 1]] |
| D68 | 2026-12-26 | **The merge of 0.8.0's Stage 1 waits for three must-fixes from the architect's Gate 1 review, which the user passed on:** lines that are in a note twice and hide what is between, an arriving method that has the lines of others named, and a short name that has a longer one named. Some small points go with them. The other choices of the stage and its known limits are approved. The architect checks the fixes before the merge. | user | [[2026-12-26 0.8.0, Stage 1]] |
| D69 | 2026-12-26 | **Stage 1 of 0.8.0 passes the architect's Gate 1 and is merged** (`4351530`, by a merge commit, `0fcab71`). The version stays 0.7.0 on `main`. Stage 2 prepares the release of 0.8.0. It isn't merged, tagged or published before the architect's Gate 2. | user | [[2026-12-26 0.8.0, Stage 1]] |
| D70 | 2026-12-26 | **Stage 2 passes the architect's Gate 2, and asbuilt 0.8.0 is released:** on PyPI, from the tag `v0.8.0` on `ed79010`, the merge of pull request 18. The user's machine and the adopters stay on what they have until the user says otherwise. | user | [[2026-12-26 0.8.0, Stage 2]] |
| D23 | 2026-10-24 | **Release 0.2.2:** `livedocs coverage` reports mentions that resolve only against files not yet `git add`ed apart from dangling ones, naming the files (from the personal-website session's adoption of 0.2.1). | user | [[2026-10-24 Doc Staleness Review]] |
| D22 | 2026-10-24 | **The repository `GusEllerm/vault-drift` is public.** GitHub's event log shows it made public on 2026-09-23 at 00:10 UTC by the user, the minute its remote was recorded (`51ebc9b`), so D17's "stays private" (2026-09-24) rested on a mistaken premise; the vault had called it private since. Recorded on 2026-10-24 when the ellerm.com page, which links here, found the discrepancy. Supersedes D17's visibility half. | user | [[2026-10-24 Doc Staleness Review]] |
| D21 | 2026-10-23 | **Release 0.2.1:** the Obsidian/GUI hook fixes and path rules (P33–P35) and `livedocs signatures` (P36), whose request the user confirmed in this session. | user | [[2026-10-23 TypeScript Support]] |
| D18 | 2026-10-23 | **P29 accepted with a 600-line limit:** a backtick path to a TS/JS/Astro module binds the whole file if the module has at most 600 lines, otherwise only its default export (`path_anchors` configurable). Chosen from [[TS Run 1]]'s curve: 362 hand reconciliations on gravity-works (931 under 0.1.4), 5 of the 6 sampled anchorable misses flagged. | user | [[2026-10-23 TypeScript Support]] |
| D19 | 2026-10-23 | **Release 0.2.0:** merge `ts-support` into `main`, tag `v0.2.0`, publish to PyPI. P26–P28 and P30–P32 ship as built; their status stays proposed until reviewed. | user | [[2026-10-23 TypeScript Support]] |
| D20 | 2026-10-23 | **The global `livedocs` tool is installed from PyPI**, not as an editable install of the live-docs checkout, so development can't reach other projects' gates. | user | [[2026-10-23 TypeScript Support]] |
| D17 | 2026-09-24 | **Distribute through PyPI; the repo stays private.** *(Visibility superseded by D22: the repo has been public since 2026-09-23. The PyPI half stands.)* Chosen over making the repo public when an agent couldn't install from the private repo. Releases are tag-driven (`v*`) via trusted publishing. (Recorded 2026-10-23.) | user | [[2026-09-24 PyPI Release]] |

## Proposed: design v0.2 (awaiting user review)

These came out of [[2026-09-21 Design Review]]. All three critics agreed on them after round 2.

| ID | Date | Proposal | Design ref |
|---|---|---|---|
| P10 | 2026-09-21 | Phase 1 tests value first: 1a signal quality on replayed history, then 1b agent trials with arms A (no notes), B (notes + CLAUDE.md rule) and C (notes + gate), with kill criteria written down in advance | §8 |
| P11 | 2026-09-21 | Use drift unmodified plus a thin livedocs wrapper; go upstream before forking | §7 |
| P12 | 2026-09-21 | Read-time output delivers was / now code facts pinned to note lines, never "this line is wrong"; ≤1,500 characters; each change once per session | §6.7 |
| P13 | 2026-09-21 | "Code wins" covers only what the system does, never what it should do | §6.2, §6.7 |
| P14 | 2026-09-21 | Four states (`fresh` / `changed` / `broken` / `unknown`), failing closed; any change to an anchored symbol is `changed` | §6.5 |
| P15 | 2026-09-21 | Checks are read-only; stamps are append-only and include the note's hash; the diff base comes from `git log -S<sig> -- drift.lock` | §6.3, §6.4 |
| P16 | 2026-09-21 | Anchors are derived from code mentions (`depends_on` is an optional override); zero anchors means `unknown` | §6.3 |
| P17 | 2026-09-21 | Write-time output is batched into one Stop hook; read-time gate on `Read`; bypasses logged | §6.6 |
| P18 | 2026-09-21 | Retire only `broken` notes or with the user's sign-off; measure gaming before building an LLM judge | §6.8 |
| P8 | 2026-09-21 | The vault lives inside the repo it documents (unchanged from v0.1) | §6.10 |

## Proposed: v0.3 additions (awaiting user review)

| ID | Date | Proposal | Design ref |
|---|---|---|---|
| P19 | 2026-09-22 | 1a grading: an agent grades everything against a rubric; the user grades every miss plus 25 calibration flags (another 25 if agreement < 85%). **Accepted as D10.** | §9 Q2 |
| P20 | 2026-09-22 | Bypass escalation: measure in Phase 1; above 5% of vault reads, close holes in cost order (Bash deny → Grep tagging → MCP gateway) | §6.6 |
| P21 | 2026-09-22 | 1a is primary and tests the guarantee; 1b is secondary and gates Phase 2 investment only | §8 |
| P22 | 2026-09-22 | Replay window is vault-creation → tip (~249 commits), not tip−200. A real edit to a note in history counts as a re-stamp by its author; the check runs against the note as last stamped. | §8 |
| P23 | 2026-09-23 | With a judge present, triggers stay coarse (drift top-level flags) and member hashes only annotate; member-level suppression is a no-judge fallback option. Run 2 showed suppression costs a quarter of real catches. | [[1a Run 2]] |
| P25 | 2026-09-23 | **Snapshot notes are not live documentation.** Dated review/report notes (`Reference/Review 2026-09-03 — …`) mention nearly every symbol and were hand-acked "dated snapshot" in every 1b task. Proposal: a frontmatter flag (`livedocs: snapshot`, or `authority: log`) makes `stamp` bind nothing and `check` report `snapshot` (never `changed`), so they cost no reconciliation. **Implemented 2026-09-23** (`livedocs: snapshot` frontmatter or `snapshot_globs` in config); on hpc-bridge it removed 44% of bindings and took t1 from 4 hand acks to 0. | [[1b Run 1]] |
| P24 | 2026-09-23 | Anchor module constants (drift binds the file; we hash the assignment). The one `unbound-mention` miss in run 2 was a constant. **Implemented 2026-09-23** and proven on `shapes.md`. | [[1a Run 2]] |

## Proposed: TypeScript support (awaiting user review)

From [[TypeScript Support]], built on 2026-10-23 for the personal-website request; measured in [[TS Run 1]].

| ID | Date | Proposal | Ref |
|---|---|---|---|
| P26 | 2026-10-23 | **Parse TS/JS/Astro with tree-sitter**, a hard dependency (`tree-sitter`, `tree-sitter-typescript`, about 4 MB of wheels), imported only when a repository has such files. Retires the README's "stdlib only" line. Alternatives: a hand-written scanner (JSX text, regex literals and ASI make a false *benign* likely, which silently breaks the guarantee); the project's own `node`/`tsc` (not present in the gate's index snapshot or every CI). | [[TypeScript Support#2. What is built]] |
| P27 | 2026-10-23 | **drift fingerprints where it can, the file is bound elsewhere.** `.ts`/`.js` top-level symbols bind at drift's symbol granularity; JSX files, `.mjs` and similar, Astro, `default`, keys and closures bind the file and carry member hashes (P24's pattern). Stamp falls back to the file when drift refuses a symbol; a symbol drift loses but livedocs still parses is a change, not `broken`. | §2 |
| P28 | 2026-10-23 | **Mixed repositories resolve in the note's language first** (its module's, else at least ¾ of its unambiguous mentions), falling back to both. scheduler-dojo: 61 → 23 Python mentions picking up TS candidates. | §2 |
| P29 | 2026-10-23 | **Accepted as D18 (with a 600-line limit).** A path to a TS/JS/Astro module binds the whole file if it has at most N lines, otherwise only its default export (`path_anchors`: a line limit, `"file"`, or `"default-export"`). *Revised the same day:* the first version (default export only, never the whole file) cut gate overhead on gravity-works by 77% but its graded 1a miss rate was about 20%, above D7's 10%. Under the revised rule 11 of the 12 sampled misses are flagged (all 6 anchorable), 10 of them through whole-file anchors on named modules of 620 lines or fewer, while half of 0.1's overhead came from one 1,600-line hub ([[TS Run 1]]). `.py` paths still bind nothing. **Changes behaviour for existing TS vaults** (upgrade with `livedocs rebind`). | §2, README |
| P30 | 2026-10-23 | **JSON config key anchors**: known config files and `.jsonc` only; the value's hash per key path. | §2 |
| P31 | 2026-10-23 | **Stamping drops a note's orphaned bindings; `livedocs rebind`** re-acks every unedited note under the current rules (the upgrade path for P29). | §2 |
| P33 | 2026-10-23 | **A path never binds another vault note, media, fonts, archives or lockfiles**; Markdown outside the vault still binds (in a plugin it is the product: hpc-bridge's skills and commands). From the personal-website Phase 0 review; Python repos unchanged (hpc-bridge: same 1,669 binding mentions). | [[2026-10-23 TypeScript Support]] |
| P34 | 2026-10-23 | **`ignore_paths` config** (globs): nothing in them is indexed or bound, checks skip existing bindings to them, and a commit touching only such paths passes the gate untouched (site content committed from Obsidian). | [[2026-10-23 TypeScript Support]] |
| P35 | 2026-10-23 | **The gate runs nothing for a commit that touches no note and no bound file, and blocks with a clear message when drift is genuinely missing** (before, a missing drift silently stamped notes unbound). Hooks find `livedocs` and `drift` under a GUI app's minimal PATH via the clone's git config (`livedocs.launcher`, `livedocs.drift`, recorded by `init`) and the usual install directories. | [[2026-10-23 TypeScript Support]] |
| P36 | 2026-10-23 | **`livedocs signatures`**: the exported API a commit changes, adds or removes (staged or `--rev`), as JSON, for gates that treat API changes as decisions. Built at the Baesian session's request, which relayed the user's approval (Baesian's D56; not confirmed in this session). Adjacent to livedocs' scope (it reuses the parsers, not the notes). | [[2026-10-23 TypeScript Support]] |
| P32 | 2026-10-23 | **Member hashes carry their scheme** (`py2:`, `ts1:`, `json1:`; bare = 0.1 Python), each compared with the function that made it. `py2` is stable across CPython minors (0.1's was not: CI on 3.12 failed stamps made on 3.13). *(Not on 3.15 until 0.2.3: P38.)* The TS grammar is pinned exactly; upgrading it is a new scheme. | §2 |

## Roadmap (P37–P49 accepted as D25, built; P50 and P51a deferred, P52 cut, P53 to P55 accepted)

From [[Adopter Study 2026-12]]; the case for each is in [[Roadmap]], and how each was built is [[#Where the proposals stand (agent summary, 2026-10-23)|below]].

| ID | Date | Proposal | Ref |
|---|---|---|---|
| P37 | 2026-12-22 | Bound `stamps.jsonl`: keep only the stamps still needed; `merge=union` | [[Roadmap]] §1 |
| P38 | 2026-12-22 | Member hashes that survive Python 3.15 (corrects P32's "stable across CPython minors") | [[Roadmap]] §1 |
| P39 | 2026-12-22 | Small fixes: no-op `rebind`, parse cache, Stop heads-up, `--version`, note paths, no overwriting of hooks | [[Roadmap]] §1 |
| P40 | 2026-12-22 | Rename the tool, package and repository together, still reading the old names. (The name is the user's: D24.) | [[Roadmap]] §2 |
| P41 | 2026-12-22 | A new README: a short front page, with the detail in a guide | [[Roadmap]] §2 |
| P42 | 2026-12-22 | Config files bind by key, never whole by default | [[Roadmap]] §3 |
| P43 | 2026-12-22 | Ambiguous names ask to be qualified | [[Roadmap]] §3 |
| P44 | 2026-12-22 | Bind a note's mention when the code it names arrives | [[Roadmap]] §3 |
| P45 | 2026-12-22 | One command to reconcile several notes and stage the files | [[Roadmap]] §3 |
| P46 | 2026-12-22 | Pull-request mode: ask once per branch | [[Roadmap]] §3 |
| P47 | 2026-12-22 | A `brief` command for a fresh agent | [[Roadmap]] §4 |
| P48 | 2026-12-22 | Scaffold what every adopter adds by hand (Decision Log, dated status, reading order, session protocol) | [[Roadmap]] §4 |
| P49 | 2026-12-22 | Status claims that expire when a named symbol arrives | [[Roadmap]] §4 |
| P50 | 2026-12-22 | Freshness per claim. *(Closed as a pointer for audits, and deferred out of 0.7.0: D61)* | [[Roadmap]] §5 |
| P51 | 2026-12-22 | Anchors beyond this repo's code: other repositories, CI configuration, numbers from a script and its data. *(P51a, CI configuration, is deferred: D54)* | [[Roadmap]] §5 |
| P52 | 2026-12-22 | An audit command for claims that were never true and notes that disagree. *(Cut: D61)* | [[Roadmap]] §5 |
| P53 | 2026-12-25 | `verify` warns about merged pull requests that a note still calls open, from git alone and without failing. *(Accepted: D61)* | [[Roadmap]] §5 |
| P54 | 2026-12-26 | Check what you wrote: `AGENTS.md` asks for a look at the staged diff of the notes, each new statement against the code, before a commit that changes both. *(Accepted: D67)* | [[2026-12-26 0.8.0, Stage 1]], [[Commit Checks 2026-12]] |
| P55 | 2026-12-26 | Check what you left: a commit that edits a note and changes code stops once, for the lines that the edit left and that name that code. Off unless a project asks for it. *(Accepted: D67)* | [[2026-12-26 0.8.0, Stage 1]], [[Commit Checks 2026-12]] |

## Where the proposals stand (agent summary, 2026-10-23)

Agent-written, checked against the code at 0.1.4. **Nothing here changes a proposal's status**; the user accepts or rejects each one. "Overlaps" names accepted decisions that already settle part of it.

| ID | In the code | Overlaps |
|---|---|---|
| P8 | Yes: the vault lives in the repo it documents. | — |
| P10 | 1a ran twice; 1b ran in D13's form (the commit gate, one arm), not arms A/B/C. | D13 |
| P11 | Yes: drift unmodified, livedocs wraps it. | — |
| P12 | Partly: was/now pinned to note lines, capped at 1,500 characters (`render.py`). No once-per-session dedupe. | — |
| P13 | Yes: the report's rule line says the code decides what the system does. | — |
| P14 | Yes, plus a fifth state, `snapshot` (P25). | — |
| P15 | Yes: checks are read-only, stamps append-only with the note hash, diff base from `git log -S` on `drift.lock` (`gitx.py`). | — |
| P16 | Partly: anchors come from mentions. `depends_on` enters the note hash but doesn't add or override anchors. | — |
| P17 | Yes, as tiers: Stop heads-up recommended; read gate and bypass log opt-in. | D11, D14 |
| P18 | Retire isn't built. Gaming was measured in [[1b Run 1]] (none seen). | D13 (no separate judge) |
| P19 | Accepted as D10. | D10 |
| P20 | Not built; the bypass log is measurement only. | D14 |
| P21 | 1a ran first and was primary; its metrics are now recall, overhead and coverage. | D13 |
| P22 | Yes (`replay.py`). | — |
| P23 | Annotation is the default and suppression a flag; there is no judge. | D13 |
| P24 | Yes. | — |
| P25 | Yes. | — |
| P26–P32 | Built in 0.2.0 (branch `ts-support`). | — |
| P37 | Built for 0.2.3. One stamp per note; the time in the stamp, not its place in the file, decides which is newest, so a union merge can't bring an old one back. `livedocs compact` trims an existing file: 52.4 MB to 0.4 MB and 24.0 MB to 0.7 MB on copies of two adopters, with no existing note's state changed and 0.2.2 still able to read it. The merge rule sits in `<vault>/.livedocs/.gitattributes`. | D25 |
| P38 | Built for 0.2.3, and better than proposed: hashes made on 3.15 by 0.2.0–0.2.2 are still recognised, so nothing needs re-stamping. 1,268 symbols from six projects hash alike on 3.12–3.15; CI runs all four. | D25 |
| P39 | Built for 0.2.3, all of it. Also found and fixed: renaming a file that a note names passed the gate; `verify` passed when drift was missing; stamps of deleted and renamed notes were kept for ever. | D25 |
| P40 | Built for 0.3.0. The package, command, folders (`.asbuilt/`), frontmatter key, git settings and environment variables are `asbuilt`; every old name is still read, the `livedocs` command stays, and `init` moves a project over. The repository on GitHub is not renamed yet: that is the user's to do. | D24, D25 |
| P41 | Built for 0.5.0: a 1,000-word front page with a recording and one figure, and `docs/guide.md`. Both quick starts were run as written from a built package. The front page corrects a claim the old one made: "22 of 23" is run 1, which flagged more than the shipped gate; the rules that ship are run 2's (26 of 32). | D25 |
| P42 | Built for 0.4.0. JSON and TOML files bind by key; the bare path says only that the file exists; `path#*` asks about every change, for any file. | D25 |
| P43 | Built for 0.4.0. A name that several files define binds none of them, and the commit says what to write. A note's own module, the files it names and what it was bound to before settle most of them first. | D25 |
| P44 | Built for 0.4.0. The commit that adds the code binds the notes that already name it and says so. `verify` lists what a merge brought together, and `ack` binds it. | D25 |
| P45 | Built for 0.4.0: `asbuilt ack <note> … -m "<why>"`, any number of groups; the records are staged. Without notes it settles what can't matter and lists the rest. | D25 |
| P46 | Built for 0.4.0 as a setting, `"gate": "branch"`. The default is still every commit: see [[#Open for the user (2026-12-25)]]. | D25 |
| P47 | Built for 0.5.0: `asbuilt brief`, 1,150–2,000 tokens on five vaults; `asbuilt brief <words or paths>` for a task. | D25 |
| P48 | Built for 0.5.0 in `new-vault`: Decision Log, dated status, reading order, session protocol. `brief` warns when the home note passes 2,000 words. | D25 |
| P49 | Built for 0.5.0: "no export yet, until `run_export()`" is asked about by the commit that adds the name. Only the word *until* followed by a name does this. | D25 |

## Agent decisions while building 0.2.3–0.5.0 (2026-12-22 and 23)

Made by agents under D25, within the roadmap. The user can overrule any of them.

| Topic | What was decided, and why |
|---|---|
| Stamps stay in one file | Not one file per note, which P37 left open. Each stamp is followed by a blank line, which lets git merge neighbouring notes without a conflict; GitHub's merge button ignores `merge=union` ([discussion 9288](https://github.com/orgs/community/discussions/9288)). |
| After a merge | A note can have several stamps. The ones that fit `drift.lock` speak for it, together; a real change on one branch stays a change. |
| *was* comes from checked commits | The commit used as "what it was" must have the code whose fingerprint the stamp holds. After a squash or in a shallow clone the first candidate often doesn't, and a real change read as none. |
| `verify` passes what can't matter | A comment-only change no longer fails CI; the next commit records it. Exit 2 means "could not check". |
| A name keeps the meaning it was bound with | An ack or a comment-only commit never drops or moves a binding because a rule changed or another file now has the name. Since the review, neither does editing the note: a method doesn't become the function that turned up later, and when a name is in two files an edit doesn't pick the one that stood still. An edit moves a name only by naming the other file in the same paragraph or the title, and the commit says that it did. `rebind` is where new rules and settings take effect. |
| One of two copies removed is no move | A mention follows code that moved only when the place it left no longer has it. Deleting one of two copies used to read as a move to the other. |
| A note put together by a merge | When git combines two branches' edits, no stamp has that text. Each name keeps what either branch checked it against, `verify` names the note without failing, and `asbuilt ack` stamps it. To tell such stamps from a file's old history, stamps are now format 3. |
| `ack` settles conflicts in the records | With conflict markers in `drift.lock` or `stamps.jsonl`, it keeps the records of both sides and lists the notes that need a look. Settling them by hand for one side is how most of the 13 unchecked notes came about. |
| A sparse checkout can't make stamps | Code that isn't checked out would be recorded as gone, so `stamp`, `stamp --all` and `rebind` refuse. Commits and `ack` work: they read the commit, not the folder. |
| `rebind` vouches for nothing | A note whose code changed since its stamp is listed, not re-stamped. |
| `stamp --all` vouches for nothing | It binds the notes that were there before asbuilt and records that nobody checked them; `brief` says so. Found on 2026-12-23: a vault committed before `init` was never bound, and `verify` passed on it. |
| Plain words don't bind late | `result` in an old note doesn't bind when some later commit defines a `result`. Names with a dot, an underscore, a capital or brackets do. |
| Every definition counts | A Python name defined more than once (overloads, `if`/`else`) hashes all of them: scheme `py3:`. Older stamps hashed only the first. They stay good until one of the definitions changes, but can miss a second definition that a merge brings; `rebind` replaces them, except in notes that wait for a reader. |
| Plain words don't move late either (0.5.1) | `rebind` leaves any name with the one file it is bound to, as long as that code is there, by the same rule as a commit. It binds an unbound plain word only to code that was there when the note was last committed. A rule that also took back the ties 0.5.0 had made wrongly was tried in three forms, and a rule of its own for keeping ties in three more. Each took a right tie away somewhere: git's history doesn't say whether a tie to newer code is a mistake, or an ack that followed the code. Those ties are put right once, by hand. |
| Other versions of an action pass only by a setting (0.5.1) | `"action_versions": "pass"`, off by default. Reading from a note's words whether it speaks of versions was tried three times, and ordinary sentences got through each time. The project's owner can know that its notes don't; a rule can't. |
| "Until the `x`" is no claim | Only *until* directly followed by the name is. With an article it is as often plain prose about the thing. |
| 0.2.3 doesn't get the last fixes | What the three reviews of 23 December found is fixed in 0.5.0 only. 0.2.2 has the same faults, and 0.2.3 is there so that adopters can move from it. |
| Paths that start with a dot bind | `.github/workflows/ci.yml` in a note was ignored. At most about 52 more questions over about 2,300 commits in nine adopters. |
| A blocked commit writes nothing | The commit that passes makes the stamps. |
| Acks are counted | A note acked five times or more since its last edit is named in `brief`: its general claims may have worn away one ack at a time. *(Since 0.7.0 only the number: audits found no clear sign of that, D63.)* |
| `init` refuses a vault that isn't there | A typing mistake in `--vault` made an empty vault, pointed the settings at it and so switched the gate off. |
| Hook managers keep their hooks | `init` recognises husky, pre-commit and lefthook, and names the file that each reads. It doesn't edit that file. |
| Machine paths stay out of git | `init` git-ignores `.claude/settings.local.json`, which holds the path of the user's home. |

## Open for the user (2026-12-25)

1. **Whether the three adopters with commits that are only on this machine push them,** and when the private service moves its pin to 0.7.0 ([[2026-12-25 Adopters on 0.7.0]]).
2. **Should `"gate": "branch"` be the default,** or recommended for projects that merge through pull requests? 65% of hand acks repeat a note acked the same day. The agent kept every commit as the default, because without a required CI job the branch mode checks nothing.
3. **Should this vault be gated by its own tool?** It isn't stamped today.
4. **Accept, change or reject** P8–P28 and P30–P36 (built, never formally accepted), and P51 but for P51a (deferred, D54).
5. The run-1 calibration pass, `results/1a-run1/user-calibration.md`.

## Contested: resolved

| ID | Question | Resolution |
|---|---|---|
| C5 | 1a verdict: recall passed, flag precision failed. Stop / redefine / judge / fix-and-rerun? | D then C (D12, 2026-09-23). |

| ID | Question | Resolution |
|---|---|---|
| C1 | Keep `specifies` notes? | Cut (D4). |
| C2 | Phase 1 size | 3 arms; arm D and invariant tasks cut with C1 (D4). |
| C3 | Obsidian's role | Interface, not dependency (D6). |
| C4 | Continue threshold | Strict: 15 points (D7). |

## Superseded proposals (v0.1)

| ID | Proposal | Status |
|---|---|---|
| P1 | Four authority kinds, with mismatches resolved by authority | superseded: only `describes` is hashed in Phase 1; `specifies` is contested (C1) |
| P2 | `depends_on` declared by hand; fingerprints in `.livedocs/lock.toml` | superseded by P15, P16 |
| P3 | Two-stage check with sig/impl hashes and early cutoff | superseded by P11, P14 (early cutoff made reads write; sig/impl split deferred) |
| P4 | Record `verified_at` for diffs | superseded by P15 (a commit can't record its own SHA) |
| P5 | Write-time hook per edit; read-time as safety net; CI backstop | superseded by P17 (CI deferred) |
| P6 | Graded policy with a "code wins" banner | superseded by P12, P13 (evidence misread) |
| P7 | Update / ack / retire with an LLM judge for stale acks | superseded by P18 |
| P9 | Spike by wrapping drift | refined into P11 |
