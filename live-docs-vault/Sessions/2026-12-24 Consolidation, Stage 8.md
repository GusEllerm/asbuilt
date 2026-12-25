---
type: session
status: active
authority: log
summary: "Stage 8 of the 0.6.0 consolidation (D48): the guide, README and changelog describe 0.6.0, the version is 0.6.0, and the built wheel passed smoke tests with the real livedocs 0.2.2 and asbuilt 0.5.1. Built, and waiting for the Gate E review. v0.6.0 is not tagged or published. What the tests found in the way up from old projects, and what is proposed for src/."
created: 2026-12-24
updated: 2026-12-24
reviewed: 2026-12-24
tags: [live-docs, session]
---

# 2026-12-24 Consolidation, Stage 8

Follows [[2026-12-24 Consolidation, Stage 7]].

## Goal

The user passed on the architect's brief for stage 8 (D48): bring the guide, README and changelog up to 0.6.0, set the version, and try the built wheel from the outside. No change in `src/` unless a smoke test finds something that blocks the release. It ends with a pull request that waits for the Gate E review: no merge, no tag, nothing on PyPI, and no adopter touched.

**State at the end: built, and waiting for Gate E. `v0.6.0` is not tagged and not published.** Pushing a tag `v*` publishes to PyPI.

## What was done

- **`docs/guide.md`:** the markers in `AGENTS.md`, the `memory` settings with a section of their own, what `brief` looks for and what it reports, `path_anchors` in place of `file_anchors`, what `compact` does now, and new sections "From 0.5" and "From before 0.5, or from livedocs". The last one replaces "Coming from livedocs", which nothing linked to.
- **`README.md`, `CHANGELOG.md`,** the version in `pyproject.toml`, and `uv.lock`, where only asbuilt's own version changed.
- **Two independent agents checked the text** against the code and the built wheel: one the guide, one every bullet of the changelog. They found eight statements in each that were wrong or stale, some from this stage and some older, and all are corrected. The one that would have hurt most: the changelog said that the key `refined` in `check --json` was always empty. It wasn't. About a dozen bullets on races and interruptions are true of the code, but what they say of 0.5.1 was only read, not run.

## What the way up from an old project needs

The bridge of the brief, `init`, `compact` and `rebind` of 0.5.1, works. The steps after it were not as anybody had written them. Tried with projects made by the real 0.2.2:

- **A note that `rebind` leaves needs an `ack` by 0.5.1, also when it was corrected.** Its old stamp stays otherwise, and 0.6 blocks the commit. It has to be staged first, or 0.5.1 refuses the ack. Then `compact` and `rebind` again, until `rebind` names none: that covers a note that was deleted, or put back as it was.
- **After the bridge, `asbuilt.launcher` leads to uvx's copy of 0.5.1.** `init` keeps a recorded launcher that works. Hooks with a minimal `PATH`, as Obsidian's, would go on with 0.5.1. The guide says to unset it before 0.6's `init`.
- **A branch from before the move, merged late:** `asbuilt ack` first, which settles `drift.lock` and then stops at the old stamps, and then the bridge again.
- **A hook that livedocs wrote never reaches 0.6's messages.** It says `livedocs: not found … install it`, or it still finds an old copy and goes on with that.
- **Other clones** need only 0.6's `init`.

## Proposed for `src/`, not done

None of these lets a change pass unchecked, so none was changed here. The architect decides.

1. **The message about old hashes** (`stamps.py`) says "Edit those that are wrong, and for the others: … ack … Then commit". Taken at its word, a corrected note leads in a circle: the commit is blocked with the same message. Better: "Correct those that are wrong, `git add` them, and for each: … ack …".
2. **`init` could replace a launcher in uv's cache,** as it replaces one in a project's virtual environment (`githook._in_project_venv`).
3. **`verify` without any settings ends with 1,** which says that a note needs somebody. 0.5.1 does the same. "Could not check" is 2. In a sparse checkout that leaves out `.livedocs/` it doesn't name the old settings either.
4. **`ack` says "acked and staged"** and then "nothing was recorded, because git can't stage the records", if `drift.lock` is ignored by git. It ends with 2, so only the first line is wrong.

## Correction to stage 7

The stage 7 log and pull request #8 said that `brief --json` prints the same as before on copies of ten real projects. There is no `brief --json`: two equal usage errors were compared. Repeated with `brief`, against the code before stage 7: the same in all ten, and each time a real brief of 42 to 60 lines. The log is corrected.

## Verification

- 1264 tests pass, 1 is skipped. 495 of them are unit tests. ruff and mypy (`strict`) are clean. `src/` and `tests/` are as on `main`.
- **`uv build`:** the wheel (42 files) and the sdist (73) have nothing of `eval/`, and `asbuilt` is the only command.
- **72 checks with the built wheel** in a new venv outside the repository, through real git hooks, all passed:
  - a new repository, without settings and with a `memory` of its own: `new-vault`, commit, `brief`, `verify`, `signatures`, code changed, commit blocked, `ack`, commit passes;
  - places in `memory` that can't work, and one with no note at it;
  - a project made by the real 0.2.2: refused with the exact commands, brought up to date with them, then `verify`, `brief`, `init` with the markers, and the gate; and a branch from before the move, merged late;
  - a project made by the real 0.5.1, and the `asbuilt-gate` hook run by the pre-commit framework.
- **Links:** 46 with an `#anchor` in README, guide and changelog, all to a real heading. The script finds a wrong one when there is one.

## Open threads / next steps

- **The Gate E review,** then the merge, the tag and the release. Each waits for the user.
- **Before the release:** which adopters still have old stamps. Each needs the bridge before its machines and its CI get 0.6.0.
- Left from earlier stages: see the end of [[2026-12-24 Consolidation, Stage 7]].

## Notes for the next agent

- Follow the guide's own words in a test, with the released versions and a `HOME` of its own. This machine's `livedocs` in `~/.local/bin` hid what happens where there is none.
- When a comparison says "same", look at one of the two outputs.
