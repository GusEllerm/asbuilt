"""`"untouched": "ask"`: a commit that edits a note and changes code stops once, for the lines that the edit left and that name that code."""

import json
import locale
import re
import subprocess

import pytest

from asbuilt import checker as ck, drift_io, gitx, stamps as st, workspace, writer
from asbuilt.hooks import pre_commit
from _helpers import STAMPS, V, _ack, _commit, _git, _hook, _note, _real, _state, _sub, _verify

STORE = '''class Store:
    size = 1

    def load(self):
        return 1

    def save(self):
        return 2


def sweep(store):
    return store
'''
A, STORE_PY = "src/pkg/a.py", "src/pkg/store.py"
NOTE = """`foo()` gives back what it gets.

- `foo()` takes one argument.
- `bar()` takes one too.

The end is about `foo()` as well."""  # on lines 3, 5, 6 and 8


def _settings(repo, **more):
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "untouched": "ask", **more}))


@pytest.fixture
def asks(repo):
    """N names `foo` in three blocks. M is about a class."""
    _settings(repo)
    (repo / STORE_PY).write_text(STORE)
    _note(repo, NOTE)
    _note(repo, "`Store.load` gives 1.\n\n`Store.save` gives 2.\n\n`sweep()` keeps it.", "M.md")
    for name in ("A.md", "B.md"):
        (repo / V / name).unlink()
    _commit(repo)
    return repo


def _marker(repo):
    return gitx.git_dir(repo) / "asbuilt-untouched.json"


def _stops(repo, capsys, *paths):
    """The lines that a commit stops for, by note; none if it passes. It is made then."""
    capsys.readouterr()
    _git(repo, "add", *(paths or ("-A",)))
    rc = pre_commit.main()
    out = capsys.readouterr().out
    assert rc == ("commit stopped, once" in out), out
    if not rc:
        _git(repo, "commit", "-qm", "x")
        assert not _marker(repo).exists()
    return _lines(out) if rc else {}


def _lines(out):
    said = next((l for l in out.splitlines() if "code that this commit changes" in l), "")
    return {note: [int(n) for n in re.findall(r"\d+", ns)] for ns, note in re.findall(r"[Ll]ines? ([\d, and]+) of (\S+?\.md)", said)}


# --- when it stops

def test_a_commit_stops_once_for_the_lines_that_an_edit_left(asks, capsys):
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    before = [(asks / p).read_bytes() for p in ("drift.lock", STAMPS)]
    _git(asks, "add", "-A")
    assert pre_commit.main() == 1
    assert capsys.readouterr().out == (
        "asbuilt: commit stopped, once. Lines 5 and 8 of N.md name code that this commit changes, and your edit left them as they were.\n\n"
        "Check each of them against the code as it is now. Correct what is wrong and `git add` the note, and leave what is right as it is. "
        "Then commit again, also if nothing was wrong.\n")
    assert [(asks / p).read_bytes() for p in ("drift.lock", STAMPS)] == before and _marker(asks).exists()
    assert gitx.run(asks, "status", "--porcelain").split() == ["M", f"{V}/N.md", "M", A]  # nothing of it is where git looks
    _commit(asks)
    assert "asbuilt: stamped notes in this commit: N.md" in capsys.readouterr().out and not _marker(asks).exists()
    assert _state(asks, "N.md").state == ck.FRESH and _verify() == 0


@pytest.mark.parametrize("settings", [{}, {"untouched": "pass"}, {"untouched": None}])
def test_a_project_that_does_not_ask_gets_no_stop_and_no_other_work(asks, settings, monkeypatch, capsys):
    (asks / ".asbuilt/config.json").write_text(json.dumps({"vault": V, **settings}))
    _commit(asks)
    ran, ask = [], drift_io.check_json
    monkeypatch.setattr(drift_io, "check_json", lambda *a, **kw: ran.append(a) or ask(*a, **kw))
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    capsys.readouterr()
    _commit(asks)
    assert capsys.readouterr().out == "asbuilt: stamped notes in this commit: N.md\n" and len(ran) == 1 and not _marker(asks).exists()
    _sub(asks, A, "return x + 1", "return x + 2")
    _git(asks, "commit", "-qam", "past the gate")  # which N waits on: that is looked at in any project
    _sub(asks, A, "return x + 2", "return x + 3")
    _sub(asks, f"{V}/N.md", "adds one", "adds three")
    capsys.readouterr()
    _commit(asks)
    out = capsys.readouterr().out
    assert "N.md was waiting on src/pkg/a.py#foo" in out and not _lines(out) and "stopped" not in out


