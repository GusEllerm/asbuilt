# Changelog

What changed for people who use asbuilt. How to upgrade is in
[the guide](https://github.com/GusEllerm/asbuilt/blob/main/docs/guide.md#upgrading).

## 0.5.1

Fixes from moving eleven projects off livedocs.

**Fewer needless questions**

- A workflow that only uses other versions of the same actions no longer asks about the notes that name it, so a
  Dependabot pull request passes `asbuilt verify`. A note that says the old version (`v4`) is still asked about.
- `rebind` leaves a plain word (`kind`, `check`) alone if the code that has the name was written after the note. 0.5.0
  bound such words to unrelated code. Editing the note binds them, as before.

**Reasons that are right**

- A path that stops being checked because its file grew past 600 lines, or because the settings leave it out, is no longer
  called "gone".
- `verify` says why each note is `unknown`.
- `compact` names the notes that are gone and whose stamps it drops.
- The instructions `init` writes to `AGENTS.md` said that a path to any module binds the whole file. A path to a Python file
  binds nothing by itself. Run `asbuilt init` once to correct them.

**Moving from livedocs**

- `init` leaves the next tool's section in `AGENTS.md` as it is. 0.5.0 put a blank line at the top of a block that begins
  with a marker, such as Baesian's.
- `init` also names files that build the old path in parts (`ROOT / ".livedocs"`) and Python files that import `livedocs`.
- After a pull or a merge that brings the move, the cache in the old folder follows by itself, and is never committed.

## 0.5.0

The first release as asbuilt; until then the tool was called livedocs. 0.3 and 0.4 were not released on their own.

- `asbuilt brief`: where a project stands, what changed since, and which notes to trust, for whoever starts work on it.
- `asbuilt ack`: say that several notes are still right, with one reason, and stage the records.
- Config files are bound by key, a name that several files define binds none of them until the note says which, and code that
  arrives later is bound to the notes that already name it.
- Settings can ask once per branch instead of at every commit.
- `init` moves a livedocs project.
- **Notes that 0.2.2 passed can now fail.** 0.2.2 called some notes `unknown`, and passed, although their code had changed,
  mostly after merges. `verify` reports them as changed. Read each against its code, then edit or ack it.
- **Don't use livedocs 0.2.2 beside it.** 0.2.2 crashes on records that asbuilt has written, and in a project that has moved
  its hook lets every commit through without checking anything or saying so. Update every machine, CI job and virtual
  environment that still has it.

## livedocs 0.2.3

The last version under the old name.

- The stamps file keeps one line per note instead of every line ever written. `compact` shrinks an existing file.
- Notes that had stopped being checked without a word, mostly after merges, are named again.
- Hashes made on Python 3.12 to 3.15 agree.
- It reads records that asbuilt has written.
