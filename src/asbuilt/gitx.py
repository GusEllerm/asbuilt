"""Git helpers: blobs at refs, the diff base for a binding, changed files."""

from __future__ import annotations

import posixpath
import re
import subprocess
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path


class GitError(RuntimeError):
    pass


def run(repo: str | Path, *args: str, check: bool = True, timeout: int = 60) -> str:
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {p.stderr.strip()}")
    return p.stdout


def paths(repo: str | Path, *args: str, timeout: float = 60) -> list[str]:
    """The paths a git command lists. `-z`, because git quotes a name with a non-ASCII letter, `"` or `\\`
    otherwise, and `"na\\303\\257ve.py"` matches no file: such a file passed the gate until 0.2.3."""
    p = subprocess.run(["git", "-C", str(repo), args[0], "-z", *args[1:]], capture_output=True, timeout=timeout)
    if p.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {p.stderr.decode(errors='replace').strip()}")
    return [x for x in p.stdout.decode("utf-8", "surrogateescape").split("\0") if x]


def git_dir(repo: str | Path) -> Path:
    """Git's own folder for this checkout: a linked worktree has another than the repository it is of. `--git-path` would give the one that
    they share, for a file that git doesn't know."""
    return Path(repo) / run(repo, "rev-parse", "--git-dir").rstrip("\n")


def tracked(repo: str | Path, path: str) -> bool:
    """Whether git's index has this file, in the checkout or not. Without `:(literal)`, `docs/[v]` finds `docs/v` too, and `:v` nothing."""
    return bool(paths(repo, "ls-files", "--", f":(literal){path}"))


def spelled(repo: str | Path, folder: str, names: Iterable[str]) -> dict[str, str]:
    """Paths in this folder that were found on the disk or typed, each with the way git writes it, which is how the records have it. On a
    Mac a file can be called `é` in two characters where git has one, and Tab completes a path with the two: `ack` then wrote records under
    a second name, and the commit was still blocked. The folder can be written either way too, so it is taken off by its depth. Git is asked
    only if there is such a name."""
    out = {n: n for n in names}
    if odd := [n for n in out if not n.isascii()]:
        folder = posixpath.normpath(folder)
        try:
            has = paths(repo, "ls-files", "--cached", "--others", "--exclude-standard", "--", f":(literal){folder}")
        except GitError:  # no repository
            return out
        depth = 0 if folder == "." else folder.count("/") + 1
        there = {p.split("/", depth)[-1] for p in has}
        composed = {unicodedata.normalize("NFC", p): p for p in there}
        out |= {n: composed.get(unicodedata.normalize("NFC", n), n) for n in odd if n not in there}
    return out


def grep(repo: str | Path, *args: str) -> list[str]:
    """The files that `git grep` finds something in (`<ref>:<path>` when it looks in a commit)."""
    p = subprocess.run(["git", "-C", str(repo), "grep", "--no-color", "-lz", *args], capture_output=True, timeout=120)
    if p.returncode > 1:  # 1: nothing found
        raise GitError(f"git grep {' '.join(args)}: {p.stderr.decode(errors='replace').strip()}")
    return [x for x in p.stdout.decode("utf-8", "surrogateescape").split("\0") if x]


def unstaged_files(repo: str | Path, *, timeout: float = 60) -> list[str]:
    """Files whose text here is not what is staged, so not what a commit would contain."""
    return paths(repo, "diff", "--name-only", "--no-renames", timeout=timeout)


def head(repo: str | Path) -> str:
    return run(repo, "rev-parse", "HEAD").strip()


def blob_at(repo: str | Path, ref: str, path: str) -> str | None:
    """File contents at `ref`, or None if it doesn't exist there."""
    # Not `git show`: it takes a missing file with a `[` in its path for a pattern that matched nothing, and succeeds.
    p = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", f"{ref}:{path}"], capture_output=True, text=True,
                       errors="replace", timeout=60)  # a bound file may be binary (an image)
    return p.stdout if p.returncode == 0 else None


