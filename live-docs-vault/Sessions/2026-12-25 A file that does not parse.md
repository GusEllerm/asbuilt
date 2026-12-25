---
type: session
status: active
authority: log
summary: "A syntax error in a file could cost a note what it was bound to there, so a later change passed. Whoever stamps, such a binding now stays as it was last checked. It passed the architect's review and is merged."
created: 2026-12-25
updated: 2026-12-25
reviewed: 2026-12-25
tags: [live-docs, session]
---

# 2026-12-25 A file that does not parse

Follows [[2026-12-25 0.7.0, Stage 1]], which found the fault. The user passed on the architect's brief for the fix (D59). Pull request 13 is merged as `7d66547` (D60).

## The fault

A file that doesn't parse defines nothing, so its names are looked up elsewhere. In `planner.plan`, only an ack that nobody made who had read the note (the gate's, or a bare `ack`) kept what was bound. For `ack -m`, an edit of the note and `asbuilt stamp`:

- **`walk()` in `walk.py`** resolved to the file itself, by its name. That binds nothing and isn't "unresolved" either, so the binding was dropped. The message said that the code was gone.
- **Any name that another file has** went to that file, or to nothing if two had it. This needed no file of the same name. Constants, default exports and the keys of a `package.json` went the same way.
- **An edit that writes the name otherwise,** `walk(x)` or `src/walk.py#walk`, lost it without a word.
- **TypeScript, and Python where drift still finds the function,** kept the binding but took drift's fingerprint of the broken file. drift reads such files in part.

In all but the last, a later change to that code then passed `verify` and the gate. In the last, a change that came with the syntax error counted as checked.

## The fix

- `planner`: a mention that was bound to a file that doesn't parse stays bound there, whoever stamps. Two things say that the code is elsewhere: an edit that names another file, or a name that is nowhere in the broken file while one other file has the same code.
- `stamp`: such a binding keeps its old hashes, in `drift.lock` and in the stamp. JSON and TOML are the exception for a person, because the check asks about every change of those while they don't parse. The keys keep their old hashes there, too.
- `ack -m` and `stamp` say what they don't cover. "Nothing to ack, the last stamp covers this code" was wrong.

## Verification

- **A table of 392 cases** on both versions: nine kinds of binding, up to six ways to break the file, up to two other files with the name, and eight ways to stamp. JSON and TOML come out the same.
- **4,026 random plans** on both versions: nothing differs where the files parse. Of 939 bindings to a broken file that the note still named, 245 were lost before and none is now.

## Open threads / next steps

- **Settled by the architect (D60): it stays.** When drift can't find Python code in a broken file, as with an error in the function's own signature, the gate stops the commit, and `ack -m` can't settle it until the file parses. Stage 5 chose that, so that nothing gets quieter ([[2026-12-24 Consolidation, Stage 5]]). It now holds for `walk()` in `walk.py`, where the ack used to pass by dropping the binding. TypeScript lets such a commit through and says that the file wasn't checked.
- **A neighbouring gap, deferred (D60):** a name that two files have is bound to neither. If one of the two then stops parsing, an edit or an `ack` binds the name to the other, and it stays there. No binding is lost, so it isn't part of this fix.
