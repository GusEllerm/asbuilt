---
type: results
status: active
authority: log
summary: "TypeScript support measured on gravity-works and scheduler-dojo: the first path rule cut gate work 77% but missed ~20% of note-invalidating changes; the revised rule recovers the sampled misses at −42% work (540 vs 931 hand reconciliations); the line limit is the user's call. Python unchanged; Astro checked on 374 real files."
created: 2026-10-23
updated: 2026-10-23
reviewed: 2026-10-23
tags: [live-docs, results, typescript]
---

# TS Run 1

> **Measured with:** livedocs 0.2.0 as developed on branch `ts-support` (the first path rule, then the revised rule at a 1,000-line limit; the 600-line figures that 0.2.0 shipped with are re-scored from those runs, not run directly), against 0.1.4 (`a9f2e4a`) with the same harness patch. 0.2.1 changed what a path binds for non-code files (P33), which these TypeScript numbers don't exercise.
> **Provenance:** replays run by the agent on 2026-10-23 on detached clones in `testbench/` (gitignored) with livedocs 0.2.0 (branch `ts-support`) and, for the baseline, 0.1.4 (`a9f2e4a`) with the same harness patch. Artefacts: `results/gw-gate-base`, `gw-gate-new`, `gw-1a`, `sd-gate-base`, `sd-gate-new` (rows compressed). Design: [[TypeScript Support]].

## 1. Method

