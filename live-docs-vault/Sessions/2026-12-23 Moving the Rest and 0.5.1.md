---
type: session
status: active
authority: log
summary: "The last private project moved to asbuilt and the moved ones pushed (D32); the private service's move is prepared as a pull request for its owners. Then 0.5.1: fixes for what the eleven moves turned up, two independent reviews, and what they found."
created: 2026-12-23
updated: 2026-12-23
reviewed: 2026-12-23
tags: [live-docs, session]
---

# 2026-12-23 Moving the Rest and 0.5.1

Follows [[2026-12-23 Building the Roadmap]], whose rollout section has the first nine moves.

## Goal

The user (D32): move all projects to asbuilt and push them, without asking at each step, and make a 0.5.1 once that is stable.

## The moves

- **The private project that was left out is moved** and pushed. That makes ten.
- **The moved projects are pushed,** except two that have no remote. The pushes took along commits those branches had been holding back: gravity-works seven, from October, which its site now shows; two in memgate; one each in two others.
- **CI after the pushes passes** in globustore, scheduler-dojo and gravity-works. In gravity-works the job with the checks is skipped on pushes to `main`, and the deploy doesn't wait for it. They were run by hand first.
- **The private service** gets one pull request, because its owners merge there. Its owner had answered earlier: wait, and move once to the renamed tool.
- **`asbuilt init` had broken another tool's block.** It put a blank line below the marker that starts Baesian's section in `AGENTS.md`, and Baesian compares that section to the letter. Put right in three projects before the pushes, and fixed in 0.5.1.
- **0.5.0's `rebind` bound plain words to unrelated code** (`kind`, `lines`, `status`): ten that had been bound to nothing, in four projects, and some 15 that had been bound rightly, in six. `sides`, in a sentence about `RelationDescriptor`, went from that interface to a helper of the same name. They are still bound there; see the next steps.

## 0.5.1

`CHANGELOG.md`, new in this release, says what changed for users. What it doesn't say:

- **When is a word about code that came later?** `rebind` leaves a plain word if no file defined it when the note was last committed, or if the files that did still do. The second half came from the real vaults: with "any file defined it" alone, four of the ten words were bound again, because a data file or another module had such a field all along. Code that was moved or renamed counts as old, because the file that had the word no longer does.
- **The same rule takes back what 0.5.0 bound.** It also lets go a few words that somebody acked with the code in place: two of about 25, upgrade names that are also methods. `coverage` lists them, with what to write.
- **When are other versions of an action harmless?** Only a commit for a commit and a version for a version, on a step's own `uses:` line, and only if the note doesn't speak of versions. That is read from its words (`src/asbuilt/workflows.py`), it took three tries, and a doubt counts as a yes. The first try looked for the old version alone, and let "stay below v5" through; the second missed "Do not upgrade the actions in `ci.yml`". What is let through is said, with the versions.
- **A drop needs its real reason.** "The code it named is gone" was said of files that were there, and `rebind` said nothing at all. On gravity-works that was over 300 mentions, most of them paths to test files that 0.2 had bound.

## How it was checked

- **Independent reviews.** The first stopped the release: three ways a note could pass or drop out wrongly, seven smaller faults and some nits. The second stopped it again: the version rule, and a hook that took half a minute on a commit of 3,000 files, which the first round's fixes had brought in. All are fixed, each with a test that fails without the fix.
- **Ten real vaults.** 0.5.0 and 0.5.1 give every note the same verdict. Moved again from before their move with 0.5.1, they bind the same names, except the stray words. Rebound as they are now, they lose those words and nothing else, and a second `rebind` changes nothing.
- **The Dependabot case** that held up the website's deploy: 0.5.0 stops on four notes, 0.5.1 on none.
- **livedocs 0.2.2 in a moved project** lets a stale commit through with exit 0 and no message, as the guide warns.

## Next steps

1. Release 0.5.1 once the user says so: a version can't be published twice.
2. Then in the projects: `asbuilt init` for the corrected `AGENTS.md`, `asbuilt rebind` to take the stray words back, and the version the website's CI pins.
3. The private service's pull request, which its owners merge.
4. For 0.6, found while moving the private service:
   - a path written out in full to a file in `scripts/` binds nothing;
   - a bare word can bind several things of that name in one file;
   - nothing says that a merge lost bindings from `drift.lock`, and a merge commit can pass the gate with a note still changed, which only `verify` catches;
   - `init`, run from a project's own environment, still prefers the `asbuilt` on PATH, and messages say `asbuilt` whichever copy ran;
   - `--by` says `human` unless told otherwise, also when an agent acks.