def test_drift_runs_once_more_and_only_if_code_and_a_stamped_note_change(asks, monkeypatch):
    ran, ask = [], drift_io.check_json
    monkeypatch.setattr(drift_io, "check_json", lambda *a, **kw: ran.append(a) or ask(*a, **kw))

    def runs():
        ran.clear()
        _git(asks, "add", "-A")
        pre_commit.main()
        return len(ran)
    (asks / V / "Dated.md").write_text(f"---\nasbuilt: snapshot\n---\n# N\n\n{NOTE}\n")
    _commit(asks)
    _sub(asks, f"{V}/N.md", "The end", "This")
    assert runs() == 0  # no code
    _git(asks, "commit", "-qm", "x")
    _sub(asks, STORE_PY, "size = 1", "size = 2")
    _sub(asks, f"{V}/Dated.md", "The end", "This")
    assert runs() == 1  # for M, which names the class; nothing in a dated record has to be true
    _git(asks, "commit", "-qm", "x")
    _sub(asks, A, "return y", "return y + 1")
    _note(asks, "`bar()` adds one.", "New.md")
    assert runs() == 1  # which N is stopped for; New has nothing that was left
    _sub(asks, f"{V}/N.md", "`bar()` takes one too.", "`bar()` adds one.")
    assert runs() == 2


def test_code_that_an_earlier_commit_changed_is_no_part_of_the_question(asks, capsys):
    _note(asks, "`foo()` gives back what it gets.\n\n`sweep()` keeps it.\n\nThe end.", "Both.md")
    _commit(asks)
    _sub(asks, STORE_PY, "return store", "return [store]")
    _git(asks, "commit", "-qam", "past the gate")
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/Both.md", "The end.", "The very end.")
    _ack(asks, "N.md")
    assert _stops(asks, capsys) == {"Both.md": [3]}
    assert pre_commit.main() == 0
    assert "Both.md was waiting on src/pkg/store.py#sweep" in capsys.readouterr().out


def test_the_settings_that_are_staged_count(asks, capsys):
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    _git(asks, "add", "-A")
    _settings(asks, untouched="pass")  # not in the commit
    assert _stops(asks, capsys, f"{V}/N.md") == {"N.md": [5, 8]}
    _git(asks, "add", ".asbuilt/config.json")
    assert pre_commit.main() == 0


def test_notes_that_are_new_dated_or_out_of_scope_are_not_asked_about(asks, capsys):
    _settings(asks, snapshot_globs=["Log*"], ignore_paths=[f"{V}/Out*"])
    for name in ("Log.md", "Out.md"):
        _note(asks, NOTE, name)
    _commit(asks)
    _sub(asks, A, "return x", "return x + 1")
    for name in ("Log.md", "Out.md"):
        _sub(asks, f"{V}/{name}", "takes one argument", "takes one argument, x")
    _note(asks, NOTE, "New.md")
    _ack(asks, "N.md")
    assert _stops(asks, capsys) == {}


def test_a_note_that_becomes_a_dated_record_and_one_that_was_one(asks, capsys):
    dated = "---\nasbuilt: snapshot\n---\n"
    (asks / V / "Was.md").write_text(f"{dated}# N\n\n{NOTE}\n")
    _commit(asks)
    _sub(asks, A, "return x", "return x + 1")
    (asks / V / "Was.md").write_text(f"# N\n\n{NOTE} More.\n")
    (asks / V / "N.md").write_text(f"{dated}# N\n\n{NOTE} More.\n")
    assert _stops(asks, capsys) == {}  # the one says nothing any more, and nobody ever checked the other
    _sub(asks, A, "return x + 1", "return x + 2")
    for name in ("Was.md", "N.md"):
        _sub(asks, f"{V}/{name}", "More.", "Much more.")
    assert _stops(asks, capsys) == {"Was.md": [3, 5]}


def test_the_first_commit_of_a_repository(tmp_path, monkeypatch, capsys):
    for p, text in ((".asbuilt/config.json", json.dumps({"vault": V, "untouched": "ask"})), (f"{V}/N.md", NOTE), (A, "def foo(x):\n    return x\n")):
        (tmp_path / p).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / p).write_text(text)
    _git(tmp_path, "init", "-q", "-b", "main")
    monkeypatch.chdir(tmp_path)
    _commit_unmade(tmp_path)
    _sub(tmp_path, A, "return x", "return x + 1")  # the records are staged by now, and there still is no commit
    _sub(tmp_path, f"{V}/N.md", "takes one argument", "takes one argument, x")
    capsys.readouterr()
    _commit_unmade(tmp_path)
    assert "stopped" not in capsys.readouterr().out


def _commit_unmade(repo):
    _git(repo, "add", "-A")
    assert pre_commit.main() == 0


