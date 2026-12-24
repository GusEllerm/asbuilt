"""Code that was stamped and is not where it was: what it said then, and which file has it now.

Below both `planner` (what a note binds) and `checker` (whether that still holds), which ask the same of it. Reads only.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Sequence
from pathlib import Path

from . import astdiff, drift_io, gitx, langs, stamps as st, symbols as sy
from .workspace import Workspace

Source = tuple[str, str]  # a commit, and a file's text in it
# A target, and all the hashes that a stamp has of it. Before them the note, if they are not all there is to know (`_say_it_all`).
_Checked = tuple[str, str, str, str, frozenset[tuple[str, str]]]


class CodeView:
    """The code of one tree as it is, for `stamps.vouched` to tell which of several stamps knew it, and as it was when notes were
    stamped (`stamped_source`). For one run of a command, which shares it between the notes: what it has read it doesn't read
    again, and git's history is slow to search."""

    def __init__(self, ws: Workspace):
        repo: Path = ws.files_root
        self.git_repo, self.vault_rel = ws.git_root, ws.vault_rel
        self.content: Callable[[str], bytes | None] = functools.cache(
            lambda path: (repo / path).read_bytes() if (repo / path).is_file() else None)
        self.tips: Callable[[], list[str]] = functools.cache(lambda: ["HEAD", *gitx.merging(ws.git_root)])  # what the tree was made from
        self.stamped: dict[_Checked, Source] = {}  # what a binding was made from
        self.not_found: set[tuple[str, _Checked]] = set()  # with the note: the history of another one's binding may still have it

    def _source(self, target: str) -> tuple[str, str, str | None]:
        path, _, top = target.partition("#")
        content = self.content(path) if langs.backend_for(path) else None
        return path, top, content.decode("utf-8", "replace") if content is not None else None

    def sig(self, target: str, sig: str) -> bool:
        content = self.content(target.split("#", 1)[0])
        return content is not None and drift_io.fingerprint(target, content, self.git_repo) == sig

    def deco(self, target: str, deco: str) -> bool:
        path, top, src = self._source(target)
        return bool(top) and src is not None and astdiff.decorator_hash(src, top, path=path) == deco

    def member(self, target: str, qualname: str, h: str) -> bool:
        path, _top, src = self._source(target)
        return src is not None and astdiff.member_matches(h, src, qualname, path=path)


def stamped_source(code: CodeView, doc: str, target: str, binding: st.Binding) -> Source | tuple[None, None]:
    """The commit and the text of the file as it was when the binding was made; (None, None) if this clone's
    history doesn't have it. The commit that brought the binding in is only a candidate: after a merge, a rebase or
    a squash, and in a shallow clone always, it holds later changes as well, and comparing with those made
    a real change look like none (until 0.2.3). Notes that bind the same code share what is found, if their hashes
    say all there is to know about it. So the commit may be one from before this note was stamped, or after."""
    whose = "" if _say_it_all(binding) else doc
    key = whose, target, binding.sig, binding.deco, frozenset(binding.members.items())
    if key not in code.stamped and (doc, key) not in code.not_found:
        near = () if whose else [s for (w, t, sig, *_), s in code.stamped.items() if (w, t, sig) == ("", target, binding.sig)]
        if found := next((s for s in near if _is_from(s[1], target, binding)), None) or _in_history(code.git_repo, doc, target, binding):
            code.stamped[key] = found
        else:
            code.not_found.add((doc, key))
    return code.stamped.get(key, (None, None))


def _say_it_all(binding: st.Binding) -> bool:
    """Whether a text with these hashes is as good as the one they were made from. Not if something has only drift's, which leaves out
    decorators and lines of a string, nor if one is from before 0.5: that is of a name's first definition, also where it has more."""
    hashes = [binding.members.get(q, "") for q in binding.qualnames]
    return bool(hashes) and all(":" in h and astdiff.current_tag(h) == h for h in hashes)


def _in_history(git_repo: Path, doc: str, target: str, binding: st.Binding, *, own_only: bool = False, tips: Sequence[str] = ("HEAD",)) -> Source | None:
    path = target.split("#", 1)[0]
    try:
        for base in gitx.diff_bases(git_repo, doc, target, binding.sig, own_only=own_only, tips=tips):
            raw = gitx.blob_bytes(git_repo, base, path)
            if raw is None or drift_io.fingerprint(target, raw, git_repo) != binding.sig:
                continue
            if _is_from(src := raw.decode("utf-8", "replace"), target, binding):
                return base, src
    except gitx.GitError:
        pass
    return None


def _is_from(src: str, target: str, binding: st.Binding) -> bool:
    """Whether a text with drift's fingerprint of a binding has the rest of it as well. That leaves out decorators, and lines that a
    string constant got."""
    path, _, top = target.partition("#")
    return (not top or astdiff.decorator_hash(src, top, path=path) == binding.deco) \
        and all(astdiff.member_matches(h, src, q, path=path, first=True) for q, h in binding.members.items() if ":" in h)


