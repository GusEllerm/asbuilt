"""What a mention claims: a config file by its keys (P42), a name in several files (P43), a name that
the code doesn't have yet (P44)."""

import shutil

import pytest

from asbuilt import check as ck, cli, configkeys, coverage, drift_io, mentions as mn, stamp as stp, stamps as st, symbols as sy
from asbuilt.hooks import pre_commit
from test_records import V, _commit, _git, _state, _sub, _verify, repo  # noqa: F401  (a fixture)

pytestmark = pytest.mark.skipif(shutil.which("drift") is None, reason="drift is not installed")


def _note(r, text, name="N.md"):
    (r / V / name).write_text(f"# N\n\n{text}\n")


def _targets(r, note="N.md"):
    return set(st.load(r / V).latest(note).bindings)


@pytest.fixture
def config(repo):
    (repo / "package.json").write_text('{\n  "version": "1",\n  "scripts": {"test:unit": "vitest", "build": "vite"}\n}\n')
    (repo / "service").mkdir()
    (repo / "service/package.json").write_text('{"version": "9"}\n')
    (repo / "pyproject.toml").write_text('[project]\nname = "x"\nrequires-python = ">=3.12"\nreleased = 2026-01-01\n')
    (repo / "data.json").write_text('{"limits": {"max": 3}}\n')
    return repo


def test_a_path_to_a_config_file_says_that_it_exists(config, capsys):
    _note(config, "See `package.json` and `pyproject.toml`.")
    _commit(config)
    assert _targets(config) == {"package.json", "pyproject.toml"}  # not service/package.json
    _sub(config, "package.json", '"1"', '"2"')
    _sub(config, "pyproject.toml", '"x"', '"y"')
    _commit(config)
    assert _verify() == 0
    _git(config, "rm", "-q", "package.json")
    _commit(config, blocked=True)
    assert "package.json: no longer found" in capsys.readouterr().out


@pytest.mark.parametrize("mention, file, a, b", [
    ("package.json#scripts.test:unit", "package.json", "vitest", "jest"),
    ("pyproject.toml#project.requires-python", "pyproject.toml", "3.12", "3.13"),
    ("pyproject.toml#project.released", "pyproject.toml", "2026-01-01", "2026-01-02"),
    ("data.json#limits.max", "data.json", "3", "4"),
])
def test_a_key_is_asked_about_when_its_value_changes(config, mention, file, a, b):
    _note(config, f"See `{mention}`.")
    _commit(config)
    assert _targets(config) == {file}
    before = (config / file).read_text()
    (config / file).write_text(before.replace("{", '{"other": 1, ', 1) if file.endswith("json") else before + "other = 1\n")
    _commit(config)
    _sub(config, file, a, b)
    _commit(config, blocked=True)


def test_a_star_binds_the_whole_file(config):
    _note(config, "Everything in `package.json#*` matters, and `src/pkg/a.py#*` too.")
    _commit(config)
    assert _targets(config) == {"package.json", "src/pkg/a.py"}
    _sub(config, "package.json", '"1"', '"2"')
    _commit(config, blocked=True)
    _git(config, "reset", "-q", "--hard")
    _sub(config, "src/pkg/a.py", "return y", "return y + 1")
    _commit(config, blocked=True)


def test_the_rule_holds_for_stamps_made_before_it(config):
    """0.3 stamps bound `package.json` whole; nobody has to rebind for the change to count."""
    _note(config, "See `package.json`.")
    _commit(config)
    assert st.load(config / V).latest("N.md").bindings["package.json"].qualnames == [""]
    _sub(config, "package.json", '"1"', '"2"')
    assert _state(config, "N.md").state == ck.FRESH
    _sub(config, ".asbuilt/config.json", "}", ', "path_anchors": "file"}')
    assert _state(config, "N.md").state == ck.CHANGED


def test_toml_keys():
    src = '[project]\nname = "x"\n\n[tool.uv]\ndev = true\n'
    assert ("tool.uv.dev", 5) in configkeys.keys("pyproject.toml", src)
    assert configkeys.member_hash(src, "tool.uv", "a.toml") != configkeys.member_hash(src.replace("true", "false"), "tool.uv", "a.toml")
    assert not configkeys.parses("[a", "a.toml")


# --- names in several files

