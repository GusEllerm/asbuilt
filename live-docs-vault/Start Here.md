---
type: index
status: active
authority: describes
summary: "Entry point to this vault: what the project is, where it stands, and what to read first."
created: 2026-09-21
updated: 2026-12-26
reviewed: 2026-12-23
tags: [live-docs, index]
---

# Start Here

## What this project is

**asbuilt** (called livedocs until 0.3; the folder is still `live-docs`) is a command-line tool that ties the notes in a project's vault to the code they name. A commit that changes such code stops until the note is edited or somebody says why it is still right. Agents use the vault as their memory between sessions, and can trust it because of that check. The user guide is `docs/guide.md`; this vault holds the research, the design and the decisions behind it.

This vault is also the long-term memory of the asbuilt project itself. Agents working on it read and write it across sessions.

## Current status

*As of 2026-12-26.*

- **Steps 1–4 of the [[Roadmap]] are built, and released as asbuilt 0.5.0** (2026-12-23, D27). livedocs 0.2.3, the last version under that name, went out the same morning (D26).
- **What 0.5.0 brought:** the stamps file stays small, hashes survive Python 3.15, the name asbuilt (0.6.0 no longer reads the old one), config files bind by key, ambiguous names ask, code that arrives late binds, `asbuilt ack`, `"gate": "branch"`, `asbuilt brief`, claims that expire (*until* and a name), `asbuilt stamp --all`, a new README and guide. How each was built: [[Decision Log#Where the proposals stand (agent summary, 2026-10-23)]].
- **Ten adopters are moved and pushed** (D28 to D32; two of them have no remote). The eleventh, a private service, gets a pull request that its owners merge.
- **asbuilt 0.6.0 is released** (2026-12-25, D51): on PyPI, from the tag `v0.6.0`, which is on `f7c550c`, the merge of stage 8. It is a consolidation of the code by the user's blueprint (D33), in eight stages that the user's architect reviewed. For who works on the code:
  - `workspace.py` has the `Workspace`, the `RecordStore` and the `SnapshotSession`, with one lock per checkout. The engine is `moves`, `planner`, `checker` and `audit`, and `vault.py` knows the vault. `tests/test_architecture.py` holds the layers in place.
  - It reads only what 0.5 and later wrote. **A project from before goes through 0.5.1 first;** the steps are in `docs/guide.md`, and each refusal prints them.
- **0.6.1 is released** (2026-12-25, D52): on PyPI, from the tag `v0.6.1` on `0a3e800`, with the work that came after 0.6.0. `brief` reads `drift.lock` once and knows names with accents in either form, records under two spellings of a name are joined, `signatures` lists what a namespace exports by itself, and CI also tests with the newest `tree-sitter`. See [[2026-12-25 Hardening after 0.6.0]].
- **The user's global tool is 0.7.0** (D65), and `verify` ends in all eleven adopters as it did with 0.6.1. Nine have the brief at the start of a session (D66), all but Baesian and the private service. Ten run 0.7.0 through the global tool; the private service has 0.6.1 in its own environment. Three have commits that aren't pushed, by the user's word. See [[2026-12-25 Adopters on 0.7.0]].
- **0.7.0 is released** (2026-12-25, D64): on PyPI, from the tag `v0.7.0` on `8c764d0`. It was built in three stages, each reviewed by the user's architect (D56 to D63). What it brings:
  - **`brief <words or paths>`** ranks notes by section, and `asbuilt init --brief-hook` gives the brief to each new Claude Code session. On the tasks that were held back, the ranking is 1.7 and 2.1 points below plain BM25, where the gate allowed one; the architect accepted that (D57). See [[2026-12-25 0.7.0, Stage 1]].
  - **`verify`** names merged pull requests that a note still calls open, and never fails because of them (P53). See [[2026-12-25 0.7.0, Stage 2]].
  - **A syntax error** in a file no longer costs a note what it was bound to there. See [[2026-12-25 A file that does not parse]].
  - **The guide says how to audit a note,** and `brief` gives the number of acks without advice (D63). 36 notes that were gated and up to date had about five real faults each ([[Note Audits 2026-12]]): an ack answers for one change, not for the note. See [[2026-12-25 0.7.0, Stage 3]].
  - **Not in it:** the audit packet (P52, cut), the age of single claims (P50) and single keys of YAML (P51a), both deferred (D54, D61).
- **0.8.0 is ready for its last review** (2026-12-26, D67). It is about the moment when a note is written. Stage 1 passed the architect's review and is on `main` (D69). Stage 2, the release, is in a pull request and waits for the architect's Gate 2: it isn't merged, tagged or published. See [[2026-12-26 0.8.0, Stage 1]] and [[2026-12-26 0.8.0, Stage 2]].
  - **Check what you wrote** (P54): `AGENTS.md` asks agents to check each new statement in the notes against the code before they commit.
  - **Check what you left** (P55): with `"untouched": "ask"`, a commit that edits a note and changes code stops once, for the lines that the edit left and that name that code. Off by default.
  - **Why these two:** [[Commit Checks 2026-12]], the architect's trail runs 7 to 9.
- **Open for the user:** [[Decision Log#Open for the user (2026-12-25)]].
- **Known stale notes in adopters:** ten in Baesian, which `verify` names. Its CI doesn't run `verify`.
- **Note for agents:** develop in a worktree or on a branch here; the user's global tool is the PyPI release (D20), so neither reaches other projects' gates. While you work: `uv run pytest -m unit` (seconds), `uv run ruff check src tests eval`, `uv run mypy src`; before you hand over, `uv run pytest -n auto`.
- **Candidate next steps:** a faster check for vaults that name much TypeScript (Baesian's takes 10 to 23 seconds, and the hook allows 11); report drift's gaps upstream (no symbols in `.tsx` with JSX or in `.mjs`, comment-sensitive fingerprints, files over 1 MB, percent-encoded links, file fingerprints blind to lines inside module-level strings); a testbench written by someone else (all so far were built by the user's agents).

*Update this section at the end of every session, and move what is finished to the next one or to a session log.*

## How it got here

- **Research and review are done.** Three critic agents reviewed design v0.1 ([[2026-09-21 Design Review]]); the user then resolved the contested points ([[2026-09-22 Resolving the Review]]).
- **[[Live Docs Design]] is at v0.3.** The product is a **guarantee**: an agent reading a note about code is told if that code is technically out of date. Scope is documentation of code only; Obsidian is the interface, not a dependency.
- **Phase 1 measures whether the guarantee holds** with strict kill criteria ([[Live Docs Design#8. Plan]]). **Testbench: hpc-bridge**, a detached clone at `testbench/hpc-bridge` (gitignored). Its vault was created 249 commits before tip, so the replay window is vault-creation → tip.
- **drift v0.10.1 is installed and smoke-tested** on the clone: it binds notes to Python symbols, flags body edits, ignores whitespace. Details in [[2026-09-22 Resolving the Review]].
- **The repo is `GusEllerm/asbuilt` on GitHub** (`vault-drift` until 2026-12-23; GitHub redirects the old address), **public since 2026-09-23** (D22; the vault called it private until 2026-10-24). The local folder is named `live-docs`.
- **[[Implementation Plan]] v0.2 is written and reviewed.** Order: M1 mentions+symbols → M2 stamp/check → M4 replay harness (the 1a number) → M3 hooks → M5 pre-commit.
- **M1, M2 and M4 are done** (2026-09-23): `livedocs survey | stamp | check | replay | grade` work on the testbench.
- **The first 1a run is graded** — [[1a Run 1]]. Recall passes (4.3% misses); flag precision fails (2.7%; 26% at note level). The hash is a high-recall trigger, not a staleness verdict.
- **D is done and measured** — [[1a Run 2]]: false flags −40%, but member-level *suppression* lost a quarter of the real catches. **Then the user reframed the signal (D13):** a flag is the deterministic fact "note unedited, code it mentions changed"; the committing agent is the judge, at commit. No separate LLM judge ([[Judge]] is optional automation now); precision is overhead, not a kill criterion; recall, per-commit overhead and coverage are what matter.
- **M3 and M5 are done and proven** (2026-09-23): `livedocs affected | coverage | install-hooks`; the read gate, Stop heads-up and bypass log hooks; the pre-commit gate with mechanical auto-ack for provably benign changes. See the session log for the proof.
- **Pending:** the user's calibration pass, `results/1a-run1/user-calibration.md` (7 misses + 25 random flags).
- **D14 (2026-09-23):** the guarantee is a mechanism of the development framework, not the agent: versioned git gate + CI always; Stop heads-up recommended; read gate opt-in; bypass log measurement-only. `livedocs init` sets this up.
- **D15:** "aligned" = stamped against the current code (`update` or `ack --reason`); the gate as built implements it.
- **Constant anchors (P24) done.** A constant binds its file with drift and carries its own member hash; `shapes.md` flags on a value change and stays benign on unrelated edits.
- **Live hook test done:** in headless Claude Code sessions the read gate, Stop heads-up and bypass log all reached (or bypassed) the model as designed; **subagents are covered** by the read gate.
- **Phase 1b run 1 done** — [[1b Run 1]]: six Opus sessions made real changes against the gate; every update and ack was correct and specific, no gaming; two mechanism bugs found and fixed. Overhead is set by how many notes mention a symbol; dated review notes dominate the acks (P25).
- **P25 done (snapshot notes):** dated records bind nothing; on hpc-bridge that removed 44% of bindings and took a rename task from 4 hand acks to 0.
- **Packaging done** (2026-09-23): README, `livedocs verify` for CI, GitHub workflows, pre-commit-framework hook, 0.1.0. Installable with `uv tool install git+https://github.com/GusEllerm/vault-drift`.
- **MIT licence added.** Notes are now stamped by the commit that adds or edits them; `--repo`/`--vault` default sensibly. The whole flow is verified on a fresh empty-vault repo (session log).
- **`livedocs new-vault`** scaffolds an Obsidian vault and wires everything in with one command.
- **On PyPI (2026-09-24):** `uv tool install livedocs`. Releases: bump the version, tag `v*`, push; the `publish` workflow uploads through PyPI trusted publishing. See [[2026-09-24 PyPI Release]].
- **0.1.2 and 0.1.3 (2026-09-28), both from adopters' reports:** Python code is discovered wherever it lives, not only under `src/` (`code_roots` in config pins it); stamp format v2 tags fingerprints and stores members as pairs so secret scanners don't misread stamps, and `init`/`new-vault` write `.gitguardian.yaml`. See [[2026-09-28 Code Discovery and Stamp Format v2]].
- **Hook PATH fix (2026-09-29, released in 0.1.4):** Stop hooks looped in sessions without `livedocs` on PATH. The commands now fall back to the init-time launcher and `~/.local/bin`, and the Stop fallback is a user-facing `systemMessage`. See [[2026-09-29 Hook PATH Fix]]. Existing repos need `livedocs init` re-run after release.
- **Vault housekeeping (2026-10-23):** session logs split one per session; D16 (MIT) and D17 (PyPI) recorded; P8–P25 checked against the code in [[Decision Log#Where the proposals stand (agent summary, 2026-10-23)]]; the design note's banner names the decisions that override v0.3. See [[2026-10-23 Vault Gaps]].
- **TypeScript support, 0.2.0 (2026-10-23):** TS/TSX/JS, Astro and JSON config keys, for the user's Astro website ([[TypeScript Support]], measured in [[TS Run 1]]). On gravity-works the gate asked for 362 hand reconciliations where 0.1.4 asked for 931 (600-line path rule, D18); recall was graded on a 215-item sample. Python resolution is unchanged on hpc-bridge. Seven bugs fixed on the way, three of them already in 0.1.4: the first commit of a new repository was blocked; an image bound by a note crashed the gate; Python member hashes depended on the CPython minor version. Released as 0.2.0 (D19); the global tool now installs from PyPI (D20). See [[2026-10-23 TypeScript Support]].
- **0.2.1 (2026-10-23, D21):** after the website's Phase 0 review, hooks that work under GUI apps such as the Obsidian Git plugin, `ignore_paths`, no binding of vault notes, media or lockfiles by path (P33–P35); and `livedocs signatures` for the Baesian session's API-change gate (P36).
- **0.2.2 (2026-10-24, D23):** `livedocs coverage` names the files to `git add` when a note mentions code that isn't tracked yet, instead of listing those mentions as dangling.
- **Doc staleness review (2026-10-24):** the repo has been public since 2026-09-23 (D22, superseding D17's "private"); corrected figures in [[1b Run 1]]; a version line on every results note. See [[2026-10-24 Doc Staleness Review]].
- **Adopter study, roadmap and name (2026-12-22):** eleven projects use the tool ([[Adopter Study 2026-12]]); the user chose the name asbuilt (D24) and accepted the [[Roadmap]] (D25). See [[2026-12-22 Adopter Study and Roadmap]].
- **Steps 1–4 built (2026-12-23).** See [[2026-12-23 Building the Roadmap]].
- **Every adopter moved to asbuilt, and 0.5.1 (2026-12-23).** See [[2026-12-23 Moving the Rest and 0.5.1]].
- **0.5.1 released (2026-12-24, D34):** fixes for what the moves turned up. It is the version to go through on the way to 0.6.0.
- **Consolidation for 0.6.0 (2026-12-24 and 25, D33 to D50):**
  - Stages 1 to 3, lint and types, the experiments' commands taken out, typed settings and one backend per language: [[2026-12-24 Consolidation, Stages 1 to 3]].
  - Stage 4, one lock and records replaced whole: [[2026-12-24 Consolidation, Stage 4]].
  - Stage 5, the engine, and six older ways in which a real change could pass: [[2026-12-24 Consolidation, Stage 5]].
  - Stage 6, `vault.py` and the places under `memory`: [[2026-12-24 Consolidation, Stage 6]].
  - Stage 7, only what 0.5 and later wrote is read: [[2026-12-24 Consolidation, Stage 7]].
  - Stage 8, the guide and the version: [[2026-12-24 Consolidation, Stage 8]].
- **0.6.0 released, the first work after it merged, and 0.6.1 released from that (2026-12-25, D51 and D52).** See [[2026-12-25 Hardening after 0.6.0]].
- **Seven adopters and the user's machine moved to 0.6.1, in local commits (2026-12-25, D53).** Before that, how much an edit leaves unchecked was measured, and how seldom a workflow file is what an ack is about (D54). See [[2026-12-25 Adopters on 0.6.1]].
- **The upgrade pushed, and the first stage of 0.7.0 built, reviewed and merged (2026-12-25, D55 to D58).** See [[2026-12-25 0.7.0, Stage 1]].
- **Files that don't parse, the plan for 0.7.0 cut to three stages, and 0.7.0 released (2026-12-25, D59 to D64).** See [[2026-12-25 A file that does not parse]], [[2026-12-25 0.7.0, Stage 2]] and [[2026-12-25 0.7.0, Stage 3]].
- **The user's machine moved to 0.7.0, and nine adopters have the brief at the start of a session (2026-12-25, D65 and D66).** See [[2026-12-25 Adopters on 0.7.0]].
- **0.8.0 built in two stages: the first is reviewed and merged, the second prepares the release (2026-12-26, D67 to D69).** See [[2026-12-26 0.8.0, Stage 1]] and [[2026-12-26 0.8.0, Stage 2]].

## Reading order for a fresh agent

**Short path** (enough to act on): the status above, then the newest session log, then [[Roadmap]], then the "Accepted" table in [[Decision Log]]. `docs/guide.md` in the repository says what the tool does today.

**Full path:**
1. This note.
2. [[Vault Conventions]]: how to read and write here.
3. [[Live Docs Design]]: the design the tool grew from (v0.3). Its banner names the decisions that override it.
4. [[Decision Log]]: accepted and proposed decisions.
5. [[2026-09-21 Design Review]]: why v0.2 differs from v0.1.
6. The latest session logs (newest first in the Map below). [[2026-09-23 Runs 1 and 2]] holds most of Phase 1.
7. Research notes, as needed (listed below).

Quick triage without opening every note: `grep -rh --include='*.md' '^summary:' live-docs-vault/`

## Map

- **Design:**
  - [[Live Docs Design]] (v0.3): summary, components, freshness states, what the agent sees, the Phase 1 experiment, open questions, and the deferred backlog.
  - [[Implementation Plan]] (v0.2): the Phase 1 code — package layout, verified drift facts, components, the 1a replay harness, milestones.
  - [[Judge]] (draft): step C — an LLM judge between the hash and the agent, its placement, stamps, prompt, cost and evaluation.
  - [[Roadmap]]: what was fixed, renamed and built from the adopter study, with measurements (P37–P49), and what became 0.7.0.
  - [[TypeScript Support]] (draft v0.1): TS/JS/Astro/JSON parsing, binding rules, member hashes, hash schemes (P26–P32).
- **Results:**
  - [[1a Run 1]]: the first replay run on hpc-bridge — numbers, causes, and the options they leave open.
  - [[1a Run 2]]: the same history with the D fixes — what improved, and the precision/recall trade-off that shapes the judge.
  - [[1b Run 1]]: six agent sessions reconciling notes at the commit gate — honest, substantive, two bugs found.
  - [[TS Run 1]]: TypeScript on gravity-works and scheduler-dojo — gate overhead 0.1.4 vs 0.2.0, graded recall, the path-rule threshold curve.
  - [[Note Audits 2026-12]]: how many faults agents find in notes with and without the gate, and what doesn't point at them.
  - [[Commit Checks 2026-12]]: where wrong statements get into gated notes, and which checks at the commit stop them. Why 0.8.0 is as it is.
- **Reviews:**
  - [[2026-09-21 Design Review]]: three critics, two rounds, and what changed as a result.
  - [[2026-09-22 Implementation Plan Review]]: eleven issues against plan v0.1, most verified on the testbench.
- **Research** (authority `reference`; re-check anything older than a few months):
  - [[Adopter Study 2026-12]]: how eleven projects use livedocs, what it costs them, and what it misses.
  - [[Evidence - Agents and Stale Context]]: why the problem matters, and the corrected Meetless reading.
  - [[Prior Art - Code-Coupled Documentation]]: Fiberplane drift, Swimm, detection research, fingerprinting.
  - [[Prior Art - Agent Memory Systems]]: how agent memory handles staleness today.
  - [[Obsidian Platform Constraints]]: what Obsidian can and can't do here.
- **Decisions:** [[Decision Log]]
- **Sessions** (newest first):
  - [[2026-12-26 0.8.0, Stage 2]]
  - [[2026-12-26 0.8.0, Stage 1]]
  - [[2026-12-25 Adopters on 0.7.0]]
  - [[2026-12-25 0.7.0, Stage 3]]
  - [[2026-12-25 0.7.0, Stage 2]]
  - [[2026-12-25 A file that does not parse]]
  - [[2026-12-25 0.7.0, Stage 1]]
  - [[2026-12-25 Adopters on 0.6.1]]
  - [[2026-12-25 Hardening after 0.6.0]]
  - [[2026-12-24 Consolidation, Stage 8]]
  - [[2026-12-24 Consolidation, Stage 7]]
  - [[2026-12-24 Consolidation, Stage 6]]
  - [[2026-12-24 Consolidation, Stage 5]]
  - [[2026-12-24 Consolidation, Stage 4]]
  - [[2026-12-24 Consolidation, Stages 1 to 3]]
  - [[2026-12-23 Moving the Rest and 0.5.1]]
  - [[2026-12-23 Building the Roadmap]]
  - [[2026-12-22 Adopter Study and Roadmap]]
  - [[2026-10-24 Doc Staleness Review]]
  - [[2026-10-23 TypeScript Support]]
  - [[2026-10-23 Vault Gaps]]
  - [[2026-09-29 Hook PATH Fix]]
  - [[2026-09-28 Code Discovery and Stamp Format v2]]
  - [[2026-09-24 PyPI Release]]
  - [[2026-09-23 Runs 1 and 2]]
  - [[2026-09-22 Resolving the Review]]
  - [[2026-09-21 Research and Design]]
- **Templates:** `Templates/` holds [[Session Log]], [[Research Note]] and [[Decision]].

## Key terms

*Vault*, *anchor*, *fingerprint*, *stamp*, *diff base*, *authority* and *freshness* are defined in [[Live Docs Design#4. Concepts]].