def subjects(repo: str | Path) -> list[tuple[str, str, str]]:
    """The commits that HEAD has, newest first: short name, day, first line of the message. Nothing if git takes too long over it."""
    try:  # a message can be in any encoding, and with `log.showSignature` git would check every signature
        p = subprocess.run(["git", "-C", str(repo), "log", "--no-show-signature", "--format=%h %cs %s"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60)
    except subprocess.TimeoutExpired:
        return []
    return [(l[0], l[1], l[2]) for l in (line.split(" ", 2) for line in p.stdout.split("\n")) if len(l) == 3]


def staged_status(repo: str | Path) -> dict[str, str]:
    """Staged path → A, M, D or T, against HEAD (or nothing, before the first commit)."""
    base = "HEAD" if has_head(repo) else empty_tree(repo)
    out = paths(repo, "diff", "--name-status", "--no-renames", "--cached", base)
    return dict(zip(out[1::2], out[::2]))


def blobs(repo: str | Path, specs: list[str]) -> dict[str, str]:
    """The text of each `<ref>:<path>` that exists, read by one git process."""
    specs = [s for s in specs if "\n" not in s]
    if not specs:
        return {}
    p = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch"], input="\n".join(specs).encode("utf-8", "surrogateescape") + b"\n",
                       capture_output=True, timeout=120)
    out: dict[str, str] = {}
    data, at = p.stdout, 0
    for spec in specs:
        end = data.find(b"\n", at)
        if end < 0:
            break
        head = data[at:end].split(b" ")
        at = end + 1
        if len(head) != 3 or not head[2].isdigit():  # "<spec> missing"
            continue
        size = int(head[2])
        if head[1] == b"blob":
            out[spec] = data[at:at + size].decode("utf-8", "replace")
        at += size + 1
    return out