@pytest.fixture
def twice(repo):
    (repo / "src/pkg/b.py").write_text("def run():\n    return 1\n")
    (repo / "src/pkg/c.py").write_text("def run():\n    return 2\n\n\ndef only():\n    return 3\n")
    return repo


def test_a_name_in_several_files_binds_nothing_and_says_so(twice, capsys):
    _note(twice, "It calls `run()`, then `only()`.")
    _commit(twice)
    assert _targets(twice) == {"src/pkg/c.py#only"}
    out = capsys.readouterr().out
    assert "N.md: a name is defined in several files" in out
    assert "line 3 `run()`: `src/pkg/b.py#run`, `src/pkg/c.py#run`" in out
    row = next(r for r in coverage.coverage(twice, V) if r.note == "N.md")
    assert (row.anchored, row.dangling) == (1, []) and "`src/pkg/b.py#run`" in row.ambiguous[0]
    assert "defined in several files" in coverage.report([row])
    _sub(twice, f"{V}/N.md", "It calls", "It always calls")
    capsys.readouterr()
    _commit(twice)
    assert "several files" not in capsys.readouterr().out  # said once; coverage keeps listing it


@pytest.mark.parametrize("text", ["In `src/pkg/c.py`, `run()` starts it.", "`c.py`: calls `run()`.", "It calls `src/pkg/c.py#run`."])
def test_the_file_a_note_names_settles_it(twice, text):
    _note(twice, text)
    _commit(twice)
    assert "src/pkg/c.py#run" in _targets(twice) and "src/pkg/b.py#run" not in _targets(twice)


def test_a_name_keeps_its_meaning_when_a_second_one_appears(twice, capsys):
    _note(twice, "Calls `only()`.")
    _commit(twice)
    (twice / "src/pkg/b.py").write_text("def only():\n    return 1\n")
    _commit(twice)
    _sub(twice, f"{V}/N.md", "Calls", "Always calls")
    capsys.readouterr()
    _commit(twice)
    assert _targets(twice) == {"src/pkg/c.py#only"} and "several files" not in capsys.readouterr().out


# --- names that come later

def test_code_that_arrives_is_bound_to_the_notes_that_named_it(repo, capsys):
    _note(repo, "Will call `later()` in `src/pkg/new.py`, next to `foo()`.")
    _commit(repo)
    assert _targets(repo) == {"src/pkg/a.py#foo"}
    capsys.readouterr()
    (repo / "src/pkg/new.py").write_text("def later():\n    return 1\n")
    _commit(repo)
    out = capsys.readouterr().out
    assert "adds code these notes already named" in out and "N.md (`later()`)" in out
    assert _targets(repo) == {"src/pkg/a.py#foo", "src/pkg/new.py#later"}
    assert st.load(repo / V).latest("N.md").verdict == st.ACK and not st.load(repo / V).latest("N.md").dangling
    _sub(repo, "src/pkg/new.py", "return 1", "return 2")
    _commit(repo, blocked=True)


def test_an_arrival_does_not_vouch_for_another_change(repo):
    _note(repo, "Will call `later()`, next to `foo()`.")
    _commit(repo)
    (repo / "src/pkg/new.py").write_text("def later():\n    return 1\n")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _commit(repo, blocked=True)
    assert _targets(repo) == {"src/pkg/a.py#foo"}
    assert cli.main(["ack", "N.md", "A.md", "-m", "fine"]) == 0
    assert _targets(repo) == {"src/pkg/a.py#foo", "src/pkg/new.py#later"}


def test_new_code_nobody_named_stays_on_the_fast_path(repo, monkeypatch):
    monkeypatch.setattr(drift_io, "check_json", lambda r: pytest.fail("drift ran"))
    (repo / "src/pkg/new.py").write_text("def other():\n    return 1\n")
    _commit(repo)


def test_a_note_that_bound_nothing_starts_to(repo):
    _note(repo, "The plan: `later()`.")
    _commit(repo)
    assert _state(repo, "N.md").reasons == ["unbound"]
    _sub(repo, "src/pkg/a.py", "def bar(y):", "def later():\n    return 0\n\n\ndef bar(y):")
    _commit(repo)
    assert _state(repo, "N.md").state == ck.FRESH and _targets(repo) == {"src/pkg/a.py#later"}
