---
type: session
status: active
authority: log
summary: "The first three stages of the 0.6.0 consolidation (D33), as three stacked local branches: lint, types and a fast test loop; the experiments' commands removed; typed settings and one backend per language. What each did, what was measured, and where stage 4 starts."
created: 2026-12-24
updated: 2026-12-24
reviewed: 2026-12-24
tags: [live-docs, session]
---

# 2026-12-24 Consolidation, Stages 1 to 3

Follows [[2026-12-23 Moving the Rest and 0.5.1]].

## Goal

The user (D33): finish `fix/0.5.1`, then build stages 1 to 3 of the consolidation blueprint, each on its own local branch on top of the one before, and stop there. Nothing is pushed, tagged or published.

The blueprint is the user's file `consolidation_handoff.md`. It isn't in this repository. Its decisions are numbered D1 to D12, which are not the numbers of [[Decision Log]].

## What was done

| Branch | On top of | Holds |
|---|---|---|
| `consolidation/stage-1-tooling-tests` | `fix/0.5.1` | ruff and mypy with their findings fixed, a `lint` job in CI, shared test fixtures, the markers `unit` and `integration` |
| `consolidation/stage-2-prune-eval` | stage 1 | `replay` and `grade` moved to `eval/`, which no package contains; `survey`, `install-hooks`, `--bypass-log`, the gate's log and `refined` are gone |
| `consolidation/stage-3-config-langs` | stage 2 | typed `Config`; `src/asbuilt/langs/`; `signatures.py` without the parsers' insides; this log |

- **Tests.** `uv run pytest -m unit` takes one to two seconds and starts no program: a unit test that tries to is stopped. The whole suite is as thorough as before; its repositories are copied from a few templates.
- **Types.** The modules that pass strict checks are listed in `pyproject.toml`. A module joins when it is next rewritten.
- **`init` still takes the old `bypass-log` hook out** of `.claude/settings*.json`. Until someone runs it, that hook does nothing and says nothing.
- **Settings.** A value of the wrong kind stops every command and names the key. Found on the way: `"ignore_paths": "*.md"`, a string for a list, was read letter by letter, and its `*` switched every check off without a word.
- **Languages.** `LanguageBackend` is what every language has. Four more protocols are for what only some can do: `ModuleLinkingBackend` (imports under other names), `WholeFileBackend`, `KeyedConfigBackend`, `ApiSurfaceBackend` (`signatures`). The rest of the code asks `langs` by path. (`.py` is still written out in a few places in `symbols.py` and `stamp.py`, for rules that are about Python itself.)

## Key findings

- **The shared parser was not a live fault.** The blueprint wanted one tree-sitter parser per thread because two threads in one parser would mix up files. With tree-sitter 0.26.0 for Python they can't: it keeps Python's lock while it parses (four parses in four threads take as long as four in a row). Each thread has its own now all the same, since nothing promises that this stays so.
- **Git tidies up in the background after a commit,** and a test repository copied at that moment held a lock file that was gone a moment later. It made two tests of one run fail. The tests switch that off (`maintenance.auto`).
- **`signatures` saw nothing in a Python file with a byte-order mark.**
- **An independent review of stage 3 stopped it twice.** The moved code read a Python file that is nested too deeply as one without an API, so `signatures` listed nothing and ended with 0, where it had ended with 2. It also found that an empty hash in a damaged stamp matched a name that was gone, that `init` refused settings which its own flags replace, and that a `config.json` in another encoding still ended in a traceback. Asked again, it found that last one once more in `init --vault` and `new-vault`, where `init` had written its files before it complained. All are fixed, each with a test.
- **Of 35 faults it put into the code, 18 passed the tests,** most of them in code that was only moved. Tests were added for the ones in new code and for the most telling others: decorators, a missing parser, `code_roots` and `ignore_paths` in `signatures`, `tsconfig` aliases. Not covered yet: default-export names and existing keys in `arrivals.py`, and the reason given for data files in excluded folders.
- **Stage 3 changes no result.** On copies of ten real projects, every command, `drift.lock`, the stamps, the index, all hashes and what notes resolve to are the same as before it.

## Decisions

Agent decisions; the user can change each.

- `astdiff.py` stays as a thin front over `langs`, for callers that have a source and a path. The blueprint removes it in a later stage.
- `"memory"` in `config.json` is read and checked, but nothing uses it. The changelog says that the key is taken; the guide doesn't mention it. Stage 6 is to connect it.
- `eval/` is linted and has one smoke test, but it isn't type-checked.
- `coverage` counts new `.toml` files, too, when it says what isn't tracked by git yet.
- `init --vault` and `init --gate` replace a wrong value of theirs; any other wrong setting stops `init` like every command.

## Open threads / next steps

1. **The user:** merge and release 0.5.1 (D33), then review the three branches. They are stacked, so they merge in order.
2. **Stage 4** (one lock for all writers, `Workspace`, `RecordStore`, `SnapshotSession`) is not started, as agreed. Until stage 7, everything written by livedocs and by 0.1 is still read: `py2:` and bare hashes, `.livedocs/`, `file_anchors`.
3. The blueprint makes 0.5.0 the version to upgrade through; D33 says 0.5.1.
4. Seen and left as it was: `signatures` leaves out `tests/`, `scripts/` and the like even if `code_roots` names them, while the index then reads them.

## Notes for the next agent

- Before each commit: `uv run ruff check src tests eval`, `uv run mypy src`, `uv run pytest -m unit -q`. Before handing over: `uv run pytest -q -n auto`.
- A new language is one file in `src/asbuilt/langs/` and one line in the registry in its `__init__.py`.
- `tree-sitter-typescript` stays pinned to the exact version: another grammar can give other hashes for the same code.
