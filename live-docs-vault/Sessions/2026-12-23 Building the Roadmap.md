---
type: session
status: active
authority: log
summary: "Built steps 1–4 of the roadmap overnight (P37–P49): livedocs 0.2.3, then asbuilt 0.3 to 0.5 with a new README and guide, on local branches. livedocs 0.2.3 and asbuilt 0.5.0 were released the next morning; the steps that are left are here."
created: 2026-12-23
updated: 2026-12-23
reviewed: 2026-12-23
tags: [live-docs, session]
---

# 2026-12-23 Building the Roadmap

## Goal

The user chose the name asbuilt, accepted the [[Roadmap]], and asked for steps 1–4 to be built overnight without them (2026-12-22, D24 and D25). What can't be undone was to wait: publishing, renaming the repository, pushing, and changes to other projects.

## What was done

Four branches, each on top of the one before. All were local at the end of the night; `fix/0.2.3` has been on `main` since the morning.

| Branch | Version | Holds |
|---|---|---|
| `fix/0.2.3` | livedocs 0.2.3 | P37–P39: one stamp per note, hashes that survive Python 3.15, a faster `verify`, an `init` that overwrites nothing it didn't write; and the ways a note could stop being checked without a word |
| `rename/asbuilt` | 0.3.0 | P40: the name, with every old one still read |
| `gate/0.4` | 0.4.0 | P42–P46: keys, ambiguous names, late names, `ack`, the branch gate |
| `brief/0.5` | 0.5.0 | P47–P49: `brief`, the scaffold, claims that expire; P41: the README, `docs/guide.md`, the recording and figures; `stamp --all`; this vault |

