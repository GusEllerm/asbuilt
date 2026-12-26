"""The pull requests that a note still calls open although they are merged: `audit_vault(include_prs=True)`, and what `verify` prints."""

import json
import subprocess

import pytest

from asbuilt import audit as au, cli, gitx
from asbuilt.workspace import RecordStore
from _helpers import V, _commit, _git, _note, _sub, _verify

SQUASH = "feat(store): keep the cards (#51)"


def _land(repo, subject=SQUASH):
    _git(repo, "commit", "--allow-empty", "-qm", subject)


def _merged(repo):
    return [(m.note, m.line, m.number) for m in au.audit_vault(RecordStore.at(repo, V), include_prs=True).merged_prs]


@pytest.fixture
def planned(repo):
    """A note that git has and nobody stamped, with a plan and nothing about code."""
    _note(repo, "The store is in PR #51 (open).", "Plan.md")
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "a plan")
    return repo


@pytest.mark.parametrize("subject, counts", [
    (SQUASH, True), ("Merge pull request #51 from o/store", True), ("merge PR #51: the store", True), ("Keep the cards (#50) (#51)", True), ("Keep the cards (#51) (#60)", True),
    ("Keep the cards (#510)", False), ("Merge pull request #510 from o/store", False), ("Prepare #51", False), ("Keep (#51) for now", False),
    ('Revert "Keep the cards (#51)" (#60)', False), ('Revert "Merge pull request #51 from o/store"', False)])
def test_the_commits_that_say_a_pull_request_was_merged(planned, subject, counts):
    assert _merged(planned) == []
    _land(planned, subject)
    assert _merged(planned) == ([("Plan.md", 3, 51)] if counts else [])


@pytest.mark.parametrize("subject", [SQUASH, "Merge pull request #51 from o/store"])
def test_verify_says_so_and_does_not_fail(planned, capsys, subject):
    assert _verify() == 0
    before = capsys.readouterr().out
    _land(planned, subject)
    commit, day, _ = gitx.subjects(planned)[0]
    assert _verify() == 0
    out = capsys.readouterr().out
    assert out.startswith(before) and out[len(before):].splitlines()[1:] == [
        f"    #51, merged by {commit} on {day}: {subject}", "      Plan.md:3: “The store is in PR #51 (open).”"]
    _sub(planned, f"{V}/Plan.md", "(open).", "(open), and so is\nPR #52.\n\nPR #52 (open), PR #51 (open)")
    _sub(planned, "src/pkg/a.py", "return x", "return -x")
    _git(planned, "commit", "-qam", "Past the gate (#52)")
    assert _verify() == 1  # as without it
    out = capsys.readouterr().out
    assert [l.split("“")[0].split(" by ")[0].strip() for l in out[out.index("    #51, "):].splitlines()[:5]] == [
        "#51, merged", "Plan.md:3:", "Plan.md:6:", "#52, merged", "Plan.md:6:"]


def test_the_json_is_the_same_with_and_without_them(planned, capsys, monkeypatch):
    assert _verify("--json") == 0
    before = capsys.readouterr().out
    _land(planned)
    assert _merged(planned) and _verify("--json") == 0
    assert capsys.readouterr().out == before and "#51" not in before and [r["note"] for r in json.loads(before)] == ["A.md", "B.md"]
    monkeypatch.setattr(au, "_merged_prs", None)  # not even looked for
    assert _verify("--json") == 0


def test_a_stamped_note_counts_and_a_dated_record_does_not(repo):
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "snapshot_globs": ["Sessions/**"]}))
    (repo / V / "Sessions").mkdir()
    _note(repo, "PR #51 (open)", "Sessions/log.md")
    (repo / V / "Review.md").write_text("---\nasbuilt: snapshot\n---\n# R\n\nPR #51 (open)\n")
    _note(repo, "Uses `foo()`. PR #51 (open).\n\nThen PR #52 (open), PR #51 (open)", "Z.md")
    _note(repo, "Uses `foo()`. PR #51 (open).")
    _commit(repo)
    _land(repo); _land(repo, "Merge pull request #52 from o/more")
    assert _merged(repo) == [("N.md", 3, 51), ("Z.md", 3, 51), ("Z.md", 5, 51), ("Z.md", 5, 52)]


@pytest.mark.parametrize("origin", [
    "git@github.com:GusEllerm/asbuilt.git", "https://github.com/GusEllerm/asbuilt.git", "https://github.com/GusEllerm/asbuilt/", "ssh://git@github.com/GusEllerm/AsBuilt",
    "/srv/git/asbuilt/.git", None])
