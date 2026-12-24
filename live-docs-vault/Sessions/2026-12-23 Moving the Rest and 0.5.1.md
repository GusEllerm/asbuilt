---
type: session
status: active
authority: log
summary: "The last private project moved to asbuilt and the moved ones pushed (D32); the private service's move is prepared as a pull request for its owners. Then 0.5.1: fixes for what the eleven moves turned up, ten independent reviews, and what they found. It is a finished branch, not released (D33)."
created: 2026-12-23
updated: 2026-12-24
reviewed: 2026-12-24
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
- **The private service** has one pull request, open since 23 December, because its owners merge there. Its owner had answered earlier: wait, and move once to the renamed tool. Three rounds of review there found that its own whole-vault check, written around livedocs, needed more care than the move: it now reads one `asbuilt verify --json`, which took a minute's work down to three seconds, and is tested against the real tool.
- **`asbuilt init` had broken another tool's block.** It put a blank line below the marker that starts Baesian's section in `AGENTS.md`, and Baesian compares that section to the letter. Put right in three projects before the pushes, and fixed in 0.5.1.
- **`rebind` gave plain words to unrelated code** (`kind`, `lines`, `status`). 0.5.0 bound ten that had been bound to nothing, and moved ten that had been bound, in six projects: the name of a field, in a sentence about its class, went to a function in a script written later. Five more had been moved by livedocs, in two projects. They are still bound there; see the next steps.

## 0.5.1

`CHANGELOG.md`, new in this release, says what changed for users. What it doesn't say:

- **`rebind` keeps ties by the rule that commits use** (`_kept` in `src/asbuilt/symbols.py`). 0.5.0 worked every name out anew, by the rules alone, so newer code with the same name could take it. Now a name that is bound to one file stays there as long as that code is there. Names bound in several files go by the rules, as in 0.5.0, and a move to another file is named. Only a plain word that is bound to nothing gets a rule of its own (`_AsWritten` in `src/asbuilt/stamp.py`): it can't mean code that was written after the note was last committed. Where something that had the name then has gone, it may have moved, so nothing counts as newer.
- **It doesn't undo what 0.5.0 got wrong.** Until the fifth review it did, by taking a word away from code that was written after the note. An ack that follows a renamed class looks just the same, so right ties went too, once without a word. The 25 wrong ties are all in the projects moved here. A copy of the version before the fifth review (commit 4522bb2) puts those right once: its result was read through in each project. After it, 0.5.1 changes one tie: in Baesian it binds `commit()` to a file that the note names, as the next edit of that note would.
- **Two of the words that this repair drops had been acked with the code in place:** names of upgrades that became methods after the note was written.
- **One it can't put right:** in scheduler-dojo's `Concepts/Kata.md`, 0.5.0 moved `remember` and `recall` to unrelated code that is older than the note's last edit, so nothing in the text shows it. By hand, then.
- **Other versions of an action pass only where the project says so** (`"action_versions": "pass"`, an agent's decision, in the [[Decision Log]]). Three tries at reading from a note's words whether it speaks of versions each let ordinary sentences through ("two majors behind", "Node 20"), and asked needlessly about git's `checkout`. The setting keeps one exact exception: a note that writes out a version that changed is still asked about.
- **A drop needs its real reason.** "The code it named is gone" was said of files that were there, and `rebind` said nothing at all. On gravity-works that was over 300 mentions, most of them paths to test files that 0.2 had bound.

## How it was checked

- **Ten independent reviews, each of which stopped the release.** The first found three ways a note could pass or drop out wrongly. The second: the version rule again, and a hook that took half a minute on a commit of 3,000 files, which the first round's fixes had brought in. The third and fourth: more ways for `rebind` to move or drop ties that were right, some of them in 0.5.0 too, and the version rule a third time. The fifth: `rebind` moved a right tie within one file and told nobody. Patching the two rules kept failing, so both were replaced by simpler ones: a setting for versions, and a `rebind` that keeps. The sixth, of that simpler rule, found one slip in it: a constant was dropped in a `.tsx` file where the note also named a member of the same name. The seventh found one that 0.5.0 has too: a name like `flush()`, once several files define it, lost its tie and only a count went up. The eighth found four more in the rule that kept plain words: half a tie dropped where a name is also an alias, default exports that moved, and two reasons that were false. The cause was the same each time: a stamp doesn't record which name a mention meant, and `rebind` guessed it from the last part of the name. So the rule is gone, with its five helpers, and `rebind` uses the one that commits have used since 0.5.0. The ninth, of that simplified version, found it right for what it was made for, and two older weaknesses of the shared rule that now also reached `rebind`: a tie was "kept" to the bare name of a file, which binds nothing, when its default export had been renamed or had got a neighbour of the file's name; and a short field name was dropped once the note that is about its module was renamed. Both are fixed where they are, so for `ack` and edited notes too, along with three reasons that were false. The tenth looked only at those fixes and found two places where they went too far. With the setting `path_anchors: "file"` switched off again, even an automatic ack moved a bare file name to a function of that name. And when `load()` was deleted, its tie went to a key or a closure called `load` in the same file, without a word. Both put right; a name that comes to mean other code within its file is now announced. Asked again, the same reviewer found the second one once more, in `.tsx`, `.mjs` and `.astro` files where the note also names the other `load`, and that the new announcement said too much after a class rename. Asked once more, it found the other side of that: with a setting that binds whole files, a note that names `server` and `start.server` in one `.mjs` file lost its tie to the whole file at the next mechanical stamp, and a change elsewhere in it passed. The cause of all of these is one thing: in those languages a stamp holds what a note names in a file together, not for each name. The rule now lets a short name through only if nothing else that the note names can account for it, and never where the file itself was bound. The last check found no wrong tie any more, but the announcement still guessed what a name "was bound to" and guessed wrong in some notes. It names the old code now only where the stamp holds one thing for that file, and says "another name there" otherwise. Every fix has a test that fails without it.
- **Ten real vaults.** 0.5.0 and 0.5.1 give every note the same verdict, and 0.5.1's `rebind` changes one tie in all of them, `commit()` in Baesian (see above). After the repair they have lost the ten stray words, and have back what had been moved unless several files have the word by now. Moved from livedocs afresh with 0.5.1, they get none of the ten stray words.
- **Random histories.** 375 small repositories with random code, notes, moves, renames and acks: `rebind` kept every tie to a single file whose code is there, said what else it moved, agreed with `coverage`, changed nothing the second time, and left nothing for `verify`. The same check finds faults in 9 of 45 with the version before. After the ninth review it also renames notes and gives classes short fields: the version before shows those faults, this one doesn't.
- **The Dependabot case** that held up the website's deploy: 0.5.0 stops on four notes; 0.5.1 with the setting on none, and without it `check` says that only versions changed.
- **livedocs 0.2.2 in a moved project** lets a stale commit through with exit 0 and no message, as the guide warns.

## Next steps

1. The release, which is the user's step (D33): a version can't be published twice.
2. Then in the projects: `asbuilt init` for the corrected `AGENTS.md`, the repair of the wrong ties, the version the website's CI pins, and `action_versions` there if the user wants it.
3. The private service's pull request, which its owners merge. Then its laptop's checkout has to switch, between two polls of the program that runs there.
4. For 0.6, found while moving the private service:
   - a path written out in full to a file in `scripts/` binds nothing;
   - in `.tsx`, `.mjs` and `.astro` files a stamp stores the names of a file together, not for each mention. When a function appears beside a method of its name, a second `rebind` can drop the method's tie. Most of what the last four checks found comes from this, so 0.6's stamps should record it;
   - after a `rebind` that drops a tie, the next one says once more that it rebound that note, though nothing changes;
   - a short name can't be sent to another file by naming that file in the paragraph, as the guide says of names;
   - a note whose file name has a `"` in it makes `drift.lock` unreadable once it is bound;
   - a bare word can bind several things of that name in one file;
   - nothing says that a merge lost bindings from `drift.lock`, and a merge commit can pass the gate with a note still changed, which only `verify` catches;
   - `init`, run from a project's own environment, still prefers the `asbuilt` on PATH, and messages say `asbuilt` whichever copy ran;
   - `--by` says `human` unless told otherwise, also when an agent acks;
   - `Scheduler.place` can bind to another class's `place` when `Scheduler` has none;
   - `coverage` says that `rebind` binds a data file that drift can't read because it is too large;
   - `rebind` doesn't say when it narrows a name from several files to the one the note names by path, which a move from livedocs does a lot;
   - what a merge or a `rebind` leaves as `dangling` is said once, and the next `rebind` writes one more stamp to drop it;
   - with a setting that binds whole files, a function that leaves the file named after it with a changed body (`checkout()` from `checkout.ts` to `pay.ts`) leaves the whole of the old file bound, and says so;
   - when a class is deleted and another gets a field of the same name, the tie moves to that field without a word.
