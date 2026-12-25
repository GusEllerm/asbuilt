"""One tree of files with its vault, its settings and its records: the checkout itself, or a copy of what is staged.

The gate and `ack` work with two trees at once, and which of them a question is about decides the answer. A `Workspace` says
where the files are and where git is; a `RecordStore` has the records of that tree (drift.lock and the vault's stamps); and in a
`SnapshotSession` records are made in a copy, to be brought back or dropped.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Self

from . import config, drift_io, gitx, staged, stamps as st, writer
from .config import Config


@dataclass(frozen=True)
class Workspace:
    """Never changes: another tree is another workspace (`with_files_root`)."""

    files_root: Path  # notes, code and records are read here
    git_root: Path  # and git is asked here. The same folder, unless the files are a copy, which has no history
    vault_rel: str
    config: Config  # what `files_root` says: a commit is judged by the settings that are in it

    @classmethod
    def at(cls, files_root: str | Path, vault_rel: str, git_root: str | Path | None = None) -> Workspace:
        files, git = Path(files_root), Path(git_root or files_root)
        there = config.file(files).exists()
        return cls(files, git, vault_rel, config.load(files) if there else checkout_config(git))  # a clone can keep its settings out of git

    def with_files_root(self, root: Path) -> Workspace:
        """The same vault in another tree, by that tree's settings."""
        return Workspace.at(root, self.vault_rel, self.git_root)

    @property
    def vault(self) -> Path:
        return self.files_root / self.vault_rel

    @property
    def is_copy(self) -> bool:
        return self.files_root != self.git_root

    def doc(self, note: str) -> str:
        """A note's path from the root, as drift.lock and git have it."""
        return f"{self.vault_rel}/{note}" if self.vault_rel else note

    def is_snapshot(self, note: str, text: str) -> bool:
        return config.is_snapshot(self.files_root, note, text, self.config)

    def ignored(self, path: str) -> bool:
        return config.ignored(self.files_root, path, self.config)


def checkout_config(repo: Path) -> Config:
    """The settings of a checkout. A sparse one may leave the file out, and git has it. If it was only deleted, nothing is taken from
    there: see `only_in_git`."""
    here = config.file(repo).exists() or not (repo / ".git").exists() or not gitx.sparse(repo)
    return config.load(repo) if here else staged_config(repo)


def only_in_git(repo: Path) -> str | None:
    """What to do about settings that git has and the checkout doesn't; None if there are none such. With the vault alone from them, notes
    would be judged without `ignore_paths` and the rest, and `init` would write new ones in their place."""
    rel = f"{config.FOLDER}/config.json"
    if (repo / rel).exists() or not gitx.tracked(repo, rel):
        return None
    return f"{rel} isn't in this checkout, but git still has it. " + (
        f"This checkout is sparse: `git sparse-checkout add {config.FOLDER}` brings it here" if gitx.sparse(repo) else
        f"`git checkout -- {rel}` brings it back. If it is to go, stage that too: `git add -A`")


def staged_config(repo: Path) -> Config:
    """The settings that a commit of what is staged would have, before there is a copy of it to read them from."""
    config.file(repo, staged=gitx.tracked(repo, f"{config.OLD_FOLDER}/config.json"))
    rel = f"{config.FOLDER}/config.json"
    text = gitx.blob_bytes(repo, "", rel, checked_out=True)
    return config.load(repo) if text is None else config.read(config.parse(text, rel))


