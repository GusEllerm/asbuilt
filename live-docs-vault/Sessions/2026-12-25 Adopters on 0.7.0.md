---
type: session
status: active
authority: log
summary: "The user's machine is on 0.7.0. In eleven adopters `verify` ends as with 0.6.1 and gives no new warning. Nine of them have the brief at the start of a session, and the one that pins the version in its CI pins 0.7.0 (D65, D66)."
created: 2026-12-25
updated: 2026-12-25
reviewed: 2026-12-25
tags: [live-docs, session]
---

# 2026-12-25 Adopters on 0.7.0

Follows [[2026-12-25 0.7.0, Stage 3]].

## Goal

By the brief of the user's architect, which the user passed on: bring the user's global tool to 0.7.0 and see, without changing a project, what it says in each adopter. Then the user chose which ones take it first (D65), and that six more follow (D66).

## What was done

- **The global tool is 0.7.0,** from PyPI. `uv tool upgrade asbuilt` said "Nothing to upgrade", because 0.6.1 had been installed as `asbuilt==0.6.1` and uv keeps to such a pin. `uv tool install asbuilt@latest` replaced it and left no pin.
- **Ten adopters run it from then on,** because their hooks call the global tool. The eleventh, a private service, has asbuilt in its own environment, at 0.6.1.
- **Three have `asbuilt init --brief-hook`** and the new line in `AGENTS.md`. They were chosen because their brief takes 1 to 5 seconds. Each hook was run as Claude Code starts it: the brief for a new session, nothing for a resumed one.
- **One of the three pins asbuilt in its CI.** The pin and the notes that name the version changed in one commit, which was merged by a pull request after its CI had passed. Another is pushed. The third has a local commit, by the user's word.
- **Six more have the hook and the line** (D66), in commits that hold nothing else, but for one: there Baesian's own commit hook added the records of two answered cards, as it does with any commit. Uncommitted work in four of them is as it was. Their briefs take 0.3 to 3.4 seconds.
- **The guide says what to do when `uv tool upgrade` finds nothing to upgrade,** because the tool was installed with a version. Its steps for projects from before 0.5 use `uv tool install asbuilt@latest`, which works with or without a pin.

## Checked, without changing a project

Every file's size and time was compared before and after, and nothing had changed.

- **`verify` ends in all eleven as with 0.6.1,** and `--json` is the same to the byte. One, Baesian, ends with 1 in both: the ten notes that were known.
- **No warning about merged pull requests** (P53). A wider search, for the number of a merged pull request near a word such as *open* or *waiting*, found 14 lines in two projects. None of them calls a pull request open, so nothing was missed there.
- **`brief` has 3,500 to 7,000 characters,** and nothing had to be trimmed for the hook.
- **`init --dry-run`** would change the line in `AGENTS.md` in ten, and no note is bound to that file. The private service has a rule against `init`.
- **`rebind`,** tried in copies of the three: nothing to do in two, and in the third it would write the records of 8 notes anew. It wasn't run in the project, where `verify` passes without it.

## Key findings

- **P53 sees only merges whose commit has the number.** One adopter has 27 merged pull requests on GitHub and 2 that its history shows as such, because its merge commits have messages of their own. The changelog says so, but in such a project the warning is close to useless.
- **Baesian's check is still too slow for the hook.** It takes 10 to 14 seconds when little else runs, and 19 to 23 on a busy machine, where the hook gives the brief without it after about 12. About half of the time goes into reading TypeScript. The private service's took 6 to 9 seconds, and ran into the 11 once, with four other projects beside it.
- **Two adopters install asbuilt in CI without a version,** so their next run has 0.7.0. Both pass with it here.

## Decisions

- D65 and D66, by the user, from the agent's recommendations.

## Open threads / next steps

- **Two adopters don't have the hook.** Baesian should wait for a faster check, and the private service needs a step in its own setup, and a pull request for its pin.
- **Three adopters have commits that aren't pushed,** by the user's word. Two more have no remote.