def test_a_pull_request_of_another_repository_is_not_ours(repo, tmp_path, origin):
    if origin:
        _git(repo, "remote", "add", "origin", origin)
    else:  # then it is called what its folder is
        repo = repo.rename(tmp_path / "asbuilt")
    _note(repo, "https://github.com/other/other-repo/issues/1172 (open)\n\nhttps://github.com/old-owner/asbuilt/pull/12 (open)\n\n"
                "PR other-repo#12 (open)\n\nPR someone/ASBUILT#12 (open)\n\nPR #1172 (open)", "Plan.md")
    _land(repo, "Theirs, by its number (#1172)"); _land(repo, "Ours (#12)")
    assert _merged(repo) == [("Plan.md", 5, 12), ("Plan.md", 9, 12)]  # the last line is about the first: the note says where that number is


def test_the_commit_that_merged_it_is_the_one_that_is_named(planned):
    """Later ones speak of it: a backport has its number too, and a merge says more than a number at the end."""
    _land(planned); first = gitx.subjects(planned)[0]
    _land(planned, "Again: keep the cards (#51)")
    assert [m[3:6] for m in au.audit_vault(RecordStore.at(planned, V), include_prs=True).merged_prs] == [first]
    _land(planned, "Merge pull request #51 from o/store"); merge = gitx.subjects(planned)[0]
    _land(planned, "Merge pull request #51 from o/store into 1.x")
    assert [m[3:6] for m in au.audit_vault(RecordStore.at(planned, V), include_prs=True).merged_prs] == [merge]


def test_a_sparse_checkout_has_the_same_ones(planned, monkeypatch):
    """The audit reads a copy that has no .git and is in a folder with another name, so git is asked about the checkout."""
    _git(planned, "remote", "add", "origin", "https://github.com/o/store.git")
    _sub(planned, f"{V}/Plan.md", "PR #51", "PR new-owner/store#51")
    _git(planned, "commit", "-qam", "whose it is")
    _land(planned)
    full = au.audit_vault(RecordStore.at(planned, V), include_prs=True)
    asked, subjects = [], gitx.subjects
    monkeypatch.setattr(gitx, "subjects", lambda repo: asked.append(repo) or subjects(repo))
    _git(planned, "sparse-checkout", "set", "--no-cone", "/*", f"!/{V}/Plan.md", "!/src/")
    assert not (planned / V / "Plan.md").exists()
    assert au.audit_vault(RecordStore.at(planned, V), include_prs=True) == full and [m.note for m in full.merged_prs] == ["Plan.md"]
    assert asked == [planned]


def test_git_is_asked_only_if_a_note_calls_one_open(planned, monkeypatch):
    _land(planned)
    asked, run, subjects = [], gitx.run, gitx.subjects
    monkeypatch.setattr(gitx, "run", lambda repo, *a, **kw: (asked.append(a[0]) if a[0] in ("remote", "log") else None) or run(repo, *a, **kw))
    monkeypatch.setattr(gitx, "subjects", lambda repo: asked.append("log") or subjects(repo))
    assert _merged(planned) == [("Plan.md", 3, 51)] and asked == ["remote", "log"]
    asked.clear()
    _sub(planned, f"{V}/Plan.md", "PR #51", "PR else/where#51")
    assert _merged(planned) == [] and asked == ["remote"]
    asked.clear()
    _sub(planned, f"{V}/Plan.md", "PR else/where#51 (open)", "PR #51, and `PR #51 (open)` is how it was written")
    assert _merged(planned) == [] and asked == []
    _sub(planned, f"{V}/Plan.md", "PR #51, and", "PR #51 (open), and")
    assert au.audit_vault(RecordStore.at(planned, V)).merged_prs == [] and asked == []  # nobody asked for it


def test_a_repository_without_a_commit(tmp_path, monkeypatch, capsys):
    _git(tmp_path, "init", "-q")
    (tmp_path / V).mkdir(parents=True)
    _note(tmp_path, "PR #51 (open)")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(gitx, "subjects", None)  # not asked
    assert cli.main(["verify", "--vault", V]) == 0 and "merged" not in capsys.readouterr().out


def test_a_history_that_is_odd_or_slow_does_not_stop_the_check(planned, monkeypatch, capsys):
    _land(planned, "Café (#51)")
    _git(planned, "config", "i18n.logOutputEncoding", "latin-1")  # so that git writes a byte that is no UTF-8
    _git(planned, "commit", "--allow-empty", "--allow-empty-message", "-qm", "")
    _git(planned, "config", "log.showSignature", "true")
    assert _merged(planned) == [("Plan.md", 3, 51)] and _verify() == 0 and "Caf\ufffd (#51)" in capsys.readouterr().out
    run = subprocess.run

    def slow(cmd, *a, **kw):
        if "log" in cmd:
            raise subprocess.TimeoutExpired(cmd, 60)
        return run(cmd, *a, **kw)
    monkeypatch.setattr(subprocess, "run", slow)
    assert _merged(planned) == [] and _verify() == 0
