---
type: session
status: active
authority: log
summary: "Stage 8 of the 0.6.0 consolidation (D48): the guide, README and changelog describe 0.6.0, the version is 0.6.0, and the built wheel passed smoke tests with the real livedocs 0.2.2 and asbuilt 0.5.1. Four small fixes in src/ followed from the first Gate E review (D49). Merged and released as 0.6.0 on 2026-12-25 (D51). What the tests found in the way up from old projects."
created: 2026-12-24
updated: 2026-12-25
reviewed: 2026-12-25
tags: [live-docs, session]
---

# 2026-12-24 Consolidation, Stage 8

Follows [[2026-12-24 Consolidation, Stage 7]].

## Goal

The user passed on the architect's brief for stage 8 (D48): bring the guide, README and changelog up to 0.6.0, set the version, and try the built wheel from the outside. No change in `src/` unless a smoke test finds something that blocks the release. It ends with a pull request that waits for the Gate E review: no merge, no tag, nothing on PyPI, and no adopter touched.

**State at the end: merged and released on 2026-12-25 (D51), after Gate E was passed (D50).** Pushing a tag `v*` publishes to PyPI.

## What was done

- **`docs/guide.md`:** the markers in `AGENTS.md`, the `memory` settings with a section of their own, what `brief` looks for and what it reports, `path_anchors` in place of `file_anchors`, what `compact` does now, and new sections "From 0.5" and "From before 0.5, or from livedocs". The last one replaces "Coming from livedocs", which nothing linked to.
- **`README.md`, `CHANGELOG.md`,** the version in `pyproject.toml`, and `uv.lock`, where only asbuilt's own version changed.
- **Two independent agents checked the text** against the code and the built wheel: one the guide, one every bullet of the changelog. They found eight statements in each that were wrong or stale, some from this stage and some older, and all are corrected. The one that would have hurt most: the changelog said that the key `refined` in `check --json` was always empty. It wasn't. About a dozen bullets on races and interruptions are true of the code, but what they say of 0.5.1 was only read, not run.

## What the way up from an old project needs

The bridge of the brief, `init`, `compact` and `rebind` of 0.5.1, works. The steps after it were not as anybody had written them. Tried with projects made by the real 0.2.2:

- **A note that `rebind` leaves needs an `ack` by 0.5.1, also when it was corrected.** Its old stamp stays otherwise, and 0.6 blocks the commit. It has to be staged first, or 0.5.1 refuses the ack. Then `compact` and `rebind` again, until `rebind` names none: that covers a note that was deleted, or put back as it was.
- **After the bridge, `asbuilt.launcher` leads to uvx's copy of 0.5.1.** `init` kept a recorded launcher that works, so hooks with a minimal `PATH`, as Obsidian's, would have gone on with 0.5.1. 0.6's `init` replaces it now.
- **A branch from before the move, merged late:** `asbuilt ack` first, which settles `drift.lock` and then stops at the old stamps, and then the bridge again.
- **A hook that livedocs wrote never reaches 0.6's messages.** It says `livedocs: not found … install it`, or it still finds an old copy and goes on with that.
- **Other clones** need only 0.6's `init`.

## Four fixes in `src/`, after the review (2026-12-25)

Stage 8 found these and only reported them. The architect's first Gate E review asked for them before the tag (D49).

1. **The message about old hashes** (`stamps.py`) has the steps of the guide: correct, `git add`, `ack` with 0.5.1 for each note, corrected or not, then `compact` and `rebind` again until they name none, and commit. Taken at its word, the old one led in a circle.
2. **`init` replaces a launcher in uv's cache** (`githook._in_uv_cache`). It goes by the cache's folders (`archive-v0`, `builds-v0`, `environments-v2`), because the cache can be anywhere. A copy that `uvx` made gives way to whatever runs `init`, also to a newer copy. It never takes the place of an installed one or of a project's virtual environment. Tried with the real `uvx 'asbuilt==0.5.1' init`, then `init` of 0.6.0 from `uv tool install`, and a commit with a minimal `PATH`.
3. **Without settings, every command ends with 2.** `_resolve` raises `ConfigError`. In a sparse checkout that leaves out `.asbuilt/`, the commands go by the settings in git, all of them (`workspace.checkout_config`), and print the same as in a full one.
4. **`ack` prints what it did after git has the records** (`_run`). The gate already did.

