import subprocess
import tomllib

import pytest

from asbuilt import drift_io, gitx
from _helpers import V, _commit, _git, _note, needs_drift


def _commit_lock(repo, content, msg):
    (repo / "drift.lock").write_text(content)
    subprocess.run(["git", "-C", str(repo), "add", "drift.lock"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", msg], check=True)
    return gitx.head(repo)


def _lock(*bindings):
    return "version = 1\n\n" + "\n\n".join(f'[[bindings]]\n{gitx.lock_block(d, t, s)}' for d, t, s in bindings) + "\n"


def test_diff_base_survives_shared_and_recurring_sigs(tmp_path):
    repo = tmp_path
    run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
    run("init", "-q", "-b", "main"); run("config", "user.email", "t@t"); run("config", "user.name", "t")
    c1 = _commit_lock(repo, _lock(("a.md", "x.py#f", "aaaa")), "c1")
    c2 = _commit_lock(repo, _lock(("a.md", "x.py#f", "aaaa"), ("b.md", "x.py#f", "aaaa")), "c2")
    c3 = _commit_lock(repo, _lock(("a.md", "x.py#f", "bbbb"), ("b.md", "x.py#f", "aaaa")), "c3")
    c4 = _commit_lock(repo, _lock(("a.md", "x.py#f", "aaaa"), ("b.md", "x.py#f", "aaaa")), "c4 revert")
    assert gitx.diff_base(repo, "b.md", "x.py#f", "aaaa") == c2  # shared sig: b's own introduction
    assert gitx.diff_base(repo, "a.md", "x.py#f", "bbbb") == c3
    assert gitx.diff_base(repo, "a.md", "x.py#f", "aaaa") == c4  # recurring sig: newest introduction
    assert gitx.diff_base(repo, "a.md", "x.py#f", "zzzz") is None
    assert gitx.blob_at(repo, c1, "drift.lock").startswith("version = 1")
    assert gitx.blob_at(repo, c1, "nope") is None


ONE, TWO = "Caf\u00e9", "Cafe\u0301"


def test_a_name_is_spelled_as_git_has_it(tmp_path, monkeypatch):
    one, two = "R\u00e9.md", "Re\u0301.md"
    assert gitx.spelled(tmp_path, "v", [one, "a.md"]) == {one: one, "a.md": "a.md"}  # there is no repository
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "core.precomposeunicode", "false")  # so that git has a name as it is here, on a Mac too
    (tmp_path / ":v [1]").mkdir()
    for folder in (".", ":v [1]"):
        (tmp_path / folder / two).write_text("x")
    assert gitx.spelled(tmp_path, ":v [1]", [one, two, "b.md", "\u00e9.md"]) == {one: two, two: two, "b.md": "b.md", "\u00e9.md": "\u00e9.md"}
    _git(tmp_path, "add", "-A")
    assert gitx.spelled(tmp_path, ":v [1]", [one]) == {one: two}
    assert gitx.spelled(tmp_path, ".", [f":v [1]/{one}", one]) == {f":v [1]/{one}": f":v [1]/{two}", one: two}
    monkeypatch.setattr(gitx, "paths", lambda *a: [f"v/{one}", f"v/{two}"])  # two files, as Linux allows
    assert gitx.spelled(tmp_path, "v", [one, two]) == {one: one, two: two}
    monkeypatch.setattr(gitx, "paths", lambda *a: [f"d/{ONE}/s/{one}", f"d/{ONE}/b.md"])  # the folder has two forms as well, and git answers with its own
    for folder in (f"d/{ONE}", f"d/{TWO}", f"d/{ONE}/", f"./d/{TWO}//"):
        assert gitx.spelled(tmp_path, folder, [f"s/{two}", f"s/{one}", two]) == {f"s/{two}": f"s/{one}", f"s/{one}": f"s/{one}", two: two}, folder
    monkeypatch.setattr(gitx, "paths", lambda *a: pytest.fail("git was asked"))
    assert gitx.spelled(tmp_path, "v", ["a.md", "b/c.md"]) == {"a.md": "a.md", "b/c.md": "b/c.md"}


def test_a_file_is_tracked_by_its_name_and_not_by_a_pattern(tmp_path):
    git = lambda *a: subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True)
    git("init", "-q")
    names = ["docs/[v]/x", "docs/v*/x", ":v/x", ":(top)/x"]
    for name in (*names, "docs/v/x"):
        (tmp_path / name).parent.mkdir(parents=True)
        (tmp_path / name).write_text("x")
    git("add", "docs/v/x")
    assert gitx.tracked(tmp_path, "docs/v/x") and not any(gitx.tracked(tmp_path, n) for n in names)
    git("add", "-A")
    assert all(gitx.tracked(tmp_path, n) for n in names) and not gitx.tracked(tmp_path, "docs/?/x")


NAMES = ['a.md', 'Café "x" \\y.md', 'ends in \\', '\\"', "it's.md", "tab\there", "a\u2028b", "日本.md", "\x07 bell", "\x7f"]


@pytest.mark.unit
@pytest.mark.parametrize("name", NAMES)
def test_a_name_comes_back_from_toml_as_it_was(name):
    block = gitx.lock_block(name, name + "#T", "ab")
    assert drift_io.parse_lock(f"[[bindings]]\n{block}\n") == {(name, name + "#T"): "ab"}
    assert tomllib.loads(f"x = {gitx.toml(name)}") == {"x": name} and len(block.split("\n")) == 3


@needs_drift
def test_the_history_of_a_binding_is_found_whatever_its_names(repo):
    """`git log -S` looked for the names without TOML's backslashes, found no commit, and `check` had no diff to show."""
    note, code = 'Café "x" \\y.md', 'src/pkg/we"ird\\é.py'
    (repo / code).write_text("def odd():\n    return 1\n")
    _note(repo, "Uses `odd()`.", name=note)
    _commit(repo)
    first = gitx.head(repo)
    assert gitx.lock_block(f"{V}/{note}", f"{code}#odd", drift_io.lock(repo)[f"{V}/{note}", f"{code}#odd"]) in (repo / "drift.lock").read_text()
    (repo / code).write_text("def odd():\n    return 2\n")
    _git(repo, "commit", "-qam", "past the gate")
    sig = drift_io.lock(repo)[f"{V}/{note}", f"{code}#odd"]
    assert gitx.diff_base(repo, f"{V}/{note}", f"{code}#odd", sig) == first
    assert list(gitx.diff_bases(repo, f"{V}/{note}", f"{code}#odd", sig)) == [first]


def test_each_worktree_has_a_folder_of_its_own(tmp_path, monkeypatch):
    main, linked = (tmp_path / "main").resolve(), (tmp_path / "linked").resolve()
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _git(main, "commit", "-q", "--allow-empty", "-m", "x")
    _git(main, "worktree", "add", "-q", str(linked))
    assert gitx.git_dir(main).resolve() == main / ".git" and gitx.git_dir(linked).resolve() == main / ".git/worktrees/linked"
    monkeypatch.chdir(tmp_path)
    assert gitx.git_dir("main").is_dir()  # git says it from there, and not from here
