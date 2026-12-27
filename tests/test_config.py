"""What `.asbuilt/config.json` may say (`asbuilt.config`)."""

import json
import subprocess

import pytest

from asbuilt import cli, config
from asbuilt.config import Config, MemoryConfig
from _helpers import V, _git, _sub


@pytest.mark.unit
@pytest.mark.unit
def test_a_folder_is_the_same_however_it_is_reached(tmp_path):
    vault = tmp_path / "docs/v"
    (vault / "sub").mkdir(parents=True)
    (tmp_path / "docs/v2").mkdir()
    (tmp_path / "link").symlink_to(vault)
    for folder in (vault, tmp_path / "link", tmp_path / "docs/../docs/v"):
        assert config.inside(folder, vault / "sub/a.md") == config.inside(folder, tmp_path / "link/sub/a.md") == "sub/a.md"
        assert config.inside(folder, vault / "new/b.md") == "new/b.md"  # that isn't there yet
        assert config.inside(folder, tmp_path / "docs/v2/a.md") is config.inside(folder, vault) is None
    assert config.inside(tmp_path / "none", tmp_path / "none/a.md") is None


@pytest.mark.parametrize("note, glob", [("Re\u0301sume\u0301/1.md", "R\u00e9sum\u00e9/*"), ("R\u00e9sum\u00e9/1.md", "Re\u0301sume\u0301/*"),
                                        ("R\u00e9sum\u00e9/1.md", "R?sum?/*"), ("Re\u0301sume\u0301/1.md", "R[\u00e9]sum?/*")])
def test_a_pattern_finds_a_name_in_either_unicode_form(note, glob):
    """`é` is one character or two, and somebody who types the pattern can't see which the disk has."""
    cfg = Config(snapshot_globs=("Old/*", glob))
    assert config.is_snapshot("", note, cfg=cfg) and config.dated_by(note, cfg) == glob
    assert not config.is_snapshot("", "Rsm/1.md", cfg=cfg) and config.dated_by("Rsm/1.md", cfg) is None


@pytest.mark.unit
def test_what_holds_when_nothing_is_said(tmp_path):
    assert config.load(tmp_path) == config.read({}) == Config()
    assert Config() == Config(vault=None, snapshot_globs=(), gate="commit", action_versions="ask", untouched="pass", code_roots=(), ignore_paths=(),
                              path_anchors=600, memory=MemoryConfig(home_max_words=2000))
    keys = {"vault", "snapshot_globs", "gate", "action_versions", "untouched", "code_roots", "ignore_paths", "path_anchors", "memory", "file_anchors"}
    assert config.read(dict.fromkeys(keys)) == Config()  # null, as JSON tools write an unset key
    assert config.read({"of a later version": 1, "memory": {"this too": 1}}) == Config()


@pytest.mark.unit
def test_every_setting_is_read():
    memory = {"home": "Home.md", "decision_log": "Log/Decisions.md", "sessions_dir": "Log", "templates_dir": "T", "home_max_words": 0}
    raw = {"vault": "docs/vault", "snapshot_globs": ["Reviews/*"], "gate": "branch", "action_versions": "pass", "untouched": "ask", "code_roots": ["src"],
           "ignore_paths": ["content/**"], "path_anchors": "default-export", "memory": memory}
    assert config.read(json.loads(json.dumps(raw))) == Config("docs/vault", ("Reviews/*",), "branch", "pass", "ask", ("src",), ("content/**",),
                                                              "default-export", MemoryConfig(**memory))


@pytest.mark.unit
@pytest.mark.parametrize("raw, whole", [
    ({}, 600), ({"path_anchors": 0}, 0), ({"path_anchors": "file"}, "file"), ({"path_anchors": "default-export"}, "default-export"),
])
def test_which_modules_bind_whole(raw, whole):
    assert config.read(raw).path_anchors == whole


@pytest.mark.unit
@pytest.mark.parametrize("value, instead", [(True, 'Write "path_anchors": "file"'), (False, "Delete it"), ("yes", 'Write "path_anchors": "file"')])
def test_the_setting_that_0_6_dropped_is_refused_whatever_it_says(value, instead):
    """`"file_anchors": true` bound every module whole. Passed over as a key that nobody knows, it would bind less without a word."""
    for raw in ({"file_anchors": value}, {"file_anchors": value, "path_anchors": 50}):
        with pytest.raises(config.ConfigError) as e:
            config.read(raw)
        assert str(e.value).startswith('"file_anchors" in config.json') and instead in str(e.value)
    assert config.read({"file_anchors": None}) == Config()  # null is as good as left out, here too