- **Testbenches:** gravity-works (TypeScript only: 277 `.ts` files and some `.mjs`, **no `.tsx`/`.jsx`/`.astro`**; 40 live notes and about 200 snapshot notes; 338 first-parent commits from the vault's creation `eb9fc1f`, 2026-10-03, to 2026-10-16) and scheduler-dojo (Python simulator plus a TS front end; 78 commits from `59c72f8`, 2026-09-24). Both used livedocs 0.1.x for real, so their own `stamps.jsonl` records what the 0.1 gate cost.
- **Gate simulation (new, `replay --gate`):** at every commit, every unedited note left `changed`/`broken` is re-stamped as an ack, mechanically when provably benign, otherwise as a simulated hand ack. Each commit's hand acks are what the gate would have demanded of the committing agent. Run with 0.1.4 and 0.2.0 on the same history.
- **1a run (as runs 1 and 2):** flags persist until the author edits the note; graded for recall (§4).
- **Harness fix:** the replay no longer inherits a repository's own `drift.lock` and stamps at its first commit (both testbenches have them).

## 2. Overhead at the gate

**gravity-works**

| | 0.1.4 | 0.2.0, first P29 (default export only) | 0.2.0, revised P29 (≤ 1,000 lines whole) |
|---|---|---|---|
| Hand reconciliations demanded | **931** | **210** (−77%) | **540** (−42%) |
| Acked mechanically (unseen) | 0 | 113 | 76 |
| Commits blocked | 143 of 338 (42%) | 89 (26%) | 114 (34%) |
| Notes per blocked commit (mean / max) | 6.5 / 18 | 2.4 / 18 | 4.7 / 21 |
| Finding kinds behind hand acks | file 931 | body 147, file 80, signature 14, other 11 | file 463, body 147, signature 14, other 16 |

The first P29 failed recall (§4); the revised rule recovers it at a price. **Why the price is higher than the estimate:** the line limit applies when a note is stamped, and `src/boot.ts` (1,596 lines today) was under 1,000 lines for much of this history, so it still produced 190 of the 591 whole-file findings. Hubs start small. Re-scoring every finding and every sampled miss by each file's size at that commit (the reconstruction gives 528 at 1,000 lines against 540 measured):

| Line limit | Hand reconciliations | Sampled anchorable misses flagged (of 6) | All sampled misses flagged (of 12) |
|---|---|---|---|
| default export only | 210 | 0 | 1 |
| 300 | 313 | 3 | 7 |
| 500 | 341 | 4 | 9 |
| 600 | 362 | 5 | 10 |
| 800 | 468 | 6 | 11 |
| 1,000 | 540 (measured) | 6 | 11 |
| every file (0.1.4) | 931 | — | — |

The user chose 600 lines (D18). Six anchorable misses are thin evidence for any one number; the limit is configurable (`path_anchors`).

- **The simulation reproduces the real history:** gravity-works' agents hand-acked 766 times under 0.1, with zero mechanical acks (931 simulated, and the gap is notes the agents updated instead of acking). Every 0.1 binding there was a whole-file anchor, which can never be proven benign.
- Of 0.2's 210, 130 involve TypeScript symbols. The 80 `file` findings are whole-file anchors on non-code files (JSON data, CSS), which still bind by path.

**scheduler-dojo**

| | 0.1.4 | 0.2.0 |
|---|---|---|
| Hand reconciliations demanded | 90 | 84 (first P29) / 92 (revised) |
| — from Python code | 71 | 71 / 71 |
| — from TypeScript | 14 | 7 / 16 |
| Acked mechanically | 76 | 132 / 121 |
| Commits blocked | 24 of 78 | 23 / 25 |

The real history has 178 hand acks and 29 mechanical: agents acked many benign changes by hand (58 of the 178 reasons say "unchanged", "benign" or "re-read") and re-stamped under Python 3.12 because member hashes depended on the CPython minor (fixed: P32).

## 3. Binding and coverage

| | gravity-works 0.1.4 → 0.2.0 | scheduler-dojo |
|---|---|---|
| Mentions that bind (live notes) | 778 → 2,250 | 757 → 890 |
| Mentions bound to a whole `.ts` file with no member hash | 707 → 0 | 60 → 0 (1 left in a note edited since its stamp, re-bound by its next commit) |
| Coverage (`livedocs coverage`, live notes) | 19% → 51% (module notes 40–77%) | 47% → 55% |
| `drift.lock` bindings after `rebind` | 505 → 1,714 | 468 → 635 |

- **Python unchanged** (hpc-bridge, 61 live notes): 0 changed resolutions, the same 1,669 binding mentions.
- What stays unresolved in gravity-works is mostly vocabulary: piece kinds that are string-literal values (`drop`, `gapLip`), test-file paths, folders, level ids, `window.__gw*` test globals, DOM APIs.
- **Gate latency** grows with bindings, all of it drift's: `drift check` takes 3.0 s for gravity-works' 1,559 bindings (0.8 s for 0.1's 505); a hub-file edit ran the whole gate in about 4.7 s while three replays shared the CPU.

## 4. Recall

**Method.** The 1a run (gravity-works, flags persist until the author edits the note) yielded 346 real flag episodes (333 changed, 13 broken), 299 at-risk rows and 53 pre-edit-fresh rows. 242 further "episodes" were snapshot/unknown rows, which the extractor wrongly counted as flags (fixed: episodes are `changed`/`broken` only); they are excluded. Too many items to grade in full, so a seeded stratified sample of 215 items was graded against `results/rubric.md` by eight Opus agents (about 1.8M tokens), with a fifth stratum for P29's cost: notes that read fresh while a file they name only by path changed. `results/summarize_sample.py` scales each stratum to its population (Wilson 95% intervals).

**Graded under the first P29** (module paths bound only their default export):

| Stratum | Population | Graded | Wrong | Estimate |
|---|---|---|---|---|
| Flags needing a reader | 220 | 45 | 6 real catches | 29 (14–58) |
| Flags acked mechanically | 126 | 36 | 2 real (hidden by the gate) | 7 (2–23) |
| At-risk (fresh, anchored file changed) | 299 | 45 | 0 | 0 (0–24) |
| Pre-edit-fresh (author edited a fresh note) | 53 | 35 | 6 anchorable + 6 prose-only misses | 9 + 9 |
| Path-only risk | 183 | 30 | 0 | 0 (0–21) |

- **1a miss rate ≈ 20%** (9 anchorable misses against 36 real catches; the intervals are wide), against D7's kill threshold of 10%; Python run 1 measured 4.3%. Counting the two real catches the gate acked unseen, the gate's miss rate was ≈ 31%.
- **What the misses were.** Anchorable: behaviour that moved into code the note doesn't name (a new `parGhostRule` overriding a setting, the share verdict now from the tape recorder, porch rows filled in an unnamed `PORCH_ROWS` constant), a name that never existed in code (`SQRT_SIM_SCALE`), a level mention bound to the wrong declaration, and a `.level.ts` path that bound nothing. Prose-only: closed lists that gained a member ("three rooms", "both wrong answers"), "depends only on `three`". The two hidden auto-acks were both "moved" in one refactor that split `src/boot.ts`, in notes that say "`frameCamera` (`src/boot.ts`)".
- **0.1.4 would have flagged 11 of the 12 misses**, through whole-file anchors on files the notes name by path. In 10 of them a flagged file was a source module of 620 lines or fewer; the 11th was flagged only through `src/boot.ts` and a test file. Half of 0.1.4's overhead came from that one 1,596-line hub (709 of 1,365 findings).
- **Fixes, same day:** P29 revised (a path to a module of at most 1,000 lines binds the whole file again), and a move is no longer benign when the note names the file the code left. Checked miss by miss under the revised rules, **11 of the 12 sampled misses would be flagged to the committing agent: all 6 anchorable and 5 of the 6 prose-only.** Ten come through whole-file anchors on small named modules (as in 0.1.4), and one through the note's own `bedroom02.level.ts` mention, which 0.1.4 could not read as a path and 0.2 binds whole (140 lines, changed in that commit). The twelfth is a prose-only claim nothing anchors (0.1.4 missed it too). Both hidden auto-acks would surface: both notes name `src/boot.ts`. This is a retrospective check, not a re-grading; the at-risk and path-only strata found no misses, and their 95% upper bounds (24 and 21) are the honest remaining uncertainty.
- **Precision** among flags a reader looked at: 6 of 45 (13%); most false flags were `irrelevant` (19), `file-anchor` (10) and `ambiguous-superset` (7: a generic `parBuild()` bound to every level's).

## 5. Astro and TSX on real files

gravity-works has no JSX or Astro, so those paths were checked separately on 374 `.astro` and 45 `.tsx` files from `withastro/astro` (examples, components, e2e fixtures; shallow sparse clone in scratch, nothing executed):
- frontmatter parses: 373 of 374 (the exception is Astro's own `astro-frontmatter-syntax-error.astro` fixture); TSX: 45 of 45;
- a component's hash ignores an inserted HTML comment (373/373) and reflowed whitespace between tags (373/373), and sees a one-character text change (231/231).
- The site-shaped end-to-end flow (fresh repo, `new-vault`, Zod schema, loader/queries modules, an Astro component, `wrangler.jsonc`) found two bugs, both fixed: an Astro template change was auto-acked as "unchanged" (the classifier compared only the frontmatter text), and the Home template's examples bound real config files.

## 6. Caveats

- One TypeScript repository and one mixed repository, both agent-written by the user's sessions.
- The gate simulation acks every flag; it does not model notes an agent would have edited instead.
- No Astro or JSX history was replayed: those numbers are from fixtures and a static check.