def test_the_other_lines_of_a_table_and_a_code_block(asks, capsys):
    _note(asks, "| what | gives |\n|---|---|\n| `foo()` | x |\n| `bar()` | y |\n| `foo()` again | x |\n\n```\n`foo()` in here\n```")
    _commit(asks)
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "| `foo()` | x |", "| `foo()` | x + 1 |")
    assert _stops(asks, capsys) == {"N.md": [7, 10]}
    assert _stops(asks, capsys) == {}


def test_code_that_is_gone_or_arrives(asks, capsys):
    """The one is a broken anchor, the other a claim that expired."""
    _note(asks, "There is no export yet, until `run_export()`.\n\n`bar()` gives y.\n\nMore.")
    _commit(asks)
    (asks / A).write_text("def foo(x):\n    return x\n\n\ndef run_export():\n    return 1\n")
    _sub(asks, f"{V}/N.md", "More.", "Much more.")
    assert _stops(asks, capsys) == {"N.md": [3, 5]}
    (asks / A).unlink()
    assert _stops(asks, capsys) == {"N.md": [5]}  # other code than it stopped for, and `run_export` isn't in it
    assert [x[3] for x in json.loads(_marker(asks).read_text())["shown"]] == [""]


# --- when it stops again

def test_a_partial_answer_passes(asks, capsys):
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    assert _stops(asks, capsys) == {"N.md": [5, 8]}
    _sub(asks, f"{V}/N.md", "- `foo()` takes one argument.", "- `foo()` takes a number.\n- And that is all.\n- Really.")  # the last is on line 10 now
    assert _stops(asks, capsys) == {}


def test_other_code_or_another_note_stops_it_again(asks, capsys):
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    assert _stops(asks, capsys) == {"N.md": [5, 8]}
    _sub(asks, A, "return x + 1", "return x + 2")
    assert _stops(asks, capsys) == {"N.md": [5, 8]}
    _sub(asks, STORE_PY, "return 1", "return 3")
    _sub(asks, f"{V}/M.md", "keeps it", "is kept")
    assert _stops(asks, capsys) == {"M.md": [3], "N.md": [5, 8]}
    _git(asks, "restore", "--staged", f"{V}/M.md", STORE_PY)
    assert _stops(asks, capsys, f"{V}/N.md") == {}  # less than what it stopped for
    assert _stops(asks, capsys) == {"M.md": [3]}  # which was for another commit


def test_the_name_is_part_of_what_it_stopped_for(asks, capsys):
    """`Store.load` and `Store.save` are one target in one file."""
    _sub(asks, STORE_PY, "return 1", "return 3")
    _sub(asks, STORE_PY, "return 2", "return 4")
    _sub(asks, f"{V}/M.md", "gives 2", "gives 4")
    assert _stops(asks, capsys) == {"M.md": [3]}
    _sub(asks, f"{V}/M.md", "gives 4", "gives 2")
    _sub(asks, f"{V}/M.md", "gives 1", "gives 3")
    assert _stops(asks, capsys) == {"M.md": [5]}


def test_the_file_is_part_of_what_it_stopped_for(asks, capsys):
    """Two files with the same text."""
    note = "`one/run.py#go` gives 1.\n\n`two/run.py#go` gives 1.\n\nThe end."
    files = ["src/pkg/one/run.py", "src/pkg/two/run.py"]
    for f in files:
        (asks / f).parent.mkdir()
        (asks / f).write_text("def go():\n    return 1\n")
    _note(asks, note)
    _commit(asks)
    for f in files:
        _sub(asks, f, "return 1", "return 2")
    _note(asks, note.replace("one/run.py#go` gives 1", "one/run.py#go` gives 2"))
    assert _stops(asks, capsys) == {"N.md": [5]}
    _note(asks, note.replace("two/run.py#go` gives 1", "two/run.py#go` gives 2"))
    assert _stops(asks, capsys) == {"N.md": [3]}


def test_what_is_not_staged_is_no_reason_to_stop_again(asks, capsys):
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    assert _stops(asks, capsys) == {"N.md": [5, 8]}
    _sub(asks, A, "return x + 1", "return x + 2")
    _sub(asks, f"{V}/N.md", "The end", "This")
    assert pre_commit.main() == 0


def test_it_was_told_on_top_of_that_commit(asks, capsys):
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    assert _stops(asks, capsys) == {"N.md": [5, 8]}
    _git(asks, "commit", "-q", "--allow-empty", "--only", "-m", "another")
    assert _stops(asks, capsys) == {"N.md": [5, 8]}
    assert _stops(asks, capsys) == {}