@pytest.mark.unit
@pytest.mark.parametrize("raw, message", [
    ({"vault": 1}, '"vault" in config.json is a path, not 1'),
    ({"vault": ["vault"]}, '"vault" in config.json is a path'),
    ({"vault": ""}, '"vault" in config.json is a path, not \'\''),
    ({"vault": " \t"}, '"vault" in config.json is a path'),
    ({"snapshot_globs": "Reviews/*"}, '"snapshot_globs" in config.json is a list of strings, not \'Reviews/*\''),
    ({"ignore_paths": "content/**"}, '"ignore_paths" in config.json is a list of strings'),
    ({"ignore_paths": ["content/**", None]}, '"ignore_paths" in config.json is a list of strings'),
    ({"code_roots": {"src": True}}, '"code_roots" in config.json is a list of strings'),
    ({"gate": "Branch"}, '"gate" in config.json is "commit" or "branch", not \'Branch\''),
    ({"gate": ["branch"]}, '"gate" in config.json is "commit" or "branch"'),
    ({"action_versions": True}, '"action_versions" in config.json is "ask" or "pass", not True'),
    ({"untouched": "Ask"}, '"untouched" in config.json is "pass" or "ask", not \'Ask\''),
    ({"untouched": True}, '"untouched" in config.json is "pass" or "ask", not True'),
    ({"untouched": ["ask"]}, '"untouched" in config.json is "pass" or "ask"'),
    ({"path_anchors": "default"}, '"path_anchors" in config.json is "file", "default-export" or a number of lines, not \'default\''),
    ({"path_anchors": True}, '"path_anchors" in config.json is'),  # Python takes it for 1
    ({"path_anchors": -1}, '"path_anchors" in config.json is'),
    ({"path_anchors": 1.5}, '"path_anchors" in config.json is'),
    ({"path_anchors": [600]}, '"path_anchors" in config.json is'),
    ({"memory": "Home.md"}, '"memory" in config.json is an object, {…}, not \'Home.md\''),
    ({"memory": []}, '"memory" in config.json is an object, {…}, not []'),
    ({"memory": {"home": ""}}, '"memory.home" in config.json is a path in the vault'),
    ({"memory": {"home": "/Home.md"}}, '"memory.home" in config.json is a path in the vault'),
    ({"memory": {"templates_dir": "~/Templates"}}, '"memory.templates_dir" in config.json is a path in the vault'),
    ({"memory": {"sessions_dir": "../Sessions"}}, '"memory.sessions_dir" in config.json is a path in the vault'),
    ({"memory": {"decision_log": ["D.md"]}}, '"memory.decision_log" in config.json is a path in the vault'),
    ({"memory": {"home_max_words": "2000"}}, '"memory.home_max_words" in config.json is a number of words, or 0, not \'2000\''),
    ({"memory": {"home_max_words": False}}, '"memory.home_max_words" in config.json is a number of words'),
    ({"memory": {"home_max_words": True}}, '"memory.home_max_words" in config.json is a number of words'),
    ({"memory": {"home_max_words": -1}}, '"memory.home_max_words" in config.json is a number of words, or 0, not -1'),
])
def test_a_value_that_a_setting_cannot_have_is_named(raw, message):
    with pytest.raises(config.ConfigError) as e:
        config.read(raw)
    assert str(e.value).startswith(message)


@pytest.mark.unit
@pytest.mark.parametrize("root", ["", "/", "//", "   ", " / ", ".", "./", "/home/me/project/src", "../other/src", "src/..", "~/src", "C:/src", "src\\lib"])
def test_a_code_root_that_no_file_can_be_in_is_refused(root):
    """It left every code file out, and then no note was bound to anything, without a word."""
    for roots in ([root], ["src", root]):
        with pytest.raises(config.ConfigError) as e:
            config.read({"code_roots": roots})
        assert str(e.value) == f'"code_roots" in config.json is a list of folders in the repository, and {root.strip()!r} is none. ' \
                               "Without that setting, asbuilt finds the code itself"


@pytest.mark.unit
def test_a_code_root_is_read_however_it_is_written():
    assert config.read({"code_roots": ["src/", "./lib", " web//app ", "a b"]}).code_roots == ("src", "lib", "web/app", "a b")
    assert config.read({"code_roots": []}).code_roots == config.read({"code_roots": None}).code_roots == ()



