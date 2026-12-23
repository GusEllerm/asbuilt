---
type: session
status: active
authority: log
summary: "Built steps 1–4 of the roadmap overnight (P37–P49): livedocs 0.2.3, then asbuilt 0.3 to 0.5 with a new README and guide, on local branches. Nothing pushed or published; the release steps for the user are here."
created: 2026-12-23
updated: 2026-12-23
reviewed: 2026-12-23
tags: [live-docs, session]
---

# 2026-12-23 Building the Roadmap

## Goal

The user chose the name asbuilt, accepted the [[Roadmap]], and asked for steps 1–4 to be built overnight without them (2026-12-22, D24 and D25). What can't be undone was to wait: publishing, renaming the repository, pushing, and changes to other projects.

## What was done

Four branches, each on top of the one before. All local.

| Branch | Version | Holds |
|---|---|---|
| `fix/0.2.3` | livedocs 0.2.3 | P37–P39: one stamp per note, hashes that survive Python 3.15, a faster `verify`, an `init` that overwrites nothing it didn't write; and the ways a note could stop being checked without a word |
| `rename/asbuilt` | 0.3.0 | P40: the name, with every old one still read |
| `gate/0.4` | 0.4.0 | P42–P46: keys, ambiguous names, late names, `ack`, the branch gate |
| `brief/0.5` | 0.5.0 | P47–P49: `brief`, the scaffold, claims that expire; P41: the README, `docs/guide.md`, the recording and figures; `stamp --all`; this vault |

How each proposal was built, and what was decided on the way: [[Decision Log#Where the proposals stand (agent summary, 2026-10-23)]] and [[Decision Log#Agent decisions while building 0.2.3–0.5.0 (2026-12-22 and 23)]].

## How it was checked

- **The suite** passes on Python 3.12, 3.13, 3.14 and 3.15: @@TESTS@@.
- **Independent reviews.** Each level was reviewed by agents that had not built it, and every confirmed finding was fixed with a test. @@REVIEW@@
- **Real vaults.** On copies of six adopters, 0.2.3 and 0.5.0 give every note the same verdict, and take as long or less. Copies of all eleven were moved to asbuilt; three of them went all the way through `init`, `rebind`, `compact` and `verify`.
- **The quick starts** in the README were run as written, from a built package.
- **No file in another project was changed.** Everything ran on copies.

## Key findings

- **Notes stop being checked without a word.** It happened in four of nine adopters (13 notes, 10 of them in Baesian), mostly after merges that settled a conflict for one side. Fixed in 0.2.3, and `verify` names such notes.
- **Notes from before the tool were never checked.** A commit stamps only the notes it touches, so `init` on an existing vault bound nothing and `verify` passed. Five notes in gravity-works had been so all along. Found by following the README's own quick start.
- **The old README's accuracy claim was not about the shipped gate.** It quoted run 1 (22 of 23 caught); the rules that ship are run 2's (26 of 32). Corrected.
- **The path rule is now the largest cost.** 46% of hand acks followed a change to a small code file that a note names by path (D18). 65% of hand acks repeat a note acked the same day, which the branch gate would settle.
- **`init` left a machine path within one `git add -A` of being published** (`.claude/settings.local.json`). Fixed.

## Release steps (for the user, in this order)

1. **Release `livedocs` 0.2.3** from `fix/0.2.3`, before anything is renamed: PyPI's publisher for `livedocs` is tied to the repository's present name. Merge the branch to `main`, tag `v0.2.3`, push both.
2. **Rename the repository** on GitHub, `vault-drift` to `asbuilt`. GitHub redirects the old address. The README's pictures use the new one, so they show only after this. Then `git remote set-url origin git@github.com:GusEllerm/asbuilt.git`.
3. **Add a pending publisher on PyPI,** from the account's own Publishing page, because the project doesn't exist there yet: project `asbuilt`, owner `GusEllerm`, repository `asbuilt`, workflow `publish.yml`, environment `pypi`. The first release creates the project. Until then the name is free for anyone to take (it was still free on 2026-12-23).
4. **Release `asbuilt` 0.5.0:** merge `brief/0.5` (it holds 0.3 and 0.4) to `main`, tag `v0.5.0`, push both. 0.3 and 0.4 need no release of their own.
5. **Swap the tool:** `uv tool uninstall livedocs && uv tool install asbuilt`.
6. **Move each adopter,** in its own time: `asbuilt init`, `asbuilt rebind`, `asbuilt compact` where the stamps file is large, commit, and change `livedocs` to `asbuilt` in its CI in the same commit. `init` lists the files. Then read the notes `verify` names: 11 in Baesian, 2 in gravity-works, 3 in the private service, and 1 or 2 elsewhere.
7. **The private service first gets a proposal:** its owners asked for that before anything touches its stamps file or history (17 MB would become 0.3 MB).

## Decisions

- **User (2026-12-22):** D24, the name; D25, the roadmap and the order.
- **Agent:** the table in [[Decision Log]], all within D25.

## Open threads / next steps

- [[Decision Log#Open for the user (2026-12-23)]].
- Step 5 of the [[Roadmap]].

## Notes for the next agent

- `docs/media/src/build.sh` rebuilds the README's recording and pictures; run it when the gate's messages change.
- The suite takes about 20 seconds with `pytest -n 8 --dist worksteal`.
- An adopter's `pre-commit` hook may be its own; `init` never replaces it, so read what it says.