@pytest.mark.parametrize("text", ["", "{", "[]", "3", "null", '"x"', "{}", '{"head": "HEAD"}', '{"head": "HEAD", "shown": null}', '{"head": "HEAD", "shown": 3}',
                                  '{"head": "HEAD", "shown": [3]}', '{"head": "HEAD", "shown": [[["a"]]]}', '{"head": "HEAD", "shown": "all"}', "\xff",
                                  "[" * 100_000])
def test_a_marker_that_says_nothing_is_as_none(asks, text, capsys):
    _marker(asks).write_bytes(text.replace("HEAD", gitx.head(asks)).encode("latin-1"))
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    assert _stops(asks, capsys) == {"N.md": [5, 8]}
    assert _stops(asks, capsys) == {}


def test_a_marker_that_cannot_be_written_does_not_stop_the_commit_for_ever(asks, monkeypatch, capsys):
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    _git(asks, "add", "-A")
    real = writer.replace_file

    def full(path, data):
        if path.name == "asbuilt-untouched.json":
            raise OSError(28, "No space left on device")
        real(path, data)
    monkeypatch.setattr(writer, "replace_file", full)
    capsys.readouterr()
    assert pre_commit.main() == 0
    out = capsys.readouterr().out
    assert _lines(out) == {"N.md": [5, 8]} and "isn't stopped for them, because" in out and "No space left on device" in out
    assert "asbuilt: stamped notes in this commit: N.md" in out
    _git(asks, "commit", "-qm", "x")
    assert _verify() == 0


def test_a_folder_where_the_marker_belongs(asks, capsys):
    _marker(asks).mkdir()
    (_marker(asks) / "x").write_text("x")
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    _git(asks, "add", "-A")
    assert pre_commit.main() == 0 and "isn't stopped for them" in capsys.readouterr().out and (_marker(asks) / "x").exists()


def test_a_commit_that_fails_after_the_gate_passed_is_not_stopped_again(asks, capsys):
    """Another hook can still stop it. The note has its stamp by then."""
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    assert _stops(asks, capsys) == {"N.md": [5, 8]}
    assert pre_commit.main() == 0 and not _marker(asks).exists()
    assert _stops(asks, capsys) == {}


def test_records_that_cannot_be_brought_back_leave_the_marker(asks, monkeypatch, capsys):
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    assert _stops(asks, capsys) == {"N.md": [5, 8]}

    def full(self):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(workspace.SnapshotSession, "commit_records", full)
        assert pre_commit.main() == 1 and _marker(asks).exists()
    assert _stops(asks, capsys) == {}


# --- which lines

@pytest.mark.parametrize("old, new, lines", [
    ("- `foo()` gives back what it gets.\n- `bar()` too.", "- `foo()` takes a number.\n- `foo()` gives back what it gets.\n- `bar()` too.", [4]),
    ("- `foo()` is one.\n- `foo()` is short.", "- `foo()` takes a number.\n- `foo()` is one.\n- `foo()` is short.", [4, 5]),
])
def test_a_new_line_in_the_place_of_an_old_one_does_not_hide_it(asks, old, new, lines, capsys):
    _note(asks, old)
    _commit(asks)
    _sub(asks, A, "return x", "return x + 1")
    _note(asks, new)
    assert _stops(asks, capsys) == {"N.md": lines}


def test_frontmatter_that_grew_does_not_hide_a_line(asks, capsys):
    (asks / V / "M.md").write_text("---\ntype: note\nsummary: what `foo()` does\n---\n\n`foo()` gives x.\n")
    _commit(asks)
    _sub(asks, A, "return x", "return x + 1")
    (asks / V / "M.md").write_text("---\ntype: note\ntags:\n  - code\nstatus: active\nsummary: what `foo()` does\n---\n\n`foo()` gives x.\n\nMore.\n")
    _ack(asks, "N.md")
    assert _stops(asks, capsys) == {"M.md": [9]}


def test_the_commit_that_makes_a_note_utf8_again(asks, capsys):
    text = "# N\n\n`foo()` gives back what it gets.\n\nThat is naïve.\n"
    (asks / V / "N.md").write_text(text, encoding="utf-8")
    _commit(asks)
    (asks / V / "N.md").write_bytes(text.encode("latin-1"))
    _git(asks, "commit", "-qam", "past the gate")
    (asks / V / "N.md").write_text(text, encoding="utf-8")
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "naïve.", "naïve, too.")
    assert _stops(asks, capsys) == {"N.md": [3]}


def test_letters_beyond_ascii_are_read_alike_in_any_locale(asks, capsys):
    _note(asks, "Naïve — `foo()` gives back what it gets.\n\nThe end.")
    _commit(asks)
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "The end.", "The very end.")
    before = locale.setlocale(locale.LC_CTYPE)
    try:
        locale.setlocale(locale.LC_CTYPE, "en_US.ISO8859-1")
    except locale.Error:
        pytest.skip("this machine has no other locale")
    try:
        assert _stops(asks, capsys) == {"N.md": [3]}
    finally:
        locale.setlocale(locale.LC_CTYPE, before)