class RecordStore:
    """The records of one tree. drift.lock says which code each note is bound to, a stamp what the note was checked as, and only
    together do they say whether that still holds, so they are read, moved and dropped together.

    What it reads it keeps, until it writes; and it reads anew once it gets the lock, because whoever had that may have
    written. So one store is for one thread and one command. It has no place for what `drift check` says: that depends on the code
    too, which changes without it."""

    def __init__(self, ws: Workspace):
        self.ws = ws
        self._lock: Mapping[tuple[str, str], str] | None = None
        self._stamps: st.Stamps | None = None
        self._texts: Mapping[str, list[str]] | None = None

    @classmethod
    def at(cls, files_root: str | Path, vault_rel: str, git_root: str | Path | None = None) -> RecordStore:
        return cls(Workspace.at(files_root, vault_rel, git_root))

    # --- what they say

    @property
    def lock(self) -> Mapping[tuple[str, str], str]:
        """(doc, target) → sig"""
        if self._lock is None:
            self._lock = drift_io.lock(self.ws.files_root)
        return self._lock

    @property
    def stamps(self) -> st.Stamps:
        if self._stamps is None:
            if self.ws.is_copy:  # old ones that are in the copy may not be here, for 0.5.1 to move
                st.refuse_old(self.ws.git_root / self.ws.vault_rel, staged=(self.ws.vault / config.OLD_FOLDER / "stamps.jsonl").exists())
            self._stamps = st.load(self.ws.vault, notes=self._notes)
        return self._stamps

    def _notes(self) -> Mapping[str, list[str]]:
        """The vault's texts, for `stamps.load`, by the names that git has. Kept when a record is written: that changes no note."""
        if self._texts is None:
            texts = st.texts(self.ws.vault)
            git = gitx.spelled(self.ws.git_root, self.ws.vault_rel, [n for notes in texts.values() for n in notes])
            self._texts = {h: [git[n] for n in notes] for h, notes in texts.items()}
        return self._texts

    def targets(self, note: str) -> list[str]:
        """What drift.lock binds the note to."""
        doc = self.ws.doc(note)
        return [t for d, t in self.lock if d == doc]

    def bound_notes(self) -> set[str]:
        """The notes that drift.lock has, there or not."""
        prefix = self.ws.doc("")
        return {d[len(prefix):] for d, _ in self.lock if d.startswith(prefix)}

    def standing(self, note: str, code: st.Code | None = None) -> st.Stamp | None:
        """What the note, as its file is now, was checked as. After a merge a note can have several stamps with other hashes of the
        same code. Whoever compares hashes gives the `code` that the check goes by, or it takes another one of them than the check."""
        return self.stamps.standing(self.ws.vault, self.ws.vault_rel, note, self.lock, code)

    def all_standing(self, lock: Mapping[tuple[str, str], str] | None = None, code: st.Code | None = None) -> Iterator[tuple[str, st.Stamp]]:
        """That of every note with a stamp. `lock`: as if drift.lock were this."""
        return self.stamps.all_standing(self.ws.vault, self.ws.vault_rel, self.lock if lock is None else lock, code)

    def previous(self, note: str, text_hash: str, code: st.Code) -> st.Stamp | None:
        """What this note was last checked as: the newest stamp of this text, else the newest of all, and after a
        merge what the branches' stamps say together."""
        stamps = self.stamps.for_note(note)
        if len(stamps) < 2:
            return st.latest(stamps)
        said = self.vouched(note, text_hash, code)
        return said and said[0]

    def vouched(self, note: str, text_hash: str, code: st.Code | None = None) -> tuple[st.Stamp, set[str]] | None:
        """`stamps.vouched` for a text of this note, or None if it has no stamp."""
        stamps = self.stamps.for_note(note)
        return st.vouched(stamps, text_hash, self.lock, self.ws.doc(note), code) if stamps else None

    def bound_files(self, lock: Mapping[tuple[str, str], str] | None = None) -> set[str]:
        """Every file that a note is bound to, by drift.lock or by its stamp."""
        lock = self.lock if lock is None else lock
        return {t.split("#", 1)[0] for _, t in lock}.union(*(s.paths() for _, s in self.all_standing(lock)))

    def former_names(self, note: str) -> list[str]:
        return st.former_names(self.ws.vault, note, self._notes)

    # --- writing them

    @contextlib.contextmanager
    def writing(self) -> Iterator[None]:
        """Hold the checkout's lock. For anything that reads a record and writes what follows from it, from before the reading
        until after the writing."""
        mine = st.held(self.ws.vault)
        with st.writing(self.ws.vault):
            if not mine:
                self._lock = self._stamps = self._texts = None
            yield

    @contextlib.contextmanager
    def _changing(self) -> Iterator[None]:
        with self.writing():
            try:
                yield
            finally:  # a write that failed may have written something
                self._lock = self._stamps = None

    @contextlib.contextmanager
    def all_or_nothing(self) -> Iterator[None]:
        """For the bindings of a note and its stamps, which come last: if those aren't reached, drift.lock is put back. A note with
        bindings and no stamp was taken for one that somebody had stamped."""
        with self._changing(), drift_io.or_as_it_was(self.ws.files_root):
            yield

    def link(self, note: str, target: str) -> str:
        with self._changing():
            return drift_io.link(self.ws.files_root, self.ws.doc(note), target, git_repo=self.ws.git_root)

    def unlink(self, note: str, target: str) -> None:
        with self._changing():
            drift_io.unlink(self.ws.files_root, self.ws.doc(note), target, git_repo=self.ws.git_root)

    def put(self, stamp: st.Stamp) -> None:
        with self._changing():
            st.put(self.ws.vault, stamp)

    def forget(self, note: str) -> None:
        """Drop what a deleted (or renamed) note had."""
        with self.writing():
            for target in self.targets(note):
                self.unlink(note, target)
            with self._changing():
                st.forget(self.ws.vault, note)

    def one_name(self) -> dict[str, str]:
        """Bring the records of each note under git's spelling of its name. Returns the other spellings that had some, each with git's. Up to
        0.6.0, `ack` made such on a Mac (`gitx.spelled`). To the gate they were a second note, which no ack gets to now that `ack` goes by
        git's name. They are often the newer ones, so nothing of them is dropped: see `rename`."""
        with self.writing():
            if all(n.isascii() for n in {*self.bound_notes(), *self.stamps.notes()}):
                return {}
            names = {*self.bound_notes(), *st.load(self.ws.vault, as_written=True).notes()}
            others = {n: git for n, git in gitx.spelled(self.ws.git_root, self.ws.vault_rel, sorted(names)).items() if n != git}
            for n, git in others.items():
                self.rename(n, git)
        return others

    def rename(self, old: str, new: str) -> None:
        """Give a renamed note its records under its new name. A rename vouches for nothing: stamped as a new
        note, one whose code had changed came out verified. If the new name has records too, they are as a merge leaves those of two
        branches: every stamp that somebody made stays, for `stamps.vouched` to say what they come to, and every binding."""
        with self.all_or_nothing():
            for target, name in self._superseded(old, new).items():
                self.unlink(name, target)
            drift_io.rename(self.ws.files_root, self.ws.doc(old), self.ws.doc(new))
            st.rename(self.ws.vault, old, new)

    def _superseded(self, old: str, new: str) -> dict[str, str]:
        """The targets that drift.lock has under both names, each with the name whose binding goes. The one stays that the newest stamp of the
        note's text is about, or without such a stamp the one under the new name."""
        both = {*self.targets(old)} & {*self.targets(new)}
        if not both:
            return {}
        written, p = st.load(self.ws.vault, as_written=True), self.ws.vault / new
        stamps = sorted(st.of_two_names([*written.for_note(new), *written.for_note(old)]), key=lambda s: s.stamped)
        text = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
        says = st.vouched(stamps, st.note_hash(text), {}, "")[0].bindings if stamps else {}
        return {t: new if t in says and says[t].sig == self.lock[self.ws.doc(old), t] else old for t in both}

    def compact(self, code: st.Code) -> tuple[int, int]:
        """Drop superseded stamps, and the stamps and bindings of notes that are gone."""
        vault = self.ws.vault
        with self.writing():
            self.one_name()
            for note in sorted(n for n in self.bound_notes() if not (vault / n).exists()):
                for target in self.targets(note):
                    self.unlink(note, target)
            with self._changing():
                out = st.compact(vault, self.lock, self.ws.vault_rel, code)
            kept = self.stamps
            for note in sorted(self.bound_notes()):  # versions before 0.1.3 left bindings to code a note no longer names
                s = kept.latest(note)
                if s and s.note_hash == st.note_hash(st.read_note(vault, note)):
                    for target in [t for t in self.targets(note) if t not in s.bindings]:
                        self.unlink(note, target)
        return out

    def join(self) -> list[str]:
        """Settle a merge conflict in the records (`staged.join`)."""
        with self._changing():
            return staged.join(self.ws.files_root, self.ws.vault_rel)

    @contextlib.contextmanager
    def or_as_they_were(self) -> Iterator[None]:
        """For what several notes get at once: if it fails halfway, both records are put back."""
        with self._changing():
            had = {p: p.read_bytes() if p.is_file() else None for p in (self.ws.files_root / r for r in staged.records(self.ws.files_root, self.ws.vault_rel))}
            try:
                yield
            except BaseException:
                for p, data in had.items():
                    if data is None:
                        p.unlink(missing_ok=True)
                    else:
                        writer.replace_file(p, data)
                raise

    def take(self, other: Workspace) -> None:
        """Have the records of another tree in place of these, and stage them. If git doesn't take them (`drift.lock` is ignored, or
        another git command has the index), these stay: the bindings that git doesn't have are nowhere else."""
        try:
            with self.or_as_they_were():
                staged.copy_records(other.files_root, self.ws.files_root, self.ws.vault_rel)
                staged.stage_records(self.ws.git_root, self.ws.vault_rel)
        except gitx.GitError as e:
            raise gitx.GitError(f"nothing was recorded, because git can't stage the records: {e}") from e

    def stage(self) -> None:
        """`git add` them, so that the next commit has them."""
        with self.writing():
            try:
                staged.stage_records(self.ws.git_root, self.ws.vault_rel)
            except gitx.GitError as e:
                add = staged.add_command(self.ws.git_root, self.ws.vault_rel)
                raise gitx.GitError(f"the records are written, but git can't stage them: {e}\nWhen it can: {add}") from e