How each proposal was built, and what was decided on the way: [[Decision Log#Where the proposals stand (agent summary, 2026-10-23)]] and [[Decision Log#Agent decisions while building 0.2.3–0.5.0 (2026-12-22 and 23)]].

## How it was checked

- **The suite** passes on Python 3.12, 3.13, 3.14 and 3.15: 460 tests, and one skipped before 3.15.
- **Independent reviews.** Three, by agents that had not built what they reviewed: the gate and the stamps (20 findings), `brief`, `init` and the hooks (23, and 8 small ones), and then the fixes to the first (19, ten of them changes that passed without a word). All confirmed findings are fixed, with tests, but for the ones under [[#Known gaps]]. The scenarios of the last two were run again on the final code.
- **Real vaults.** On copies of six adopters, 0.2.3 and 0.5.0 give every note the same verdict, and take as long or less. Copies of all eleven were moved to asbuilt; three of them went all the way through `init`, `rebind`, `compact`, a commit and `verify`. Every note that needed a reader before (10, 3 and 2) still did after, and no other. Two whose change couldn't matter became `fresh`, four that had bound nothing now bind something, and the stamps of two deleted notes went. The stamps files went from 24.0, 52.4 and 6.5 MB to 0.6, 0.3 and 0.4 MB. In the private service the commit itself stopped at that project's own hook, which wants its virtual environment.
- **Hook managers.** husky 9.1.7, lefthook 2.3.3 and pre-commit 4.7.0 were installed and `init`'s advice followed to the letter: each then blocks a stale note, lets an ack through, and puts the stamps in the commit.
- **The quick starts** in the README were run as written, from a built package.
- **No file in another project was changed.** Everything ran on copies.

## Key findings

- **Notes stop being checked without a word.** It happened in four of nine adopters (13 notes, 10 of them in Baesian), mostly after merges that settled a conflict for one side. Fixed in 0.2.3, and `verify` names such notes.
- **Notes from before the tool were never checked.** A commit stamps only the notes it touches, so `init` on an existing vault bound nothing and `verify` passed. Five notes in gravity-works had been so all along. Found by following the README's own quick start.
- **The old README's accuracy claim was not about the shipped gate.** It quoted run 1 (22 of 23 caught); the rules that ship are run 2's (26 of 32). Corrected.
- **The path rule is now the largest cost.** 46% of hand acks followed a change to a small code file that a note names by path (D18). 65% of hand acks repeat a note acked the same day, which the branch gate would settle.
- **Running `brief` on this vault found a fault in it** that six other vaults hadn't: it took the dated headings of this Decision Log for decisions. Fixed.
- **`init` left a machine path within one `git add -A` of being published** (`.claude/settings.local.json`). Fixed.

## Known gaps

- *Until the `run_export()`*, with an article, is not read as a claim that expires. Deliberate: see [[Decision Log]].
- `brief` takes 11 seconds on the largest vault, because it runs the whole of `verify`. On the others it takes 0.3 to 3.
- A stamp from before 0.5 can miss a second definition of a Python name that a merge brings, until `rebind`, an edit or an ack replaces it.
- An `AGENTS.md` with Windows line endings gets asbuilt's section with Unix ones.
- 0.2.3 has none of the reviews' fixes. It is only a step on the way to 0.5.0.

## Release steps (for the user, in this order)

1. **Done, 2026-12-23 (D26). Release `livedocs` 0.2.3** from `fix/0.2.3`, before anything is renamed: PyPI's publisher for `livedocs` is tied to the repository's present name. Merge the branch to `main`, tag `v0.2.3`, push both.
2. **Done (D27). Rename the repository** on GitHub, `vault-drift` to `asbuilt`. GitHub redirects the old address. The README's pictures use the new one, so they show only after this. Then `git remote set-url origin git@github.com:GusEllerm/asbuilt.git`.
3. **Done (D27). Add a pending publisher on PyPI,** from the account's own Publishing page, because the project doesn't exist there yet: project `asbuilt`, owner `GusEllerm`, repository `asbuilt`, workflow `publish.yml`, environment `pypi`. The first release creates the project. Until then the name is free for anyone to take (it was still free on 2026-12-23).
4. **Done (D27). Release `asbuilt` 0.5.0:** merge `brief/0.5` (it holds 0.3 and 0.4) to `main`, tag `v0.5.0`, push both. 0.3 and 0.4 need no release of their own.
5. **Swap the tool:** `uv tool uninstall livedocs && uv tool install asbuilt`. Not before every CI job that pins 0.2.2 has moved: see [[#The rollout (started 2026-12-23)]].
6. **Move each adopter,** in its own time: `asbuilt init`, `asbuilt rebind`, `asbuilt compact`, commit, and change `livedocs` to `asbuilt` in its CI in the same commit. `init` lists the files. Then read the notes `verify` names: 10 in Baesian, 2 in gravity-works, 2 in scheduler-dojo, 3 in the private service.
7. **The private service first gets a proposal:** its owners asked for that before anything touches its stamps file or history (52 MB would become 0.3 MB). It can't wait long: GitHub warns about files over 50 MB, and refuses them over 100.

## The release of 0.2.3 (morning)

- `main` was pushed before the tag, and GitHub's tests failed: a test ran `git merge` itself, and a CI runner has no git name or email. The Mac has both, so no run in the night could show it. The same gap would have failed 20 tests of 0.5.0. `tests/conftest.py` now brings an identity, on both branches.
- With that, GitHub's checks passed on Python 3.12 to 3.15, `v0.2.3` was tagged, and PyPI has it. Installed from there, it stamps a note and blocks the change that makes it stale.
- asbuilt 0.5.0 followed: the repository renamed, the pending publisher added, `brief/0.5` on `main`, GitHub's checks passed on 3.12 to 3.15, `v0.5.0` tagged. Installed from PyPI, it blocks a stale note and lets an ack through, `livedocs` still works as a command, and the front page's pictures load.
- **Correction (same day):** I first wrote here, and told the user, that only one adopter's CI installs livedocs. Two more do, gravity-works and scheduler-dojo, and without a pin, so they get 0.2.3. It names two notes in each, and their next CI run fails until somebody reads them. The search had missed repositories one folder deeper.

## The rollout (started 2026-12-23)

- **livedocs 0.2.2 and older crash on stamps that asbuilt 0.5.0 has written** (`Stamp.__init__() got an unexpected keyword argument 'acks'`), in a project that hasn't moved. 0.2.3 reads them. The guide said an unmoved project "works as it is"; it now says to update pinned CI jobs, virtual environments and other machines first. Found by committing with 0.5.0 in a copy of the personal website, whose CI pins 0.2.2.
- The global tool on this machine is now asbuilt 0.5.0 (D28). The website's move is merged (D31), so its other branches need `main` merged in before they get a commit made with 0.5.0.
- **The private service waits.** I proposed 0.2.3 and `compact` now and asbuilt later. Its agent reports that the user chose to wait and move once, straight to asbuilt; no date. Its agent expects the 100 MB limit in early to mid February 2027 and will raise it before then. It has the steps. A branch with stamps from before a `compact` conflicts with it; keeping both sides and running `compact` again settles that.
- **Nine of the other ten are moved,** made in clones, committed through each project's own gate, fetched in as `asbuilt/0.5` and fast-forwarded into the branch that was checked out (D28, D29). Only the website is pushed (D30). One private project is left out: it is in an organisation's account (all its commits are the user's).
- **CI moved in the same commit** in the website, gravity-works and scheduler-dojo. Baesian's test of the real tool and an unpublished project's validator needed the new folder's name.
- **The first CI run with asbuilt 0.5.0 passes** (2026-12-23), on the website's pull request (D30): installed from PyPI, 56 stamped notes checked in 5 seconds. The updated jobs of gravity-works and scheduler-dojo haven't run yet.
- **The website's page about this tool** is renamed to asbuilt, with its links and commands: merged there by the user's decision (2026-12-23). The page itself isn't published yet; its address will be `/projects/asbuilt/`. One of its sources had to change: [[Start Here]] no longer says that every measured project is one person's, and the guide's "Measured" section does. The website cites this repository's notes by path, so a moved note breaks a public link once that page is published.
- **The four stale notes in the two games were read, and all four were wrong.** One said no line a player can build touches a wet patch; 10 of 24 do. One described functions that don't exist. Corrected in a second commit.
- **Baesian's ten notes are left for a session that knows Baesian:** long design notes with weeks of changes under them. Its CI doesn't run `verify`.

### For a 0.5.1

- **"Nothing checks `x` any more, because the code it named is gone"** is said of files that are there: a module over the 600-line limit, or one outside the folders found to hold code (`scripts/node_smoke.mjs`). The binding is dropped by the rules, as in 0.2.2; the reason given is wrong. A path written out in full should probably bind wherever the file is.
- **A move that arrives by a merge leaves `<vault>/.livedocs/cache/` behind,** and nothing ignores it any more, because the `.gitignore` in it moved: `git add -A` would commit the gate's log. Moved by hand in the nine. `asbuilt` should take the log along the first time it runs in such a checkout.
- **`init` looks for `.livedocs/` with a slash,** so it missed code that names the folder as `".livedocs"` (an unpublished project's validator).
- **livedocs 0.2.2's hook passes without checking anything in a moved project.** A clone with an old tool needs to hear about it; nothing in the moved project can make 0.2.2 say so except a hook that calls `asbuilt`, which `init` writes.
- **Every bump of a pinned action asks about each note that names the workflow file.** On the website one Dependabot PR, changing only `uses:` lines, makes `verify` fail on four notes, and its deploys wait for `verify`. `ack` without notes could count a change of versions alone as one that can't have made a note wrong. It showed only once the move had stamped those notes afresh: on `main` they are `unknown`, and pass.
- Asked for by the private service's agent: `verify` gives the reason for each `unknown`; `compact` says when it drops the last stamp of a note that is gone; the release notes say that 0.2.2 called notes `unknown`, and passed, when their code had changed.

## Decisions

- **User (2026-12-22):** D24, the name; D25, the roadmap and the order. **(2026-12-23):** D26, the release of 0.2.3; D27, the new repository name and the release of 0.5.0; D28, the swap and the moves on branches; D29, their merge; D30, the website's push and pull request; D31, its merge.
- **Agent:** the table in [[Decision Log]], all within D25.

## Open threads / next steps

- [[Decision Log#Open for the user (2026-12-24)]].
- Step 5 of the [[Roadmap]].

## Notes for the next agent

- Push `main` and wait for GitHub's checks before tagging: the tag publishes, and a version can't be published twice. To run the suite as a CI runner does, point `GIT_CONFIG_GLOBAL` at a file with `user.useConfigOnly = true`.
- `docs/media/src/build.sh` rebuilds the README's recording and pictures; run it when the gate's messages change.
- The suite takes about 35 seconds with `pytest -n 8 --dist worksteal`.
- An adopter's `pre-commit` hook may be its own; `init` never replaces it, so read what it says.