def test_the_line_about_a_sibling_is_not_asked_about(asks, capsys):
    """`Store.load` and `Store.save` are one target for drift."""
    _sub(asks, STORE_PY, "return 2", "return 3")
    _sub(asks, f"{V}/M.md", "gives 2", "gives 3")
    assert _stops(asks, capsys) == {}
    _sub(asks, STORE_PY, "return 1", "return 4")
    _sub(asks, f"{V}/M.md", "`sweep()` keeps it", "`sweep()` keeps what it gets")
    assert _stops(asks, capsys) == {"M.md": [3]}


def test_a_method_that_arrives_says_nothing_about_the_others(asks, capsys):
    """They are one target for drift."""
    _note(asks, "`Store.load()` gives 1.\n\nThere is no export until `Store.export()`.\n\nThe end.")
    _commit(asks)
    _sub(asks, STORE_PY, "    def save", "    def export(self):\n        return 3\n\n    def save")
    _sub(asks, f"{V}/N.md", "The end", "This")
    assert _stops(asks, capsys) == {"N.md": [5]}
    assert _stops(asks, capsys) == {}


def test_a_name_and_a_longer_one_that_ends_like_it(asks, capsys):
    """In files where drift knows no names, all of them are one target."""
    (asks / "package.json").write_text('{"name": "a", "author": {"name": "b"}}\n')
    (asks / "src/store.tsx").write_text("export function save() { return <b>1</b> }\n\nexport class Shop {\n  save() { return 2 }\n}\n")
    _note(asks, "`package.json#name` is a.\n\n`package.json#author.name` is b.\n\n`src/store.tsx#save` gives 1.\n\n`Shop.save()` gives 2.\n\nThe end.")
    _commit(asks)
    _sub(asks, "package.json", '"a"', '"c"')
    _sub(asks, "src/store.tsx", "<b>1</b>", "<b>3</b>")
    _sub(asks, f"{V}/N.md", "The end", "This")
    assert _stops(asks, capsys) == {"N.md": [3, 7]}
    assert _stops(asks, capsys) == {}
    _sub(asks, "package.json", '"b"', '"d"')
    _sub(asks, "src/store.tsx", "return 2", "return 4")
    _sub(asks, f"{V}/N.md", "This", "The end")
    assert _stops(asks, capsys) == {"N.md": [5, 9]}


@pytest.mark.parametrize("b, how", [("return y  # as it is", "a comment"), ("return y", "a member that the note doesn't name")])
def test_a_line_whose_code_did_not_change_is_not_asked_about(asks, b, how, capsys):
    """Another finding about the same note needs somebody, and this one doesn't."""
    _note(asks, "`foo()` gives x.\n\n`bar()` gives y.\n\n`Store` holds it.")
    _commit(asks)
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, A, "return y", b)
    _sub(asks, STORE_PY, "return 2", "return 3")
    _sub(asks, f"{V}/M.md", "gives 2", "gives 3")
    _sub(asks, f"{V}/N.md", "gives x", "gives x + 1")
    assert _stops(asks, capsys) == {}


@pytest.mark.parametrize("versions", ["pass", "ask"])
def test_other_versions_of_actions_count_as_the_project_says(asks, versions, capsys):
    ci = asks / ".github/workflows/ci.yml"
    ci.parent.mkdir(parents=True)
    ci.write_text("jobs:\n  a:\n    steps:\n      - uses: actions/checkout@v4\n")
    _settings(asks, action_versions=versions)
    _note(asks, "`foo()` gives x.\n\n`.github/workflows/ci.yml` runs it.")
    _commit(asks)
    _sub(asks, ".github/workflows/ci.yml", "@v4", "@v5")
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives x", "gives x + 1")
    assert _stops(asks, capsys) == ({"N.md": [5]} if versions == "ask" else {})


def test_a_summary_in_the_frontmatter_is_not_asked_about(asks, capsys):
    (asks / V / "M.md").write_text("---\nsummary: what `Store.save` does\n---\n`Store.save` gives 2.\n\n`Store.load` gives 1.\n")
    _commit(asks)
    _sub(asks, STORE_PY, "return 2", "return 3")
    _sub(asks, f"{V}/M.md", "`Store.save` gives 2.", "It gives 3.")  # and the name is only up there now
    assert _stops(asks, capsys) == {}