class SnapshotSession:
    """The staged tree as a folder of its own, for as long as the records of a commit are being made. They are made there
    (`records`), and nothing of it is in the checkout until `commit_records`: a session that ends without that leaves the
    checkout as it was.

    What a session starts from and how it ends is up to who opens it. The gate takes the records that are staged, because it
    judges what the commit contains, and drops its own when it blocks: the commit that passes makes them again. `ack` takes the
    checkout's (`seed_records_from_repo`), where there may be acks that nobody staged yet, and brings back what it acked even if other
    notes still need somebody.

    For its whole length it is one writer, so whoever opens it has the checkout's lock already: what it was opened for (which files
    are staged, whether the records are) was read under that lock too."""

    def __init__(self, checkout: RecordStore, *, seed_records_from_repo: bool):
        self._checkout, self._seed = checkout, seed_records_from_repo
        self._open: contextlib.ExitStack | None = None

    def __enter__(self) -> Self:
        ws = self._checkout.ws
        if not st.held(ws.vault):
            raise RuntimeError("a snapshot session needs the lock of the checkout: open it in `RecordStore.writing()`")
        with contextlib.ExitStack() as entering:
            root = entering.enter_context(staged.tree(ws.git_root, ws.vault_rel))
            if self._seed:
                staged.copy_records(ws.files_root, root, ws.vault_rel)
            self.ws = ws.with_files_root(root)
            self.records = RecordStore(self.ws)
            if self.ws.vault.is_dir():
                entering.enter_context(self.records.writing())  # nobody else is there, but each write would ask, and read again
            self._open = entering.pop_all()
        return self

    def commit_records(self) -> None:
        """Bring the records back to the checkout, and stage them; both or neither."""
        if self._open is None:
            raise RuntimeError("this snapshot session is over")
        self._checkout.take(self.ws)

    def discard(self) -> None:
        """Drop the copy, and with it whatever wasn't brought back."""
        if self._open is not None:
            is_open, self._open = self._open, None
            is_open.close()

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, where: TracebackType | None) -> None:
        self.discard()