@pytest.mark.unit
@pytest.mark.parametrize("key", ["home", "decision_log", "sessions_dir", "templates_dir"])
def test_a_path_in_the_vault_leads_to_something_in_it(key):
    read = lambda p: getattr(config.read({"memory": {key: p}}).memory, key)
    for p in ("Home.md", "Log/2026", "Log/", "./Log", "Start Here.md", ".hidden/Log", "a..b", "...", "Café.md", "10:30.md"):
        assert read(p) == p
    for p in ("", "  ", ".", "./", "././", "./ ", "..", "Log/..", "Log/../..", "../Log", "/", "/Log", "~", "~me/Log",
              "..\\escape", "Log\\2026", "\\\\host\\Log", "C:/Windows", "c:Log", "C:", "\0", "Log\0.md"):
        with pytest.raises(config.ConfigError, match=f"^\"memory.{key}\" in config.json is a path in the vault, not "):
            read(p)


@pytest.mark.parametrize("vault", ["", "   "])
def test_a_vault_without_a_name_does_not_switch_the_gate_off(repo, vault, capsys):
    """It was taken for no vault at all, and then there is nothing to check."""
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": vault}))
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _git(repo, "add", "-A")
    assert cli.main(["hook", "pre-commit"]) == 1 and '"vault" in config.json is a path, not ' in capsys.readouterr().out
    for command in (["verify"], ["init"]):
        assert cli.main(command) == 2 and '"vault" in config.json is a path, not ' in capsys.readouterr().err, command
    assert cli.main(["init", "--vault", V]) == 0 and config.load(repo).vault == V


def test_a_wrong_setting_stops_the_gate_and_verify(repo, capsys):
    """`"ignore_paths": "*.md"` was read letter by letter; its `*` left out every file, and everything passed."""
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "ignore_paths": "*.md"}))
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _git(repo, "add", "-A")
    wrong = '"ignore_paths" in config.json is a list of strings, not \'*.md\''
    assert cli.main(["hook", "pre-commit"]) == 1 and wrong in capsys.readouterr().out
    _git(repo, "commit", "-qm", "x")
    for command in (["verify"], ["check", "A.md"], ["coverage"], ["signatures"], ["init"]):
        assert cli.main(command) == 2 and wrong in capsys.readouterr().err, command


@pytest.mark.parametrize("text, message", [
    (b'{"vault": ', "is not valid JSON"),
    (b'{"vault": "caf\xe9"}', "is not valid JSON"),  # not UTF-8
    (b'{"vault": "docs/vault", "note": "caf\xe9"}', "is not valid JSON"),
    (b'{"path_anchors": ' + b"9" * 5000 + b"}", "is not valid JSON"),  # more digits than Python reads
    (b'{"x": ' + b"[" * 200_000, "is nested too deeply to read"),
    (b'["docs/vault"]', "has to be a JSON object"),
], ids=["cut short", "another encoding", "another encoding elsewhere", "a long number", "deep", "a list"])
def test_a_settings_file_that_cannot_be_read_stops_every_command(repo, text, message, capsys):
    (repo / ".asbuilt/config.json").write_bytes(text)
    status = lambda: subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout
    before = status()
    for command in (["verify"], ["coverage"], ["signatures"], ["init"], ["init", "--vault", V], ["init", "--vault", V, "--dry-run"], ["new-vault", V]):
        assert cli.main(command) == 2, command
        said = capsys.readouterr().err
        assert message in said and "config.json" in said and status() == before, command


def test_init_keeps_the_settings_that_it_has_no_flag_for(repo):
    p = repo / ".asbuilt/config.json"
    mine = {"vault": V, "untouched": "ask", "action_versions": "pass", "snapshot_globs": ["Reviews/*"]}
    p.write_text(json.dumps(mine))
    assert cli.main(["init"]) == 0 and json.loads(p.read_text()) == mine
    assert cli.main(["init", "--vault", V, "--gate", "branch"]) == 0 and json.loads(p.read_text()) == {**mine, "gate": "branch"}


def test_init_puts_right_what_its_flags_replace_and_refuses_the_rest(repo, capsys):
    p = repo / ".asbuilt/config.json"
    settings = lambda: json.loads(p.read_text())
    p.write_text(json.dumps({"vault": V, "gate": "Branch"}))
    assert cli.main(["init"]) == 2 and '"gate" in config.json is "commit" or "branch"' in capsys.readouterr().err
    assert cli.main(["init", "--gate", "branch"]) == 0 and settings()["gate"] == "branch"
    for vault in (0, ["docs"]):
        p.write_text(json.dumps({"vault": vault}))
        assert cli.main(["init"]) == 2 and cli.main(["init", "--vault", V]) == 0 and settings()["vault"] == V
    wrong = json.dumps({"vault": V, "ignore_paths": "*.md"})
    p.write_text(wrong)
    capsys.readouterr()
    assert cli.main(["init", "--vault", V]) == 2 and '"ignore_paths" in config.json is a list of strings' in capsys.readouterr().err
    assert p.read_text() == wrong