def _found(note, bindings, mentions, target, qualname, kind="body"):
    """`finding_lines` for a note with these names bound under a target."""
    stamp = st.Stamp("N.md", "", {target: st.Binding("", "", bindings)}, {target: mentions}, [], "", "", "")
    everywhere = sorted({n for n, l in enumerate(note.splitlines(), 1) for raw, _ in mentions if f"`{raw}`" in l})
    return ck.finding_lines(note, stamp, ck.Finding(target, target.split("#")[0], qualname, kind, None, None, everywhere, None))


@pytest.mark.unit
@pytest.mark.parametrize("bound, said, qualname, lines", [
    (["Store.load", "Store.save"], ["Store.load", "Store.save()", "save(x)"], "Store.save", [2, 3]),
    (["Store", "Store.load"], ["Store", "Store.load", "store.py#Store", "src/pkg/store.py#Store.load"], "Store", [1, 3]),
    (["Store.load", "Store.save"], ["store.load()", "store.save()", "pkg.store.Store.save"], "Store.save", [2, 3]),  # as an instance is called
    (["Box.Lid.open", "Box.open"], ["Box.Lid.open", "Lid.open", "Box.open", "open()"], "Box.open", [3, 4]),
    (["Header", "Header.title"], ["Header.tsx", "Header.title", "<Header />"], "Header", [1, 3]),  # a path, for the default export
    (["config", "config.theme.color"], ["siteConfig", "siteConfig.theme.color"], "config", [1]),  # its other name
    (["config", "config.theme.color"], ["siteConfig", "siteConfig.theme.color"], "config.theme.color", [2]),
    (["Header.title"], ["Page"], "Header.title", [1]),  # none that says so: then all of them
    # What has more of a name is about that one. `save()` alone can be either.
    (["save", "Store.save"], ["save()", "Store.save()", "pkg.store.Store.save"], "save", [1]),
    (["save", "Store.save"], ["save()", "Store.save()", "pkg.store.Store.save"], "Store.save", [1, 2, 3]),
    (["save", "Store.save"], ["Store.save()", "store.save()"], "save", [2]),  # of a module,
    (["save", "Store.save"], ["Store.save()", "store.save()"], "Store.save", [1, 2]),  # or as an instance is called
    ([], ["Store"], "Store", [1]),
])
def test_the_lines_of_one_name_among_those_of_a_target(bound, said, qualname, lines):
    note = "\n".join(f"`{raw}` is here." for raw in said)
    target = f"src/x.ts#{(bound or said)[0].split('.')[0]}"
    assert _found(note, bound, [[raw, n] for n, raw in enumerate(said, 1)], target, qualname) == lines


@pytest.mark.unit
@pytest.mark.parametrize("path, bound, qualname, lines", [
    ("src/Base.astro", ["default", "jsonLd"], "default", [1]), ("src/Base.astro", ["default", "jsonLd"], "jsonLd", [2]),
    ("src/Path.tsx", ["Path", "jsonLd"], "Path", [1]), ("src/Path.tsx", ["Path", "jsonLd"], "jsonLd", [2]),
    ("src/Lift/index.tsx", ["Lift", "jsonLd"], "Lift", [1]),
    ("src/lift-up.tsx", ["Lift", "jsonLd"], "Lift", [1, 2]),  # that this is what it exports by default, nothing here says
    ("package.json", ["name", "jsonLd"], "jsonLd", [2]),
])
def test_a_path_stands_for_what_its_file_exports_by_default(path, bound, qualname, lines):
    """drift knows no names in some files, and then the target is the file."""
    note = f"`{path}` is here.\n`jsonLd` too."
    assert _found(note, bound, [[path, 1], ["jsonLd", 2]], path, qualname) == lines


@pytest.mark.unit
def test_keys_with_the_same_last_part_are_told_apart():
    said = ["package.json#scripts.build", "package.json#config.build"]
    note = "\n".join(f"`{raw}`" for raw in said)
    assert _found(note, ["scripts.build", "config.build"], [[raw, n] for n, raw in enumerate(said, 1)], "package.json", "config.build") == [2]


@pytest.mark.unit
@pytest.mark.parametrize("qualname, lines", [("name", [1]), ("author.name", [2]), ("json", [3])])
def test_a_key_is_not_the_one_below_another_nor_the_end_of_a_path(qualname, lines):
    said = ["package.json#name", "package.json#author.name", "package.json#json", "package.json"]
    note = "\n".join(f"`{raw}`" for raw in said)
    assert _found(note, ["name", "author.name", "json"], [[raw, n] for n, raw in enumerate(said, 1)], "package.json", qualname) == lines