**One thing is different from what the review asked for.** It said to take the vault from git's settings whenever the file isn't there. Where it was deleted and the checkout isn't sparse, the commands would then have gone by the vault alone, without `ignore_paths`, `snapshot_globs` and the rest, and `init` would have written new settings over git's. So there every command ends with 2 and says how to bring the file back (`workspace.only_in_git`). `init` and `new-vault` do the same in a sparse checkout.

## Correction to stage 7

The stage 7 log and pull request #8 said that `brief --json` prints the same as before on copies of ten real projects. There is no `brief --json`: two equal usage errors were compared. Repeated with `brief`, against the code before stage 7: the same in all ten, and each time a real brief of 42 to 60 lines. The log is corrected.

## Verification

- 1276 tests pass, 1 is skipped. 496 of them are unit tests. ruff and mypy (`strict`) are clean.
- **Each new guard was taken out,** 17 in all, and a test failed each time.
- **`uv build`:** the wheel (42 files) and the sdist (73) have nothing of `eval/`, and `asbuilt` is the only command.
- **98 checks with the built wheel** in a new venv outside the repository, through real git hooks, all passed:
  - a new repository, without settings and with a `memory` of its own: `new-vault`, commit, `brief`, `verify`, `signatures`, code changed, commit blocked, `ack`, commit passes;
  - places in `memory` that can't work, and one with no note at it;
  - a project made by the real 0.2.2: refused with the exact commands, brought up to date with them, then `verify`, `brief`, `init` with the markers, and the gate; and a branch from before the move, merged late;
  - a project made by the real 0.5.1, and the `asbuilt-gate` hook run by the pre-commit framework;
  - the launcher that the real `uvx 'asbuilt==0.5.1' init` records, and what replaces it; every command without settings, with them deleted, and in a sparse checkout; and `ack` with `drift.lock` ignored by git.
- **Links:** 47 with an `#anchor` in README, guide and changelog, all to a real heading. The script finds a wrong one when there is one.

## The release (D51)

- **Merged** as `f7c550c`, with the same files as `0386436`, which passed Gate E. CI on `main` was waited for before the tag.
- **`v0.6.0` is on that merge,** so nothing of the hardening branch is in it. The files on PyPI have the same SHA-256 as those built here from the merge.
- **A fresh install from PyPI** says `asbuilt 0.6.0`. In a new repository `init`, a note, a blocked commit, `ack` and `verify` did what the guide says.

**The adopters, tried before the release** on clones of what is on this machine. Nothing was written in the projects.

- Seven projects, on the branch that each has checked out: `verify` with 0.6.0 ends as it does with 0.5.1. One of them has ten notes that are out of date with either version.
- **Two have a default branch that is older,** still with the folders of livedocs. 0.6.0 ends with 2 there and says what to run. Merging the newer branch brings the new folders along, and 0.5.1's `init`, `compact` and `rebind` worked on the clones too.
- Two pin 0.5.0, one of them with `<0.6`. A pin in CI and the tool on the machine should change together. The others use the global tool.
- Older feature branches of two projects have the folders of livedocs as well. They need the newer default branch merged into them first.

## Open threads / next steps

- **When the adopters and the global tool get 0.6.0:** the user has left both for now (D51).
- What is left from earlier stages goes on the branch `post-0.6/hardening` (D49), which has a log of its own.

## Notes for the next agent

- Follow the guide's own words in a test, with the released versions and a `HOME` of its own. This machine's `livedocs` in `~/.local/bin` hid what happens where there is none.
- When a comparison says "same", look at one of the two outputs.
