"""The harness in `eval/`, which measures flags on a project's history. It isn't part of the package, so nothing but
this would notice that a change to the package broke it."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from asbuilt import config, gitx
from _helpers import _git, needs_drift

EVAL = Path(__file__).resolve().parents[1] / "eval"
needs_eval = pytest.mark.skipif(not EVAL.is_dir(), reason="the sdist has no eval/")


def _run(script: str, *args: object) -> str:
    r = subprocess.run([sys.executable, str(EVAL / script), *map(str, args)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


@pytest.mark.unit
@needs_eval
def test_a_replayed_commit_goes_by_the_settings_that_counted_then(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(EVAL)
    import replay
    old, new = tmp_path / ".livedocs/config.json", tmp_path / ".asbuilt/config.json"
    old.parent.mkdir()
    old.write_text('{"vault": "old"}')
    replay._settings_of_today(tmp_path)
    assert config.load(tmp_path).vault == "old" and new.exists()
    old.write_text('{"vault": "older", "file_anchors": true}')  # a late merge brought it back
    replay._settings_of_today(tmp_path)
    assert config.load(tmp_path) == config.Config(vault="old") and not old.exists()


@needs_drift
@needs_eval
def test_a_replay_and_its_grading(mini_repo, tmp_path):
    (mini_repo / ".asbuilt").rename(mini_repo / ".livedocs")  # a history begins as the versions of its day left it
    (mini_repo / ".livedocs/config.json").write_text('{"vault": "vault", "file_anchors": true}')
    _git(mini_repo, "add", "-A")
    _git(mini_repo, "commit", "-q", "-m", "start")  # a replay starts from a commit that has a parent
    start = gitx.run(mini_repo, "rev-parse", "HEAD").strip()
    a = mini_repo / "src/pkg/a.py"
    a.write_text(a.read_text().replace("CONST = 1", "CONST = 2"))
    _git(mini_repo, "commit", "-qam", "the constant")
    note = mini_repo / "vault" / "Modules/a.md"
    note.write_text(note.read_text() + "\nMore.\n")
    _git(mini_repo, "commit", "-qam", "the note")
    out = tmp_path / "run"

    _run("replay.py", "--repo", mini_repo, "--vault", "vault", "--from", start, "--out", out, "--gate")
    summary = json.loads((out / "summary.json").read_text())
    assert summary["commits"] == 3 and summary["episodes"] >= 1 and summary["states"]["changed"] >= 1
    assert summary["gate_hand"] >= 1 and summary["gate_blocked_commits"] == 1

    _run("grade.py", "export", "--repo", mini_repo, "--vault", "vault", "--out", out)
    items = [json.loads(l) for l in (out / "items.jsonl").read_text().splitlines()]
    flagged = next(i for i in items if i["kind"] == "episode" and i["note"] == "Modules/a.md")
    assert any("CONST = 1" in (f["was"] or "") and "CONST = 2" in (f["now"] or "") for f in flagged["findings"])
    (out / "verdicts.jsonl").write_text(json.dumps({"id": flagged["id"], "verdict": "wrong", "cause": "real"}) + "\n")
    assert json.loads(_run("grade.py", "summarize", "--out", out))["episodes_wrong(hits)"] == 1