@pytest.mark.unit
def test_only_what_is_between_single_backticks_is_a_mention():
    note = "`foo()` is here.\n``foo()`` isn't.\n```foo()``` neither."
    assert _found(note, ["foo"], [["foo()", 1]], "src/a.py#foo", "foo") == [1]


@pytest.mark.unit
@pytest.mark.parametrize("kind, qualname", [("anchor-missing", "Store.save"), (ck.MOVED_FROM_NAMED, "Store.save"),
                                            ("file", "Store.save"), ("file", "")])
def test_a_finding_about_the_whole_target_has_all_its_lines(kind, qualname):
    note = "---\nsummary: of `Store.save`\n---\n`Store.load`\n\n`Store.save`\n"
    raws = [["Store.load", 4], ["Store.save", 6]]
    assert _found(note, ["Store.load", "Store.save"], raws, "src/x.py#Store", qualname, kind) == [4, 6]
    assert _found(note, ["Store.load", "Store.save"], raws, "src/x.py#Store", "Store.save") == [6]


@pytest.mark.unit
def test_what_arrives_is_about_the_line_that_waited_for_it():
    note = "---\nsummary: none until `Store.export()`\n---\n`Store.load()` gives 1.\n\nNo export until `Store.export()`."
    stamp = st.Stamp("N.md", "", {"src/x.py#Store": st.Binding("", "", ["Store.load"])}, {"src/x.py#Store": [["Store.load()", 4]]}, [], "", "", "")
    assert ck.finding_lines(note, stamp, ck.Finding("src/x.py#Store", "src/x.py", "Store.export", ck.ARRIVED, None, None, [2, 6], None)) == [6]


# --- beside what the gate does anyway

def test_notes_that_were_not_edited_come_first(asks, capsys):
    _note(asks, "`foo()` is old.", "Old.md")
    _commit(asks)
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    _commit(asks, blocked=True)
    out = capsys.readouterr().out
    assert "commit blocked" in out and "Old.md" in out and "stopped, once" not in out and not _marker(asks).exists()
    _ack(asks, "Old.md")
    assert _stops(asks, capsys) == {"N.md": [5, 8]}
    assert _stops(asks, capsys) == {}


def test_a_branch_that_is_asked_once_is_told_and_not_stopped(asks, capsys):
    _settings(asks, gate="branch")
    _commit(asks)
    _git(asks, "checkout", "-qb", "side")
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, STORE_PY, "return 1", "return 3")  # M waits, and would block the commit on `main`
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    capsys.readouterr()
    _commit(asks)
    out = capsys.readouterr().out
    assert ("asbuilt: lines 5 and 8 of N.md name code that this commit changes, and your edit left them as they were. "
            "Check each of them against the code as it is now.\n") in out and "stopped" not in out and not _marker(asks).exists()
    assert "1 note to reconcile before this branch merges (edit, or `asbuilt ack`): M.md" in out
    _git(asks, "checkout", "-q", "main")
    _sub(asks, A, "return x", "return x + 2")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds two")
    assert _stops(asks, capsys) == {"N.md": [5, 8]}


def test_a_check_that_could_not_run_stops_it_before_anything_is_stamped(asks, monkeypatch, capsys):
    """`M.md` has nothing to do with the code that changes, so without the question nobody would have asked drift."""
    _sub(asks, A, "return y", "return y + 1")
    _ack(asks, "N.md")
    _sub(asks, f"{V}/M.md", "keeps it", "is kept")
    _git(asks, "add", "-A")
    with monkeypatch.context() as m:
        m.setattr(drift_io, "check_json", lambda *a, **kw: (_ for _ in ()).throw(drift_io.DriftError("drift check: bad JSON")))
        m.setattr(pre_commit, "_stamp_staged_notes", lambda *a: pytest.fail("a note was stamped"))
        capsys.readouterr()
        assert pre_commit.main() == 1 and "could not run (drift check: bad JSON)" in capsys.readouterr().out and not _marker(asks).exists()
    _commit(asks)


def test_a_check_of_what_a_note_waited_on_that_could_not_run_stops_it_in_any_project(asks, monkeypatch, capsys):
    _settings(asks, untouched="pass")
    _commit(asks)
    _sub(asks, A, "return x", "return x + 1")
    _git(asks, "commit", "-qam", "past the gate")
    _sub(asks, f"{V}/N.md", "The end", "This")
    _git(asks, "add", "-A")
    fail, ask = [drift_io.DriftError("drift check: bad JSON")], drift_io.check_json

    def once(*a, **kw):
        if fail:
            raise fail.pop()
        return ask(*a, **kw)
    monkeypatch.setattr(drift_io, "check_json", once)
    capsys.readouterr()
    assert pre_commit.main() == 1 and "could not run (drift check: bad JSON)" in capsys.readouterr().out
    assert pre_commit.main() == 0 and "N.md was waiting on src/pkg/a.py#foo" in capsys.readouterr().out