def default_branches(repo: str | Path) -> set[str]:
    """The branch others merge into: what the remote says, else what is usually called that."""
    remote = run(repo, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD", check=False).strip()
    return {remote.split("/", 1)[1]} if "/" in remote else {"main", "master", "trunk", "develop"}


_SQUASHED = re.compile(r"^commit ([0-9a-f]{40,64})$", re.M)


def merging(repo: str | Path) -> list[str]:
    """The commits being merged into HEAD, while a merge (or a `merge --squash`) waits to be committed."""
    def there(name: str) -> Path:
        return Path(repo) / run(repo, "rev-parse", "--git-path", name).strip()

    if (p := there("MERGE_HEAD")).is_file():
        return p.read_text().split()
    # A squash leaves only the message it proposes: the branch's commits, newest first.
    return _SQUASHED.findall(p.read_text(errors="replace"))[:1] if (p := there("SQUASH_MSG")).is_file() else []


def parents(repo: str | Path, commit: str) -> list[str]:
    return run(repo, "rev-parse", f"{commit}^@", check=False).split()


def between(repo: str | Path, since: str, until: str) -> set[str]:
    """`until` and what it was made from, but for what `since` was."""
    return {*run(repo, "rev-list", f"{since}..{until}", check=False).split()}


def sparse(repo: str | Path) -> bool:
    """Whether this checkout leaves out files that git tracks (`git sparse-checkout`)."""
    return run(repo, "config", "--bool", "core.sparseCheckout", check=False).strip() == "true"


def has_head(repo: str | Path) -> bool:
    return bool(run(repo, "rev-parse", "--verify", "-q", "HEAD", check=False).strip())


def empty_tree(repo: str | Path) -> str:
    """The empty tree's id in this repository's object format (SHA-1 or SHA-256)."""
    p = subprocess.run(["git", "-C", str(repo), "hash-object", "-t", "tree", "--stdin"], input="",
                       capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        raise GitError(f"git hash-object: {p.stderr.strip()}")
    return p.stdout.strip()


def changed_files(repo: str | Path, cached: bool = False, base: str = "HEAD") -> list[str]:
    # Before the first commit there is no HEAD: everything in the index is new, so compare against
    # the empty tree (the first commit of a new-vault repository must not be blocked by its own gate).
    if base == "HEAD" and not has_head(repo):
        base = empty_tree(repo)
    # --no-renames: a rename is a deletion and an addition here. Git's default lists only the new path, so
    # renaming a file that a note names passed the gate and was first caught by `verify` in CI.
    return paths(repo, "diff", "--name-only", "--no-renames", *(["--cached"] if cached else []), base)


_TO_ESCAPE = re.compile(r'[\\"\x00-\x1f\x7f]')
_ESCAPES = {"\\": "\\\\", '"': '\\"', "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}


def toml(name: str) -> str:
    """A string the way drift writes it in drift.lock, which is one of the ways TOML has. `é` stays `é`: drift stops at `\\u00e9`."""
    return '"' + _TO_ESCAPE.sub(lambda m: _ESCAPES.get(m[0], f"\\u{ord(m[0]):04X}"), name) + '"'


def lock_block(doc: str, target: str, sig: str) -> str:
    """The exact three lines drift writes for one binding."""
    return f"doc = {toml(doc)}\ntarget = {toml(target)}\nsig = {toml(sig)}"


def last_written(repo: str | Path, path: str) -> str:
    """The commit that last changed what a file says: not one that only renamed it."""
    at = "HEAD"
    while commit := run(repo, "rev-list", "-1", at, "--", path).strip():
        renames = paths(repo, "diff-tree", "-r", "-M100%", "--diff-filter=R", "--name-status", "--no-commit-id", commit)
        was = next((old for _, old, new in zip(renames[::3], renames[1::3], renames[2::3]) if new == path), None)
        if was is None:
            return commit
        path, at = was, f"{commit}^"
    return at


def blob_bytes(repo: str | Path, ref: str, path: str, *, checked_out: bool = False) -> bytes | None:
    """`blob_at`, exactly as stored; or `checked_out`, as the file would be here, after filters like git-lfs and git-crypt."""
    p = subprocess.run(["git", "-C", str(repo), "cat-file", "--filters" if checked_out else "blob", f"{ref}:{path}"], capture_output=True, timeout=60)
    return p.stdout if p.returncode == 0 else None


def diff_base(repo: str | Path, doc: str, target: str, sig: str, lock_path: str = "drift.lock") -> str | None:
    """Newest first-parent commit whose drift.lock contains this exact binding."""
    return next(diff_bases(repo, doc, target, sig, lock_path), None)


def diff_bases(repo: str | Path, doc: str, target: str, sig: str, lock_path: str = "drift.lock", *, own_only: bool = False,
               tips: Sequence[str] = ("HEAD",)) -> Iterator[str]:
    """Commits that brought this exact binding into drift.lock, newest first: on the first-parent line, then
    on the branches merged into it, those too whose version a merge left out. A merge that brings a binding in
    may hold the other branch's code, so the caller has to check that a commit's code is what the binding was
    made from. Last, any note's binding of that code: the note may have been renamed since. Not with `own_only`, for whoever asks
    when this note was bound, and not only what the code said. `tips`: where to look from, if a merge isn't committed yet.

    A plain `-S'sig = "…"'` returns the wrong commit when a sig is shared by two
    docs or recurs after a revert (review issue 4), so pickaxe the whole block
    and verify the blob really contains it.
    """
    block = lock_block(doc, target, sig)
    seen: set[str] = set()
    anybodys: list[tuple[list[str], str]] = [] if own_only else [([], block.split("\n", 1)[1])]
    for line, part in ((["--first-parent"], block), ([], block), (["--full-history"], block), *anybodys):
        for commit in run(repo, "log", *line, "--format=%H", f"-S{part}", *tips, "--", lock_path, check=False).split():
            if commit in seen:
                continue
            seen.add(commit)
            blob = blob_at(repo, commit, lock_path)
            if blob and part in blob:
                yield commit