def moves(code: CodeView, doc: str, target: str, binding: st.Binding, idx: Callable[[], sy.SymbolIndex]) -> dict[str, str | None]:
    """An anchor whose code is gone from its file: where each top-level name it stands for is now, with the code
    that was stamped (the run-1 'split server.py' case; a renamed component file), or None. A file that had the
    same code when the note was last stamped is no destination: then one of two copies was removed.

    What the anchor stands for beside those names is in it too: the file as a whole (""), and a name without a hash. That is where
    the names are if everything that was stamped is there, as when a file is only renamed. Otherwise it is None: a constant of a
    deleted file that is in another one now doesn't mean that the file is."""
    old_path, _, top = target.partition("#")
    git_repo = code.git_repo

    @functools.cache
    def bound() -> str | None:
        """The commit that bound this note to it. Another note's says nothing of what else there was when this one was stamped."""
        return (_in_history(git_repo, doc, target, binding, own_only=True, tips=code.tips()) or (None, ""))[0]

    @functools.cache
    def before(name: str) -> list[str]:
        """Commits in which the note was right about where this name is: the last one, and in a merge that isn't committed yet the last one
        of the other branch too."""
        def there(commit: str) -> bool:
            src = gitx.blob_at(git_repo, commit, old_path)  # one that can't be read may have it
            return src is not None and (astdiff.symbol_source(src, name, path=old_path) is not None or not astdiff.parses(src, path=old_path))

        def last(tip: str) -> list[str]:
            """The one at `tip`, if it is there. Otherwise the one that bound the note, and the last one since that stamped it, on each branch
            that was merged: an edit of the note, or an ack, can leave drift.lock as it is. If a commit stamped it and took the code away, the
            one before that, unless it bound the note to where the code is now. If history doesn't say when the note was bound, `tip` too: what another file hasn't there has arrived since, and
            what it has may be a copy."""
            if there(tip) or (first := bound()) is None:
                return [tip]
            right, earlier = [first], set[str]()
            for commit in st.changes(git_repo, code.vault_rel, doc.removeprefix(f"{code.vault_rel}/"), first, tip):
                if commit in earlier:
                    continue
                if there(commit):
                    right.append(commit)
                    earlier |= gitx.between(git_repo, first, commit)
                elif gitx.lock_block(doc, target, binding.sig) in (gitx.blob_at(git_repo, commit, "drift.lock") or ""):
                    right += filter(there, gitx.parents(git_repo, commit))
            return right

        return [commit for tip in code.tips() for commit in last(tip)]

    def has(src: str | None, path: str, members: dict[str, str]) -> bool:
        for q, h in members.items():
            if astdiff.covers_first_only(h, src, q, path=path):  # that hash can't tell, so the text it was made from has to
                was = stamped_source(code, doc, target, binding)[1]
                if was is None or astdiff.member_hash(was, q, path=old_path) != astdiff.member_hash(src, q, path=path):
                    return False
            elif not astdiff.member_matches(h, src, q, path=path):
                return False
        return True

    def has_all(path: str) -> bool:
        """Whether it has the whole of what was stamped, but for comments and formatting."""
        now = code.content(path)
        if now is None:
            return False
        if drift_io.fingerprint(f"{path}#{top}" if top else path, now, git_repo) == binding.sig:
            return True
        whole = None if top else langs.whole_file(path)
        was = stamped_source(code, doc, target, binding)[1] if whole else None
        return whole is not None and was is not None and (h := whole.file_hash(old_path, was)) is not None \
            and h == whole.file_hash(path, now.decode("utf-8", "replace"))

    def had(commit: str, path: str, members: dict[str, str]) -> bool:
        """Whether a file may have had the same code: one that can't be read may."""
        src = gitx.blob_at(git_repo, commit, path)
        return src is not None and (has(src, path, members) or not astdiff.parses(src, path=path))

    tops = [top] if top else sorted({q.split(".", 1)[0] for q in binding.members})
    out: dict[str, str | None] = {}
    left = code.content(old_path)
    if left is not None and langs.backend_for(old_path) and not astdiff.parses(left.decode("utf-8", "replace"), path=old_path):
        return out | dict.fromkeys(tops)  # drift may not find in it what is there, so nothing says that it is gone
    for name in tops:
        members = {q: h for q, h in binding.members.items() if q == name or q.startswith(name + ".")}
        out[name] = next((c.path for c in idx().by_qualname(name) if c.path != old_path and c.qualname == name
                          and has(idx().read(c.path), c.path, members)
                          and not any(had(at, c.path, members) for at in before(name))), None)
    if rest := [q for q in binding.qualnames if q not in binding.members]:
        there = set(out.values())
        dest = there.pop() if len(there) == 1 else None
        out |= dict.fromkeys(rest, dest if dest and has_all(dest) else None)
    return out