def test_a_commit_that_is_amended(asks):
    """What it is on top of is the commit that it replaces."""
    _hook(asks)
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    rc, out = _real(asks, "-a")
    assert rc == 1 and _lines(out) == {"N.md": [5, 8]}
    assert _real(asks, "-a")[0] == 0 and not _marker(asks).exists()
    _sub(asks, A, "return x + 1", "return x + 2")
    _sub(asks, f"{V}/N.md", "takes one argument", "takes a number")
    rc, out = _real(asks, "-a", "--amend")
    assert rc == 1 and _lines(out) == {"N.md": [3, 8]} and _marker(asks).exists()
    rc, out = _real(asks, "-a", "--amend")
    assert rc == 0 and not _marker(asks).exists(), out
    assert gitx.run(asks, "rev-list", "--count", "HEAD").strip() == "3" and gitx.changed_files(asks) == [] and _verify() == 0


def test_a_commit_of_only_some_paths(asks):
    """Git has an index of its own for it, which it names in `GIT_INDEX_FILE`."""
    _hook(asks)
    _sub(asks, A, "return x", "return x + 1")
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    _sub(asks, STORE_PY, "return 1", "return 3")
    _sub(asks, f"{V}/M.md", "keeps it", "is kept")
    _git(asks, "add", "-A")
    rc, out = _real(asks, A, f"{V}/N.md")
    assert rc == 1 and _lines(out) == {"N.md": [5, 8]} and _marker(asks).exists()
    rc, out = _real(asks, A, f"{V}/N.md")
    assert rc == 0 and not _marker(asks).exists(), out
    assert _state(asks, "N.md").state == ck.FRESH
    rc, out = _real(asks)
    assert rc == 1 and _lines(out) == {"M.md": [3]}
    assert _real(asks)[0] == 0 and _verify() == 0


def test_each_worktree_is_told_for_itself(asks, tmp_path, monkeypatch, capsys):
    linked = (tmp_path / "linked").resolve()
    _git(asks, "worktree", "add", "-q", "-b", "side", str(linked))
    for tree in (asks, linked):
        monkeypatch.chdir(tree)
        _sub(tree, A, "return x", "return x + 1")
        _sub(tree, f"{V}/N.md", "gives back what it gets", "adds one")
        assert _stops(tree, capsys) == {"N.md": [5, 8]}
    assert _marker(linked) != _marker(asks) and _marker(asks).exists()
    assert _stops(linked, capsys) == {} and _marker(asks).exists()
    monkeypatch.chdir(asks)
    assert _stops(asks, capsys) == {}


def test_a_sparse_checkout_is_asked_about_what_it_leaves_out(asks, capsys):
    """The code that changes is here, and the note is edited in the index alone."""
    _git(asks, "sparse-checkout", "set", "--no-cone", "/*", f"!/{V}/N.md")
    assert not (asks / V / "N.md").exists()
    _sub(asks, A, "return x", "return x + 1")
    text = gitx.blob_at(asks, "HEAD", f"{V}/N.md").replace("gives back what it gets", "adds one")
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=asks, input=text, capture_output=True, text=True, check=True).stdout.strip()
    _git(asks, "update-index", "--cacheinfo", f"100644,{blob},{V}/N.md")
    _git(asks, "update-index", "--skip-worktree", f"{V}/N.md")
    assert _stops(asks, capsys, A) == {"N.md": [5, 8]}
    assert _stops(asks, capsys, A) == {}


def test_one_line_and_several_notes_are_told_as_such(asks, capsys):
    _note(asks, "`foo()` gives x.\n\nMore.", "O.md")
    _commit(asks)
    _sub(asks, A, "return x", "return x + 1")
    _ack(asks, "N.md")
    _sub(asks, f"{V}/O.md", "More.", "Much more.")
    _commit(asks, blocked=True)
    assert capsys.readouterr().out.endswith(
        "asbuilt: commit stopped, once. Line 3 of O.md names code that this commit changes, and your edit left it as it was.\n\n"
        "Check it against the code as it is now. Correct what is wrong and `git add` the note, and leave what is right as it is. "
        "Then commit again, also if nothing was wrong.\n")
    _git(asks, "checkout", "-q", "HEAD", "--", "drift.lock", STAMPS)
    _sub(asks, f"{V}/N.md", "gives back what it gets", "adds one")
    _commit(asks, blocked=True)
    out = capsys.readouterr().out
    assert "Lines 5 and 8 of N.md and line 3 of O.md name code that this commit changes, and your edits left them as they were." in out
    assert "`git add` each note that you change, and leave" in out
