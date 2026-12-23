"""Step 4: the briefing (P47), the scaffold (P48) and claims that expire (P49)."""

import shutil
import subprocess

import pytest

from asbuilt import brief as br, check as ck, cli, install, scaffold, stamp as stp, stamps as st
from asbuilt.hooks import pre_commit
from test_records import V, _ack, _commit, _git, _state, _sub, _verify, repo  # noqa: F401  (a fixture)

pytestmark = pytest.mark.skipif(shutil.which("drift") is None, reason="drift is not installed")


def _write(r, rel, text):
    p = r / V / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _part(out, title):
    """The lines under the heading that starts with `title`, the heading included."""
    out = "\n" + out
    assert f"\n## {title}" in out, out
    return f"## {title}" + out.split(f"\n## {title}", 1)[1].split("\n## ", 1)[0]


HOME = """---
summary: "Entry point: what the shop is and where it stands."
---
# The Shop

## Current status

*As of 2026-12-01.*

- **Carts work**, see [[Carts#How it works|the cart note]].
- **Payments** are next.

## Reading order for a fresh agent

1. [[A]], the rules.
2. [[Decision Log]]
3. [[Design/Carts|Carts]]
"""
LOG = """# Decision Log

## Accepted (user)

| Date | Decision |
|---|---|
| 2026-11-01 | D1: carts live in a cookie |
| 2026-11-02 | D2: no accounts |

## Proposed (agent, awaiting the user)

| Date | Proposal |
|---|---|
| 2026-11-03 | ~~P1~~ withdrawn |
| 2026-11-04 | P2: pay by invoice |
"""


@pytest.fixture
def shop(repo):
    _write(repo, "Home.md", HOME)
    _write(repo, "Decision Log.md", LOG)
    _write(repo, "Design/Carts.md", "---\nsummary: How a cart is kept.\n---\n# Carts\n\n`foo()` keeps it.\n")
    _write(repo, "Sessions/2026-12-01 Carts.md", "---\nasbuilt: snapshot\n---\n# Carts\n\nBuilt the carts. More text.\n\n## Next\n\n- Payments.\n- Tests.\n")
    _write(repo, "Sessions/2026-11-20 Start.md", "---\nasbuilt: snapshot\n---\n# Start\n\nStarted.\n")
    _commit(repo)
    return repo


def test_a_brief_says_where_things_stand(shop):
    _sub(shop, "src/pkg/a.py", "# c1", "# c2")
    _commit(shop)
    out = br.brief(shop, V)
    assert out.startswith("# The Shop: brief, ") and "Entry point: what the shop is" in out
    assert "On `main`, nothing uncommitted" in out
    status = _part(out, "Status, from docs/vault/Home.md (written ")
    assert "today)" in status and "**Carts work**, see [[Carts]]." in status
    assert "Since that status: 1 commit to the code" in out
    log = _part(out, "Newest session log")
    assert "Sessions/2026-12-01 Carts.md (2026-12-01" in log and "- Built the carts." in log and "- Next: Payments." in log
    decisions = _part(out, "Newest decisions")
    assert "D2: no accounts" in decisions and "Proposed (agent, awaiting the user): 1. Latest: 2026-11-04 — P2: pay by invoice" in decisions
    assert "|---" not in decisions and "Date — Decision" not in decisions
    assert "3 notes checked against the code" in _part(out, "Which notes to trust") and "2 dated records" in out
    read = _part(out, "Read next")
    assert read.index("vault/A.md") < read.index("Design/Carts.md") and "How a cart is kept." in read and "Decision Log" not in read
    assert len(out) // 4 < 1200 and "Upkeep" not in out


def test_a_brief_flags_a_note_whose_code_changed(shop, capsys):
    _sub(shop, "src/pkg/a.py", "return x", "return x + 1")
    assert cli.main(["brief"]) == 0
    out = capsys.readouterr().out
    assert "CHANGED  A.md (body)" in _part(out, "Which notes to trust") and "**CHANGED**" in _part(out, "Read next")
    assert "1 file uncommitted: src/pkg/a.py" in out


def test_a_brief_names_notes_acked_again_and_again(shop):
    for i in range(br.MANY_ACKS):
        assert "since anyone edited them" not in br.brief(shop, V)
        _sub(shop, "src/pkg/a.py", "return x", "return x + 1")
        _ack(shop, "A.md")
        _ack(shop, "Design/Carts.md")
        _sub(shop, "src/pkg/a.py", "# c1", "# c1!")  # and one the gate acks by itself, which doesn't count
        _commit(shop)
    assert "general claims with care: Design/Carts.md (5), A.md (5)" in _part(br.brief(shop, V), "Which notes to trust")
    stp.compact(shop, V)
    assert st.load(shop / V).latest("A.md").acks == 5
    _write(shop, "A.md", "# A\n\nNow uses `foo()` well.\n")
    _commit(shop)
    assert st.load(shop / V).latest("A.md").acks == 0


def test_acks_recorded_before_the_count_was_kept(shop):
    hand, auto = (st.Stamp("A.md", "h", {}, {}, [], "t", "me", st.ACK, reason=r) for r in ("still right", "mechanical: moved"))
    other = st.Stamp("A.md", "older text", {}, {}, [], "t", "me", st.ACK, reason="fine")
    assert st.acked([other, hand, auto, other, hand], "h") == 2 and '"acks"' not in hand.to_json()


def test_a_brief_finds_the_newer_log_on_another_branch(shop):
    _git(shop, "checkout", "-qb", "side")
    _write(shop, "Sessions/2026-12-02 Payments.md", "# Payments\n\nHalf done.\n")
    _commit(shop)
    _git(shop, "checkout", "-q", "main")
    out = br.brief(shop, V)
    assert "Not merged here: `side`, 1 commit, last today; its session log: `git show side:docs/vault/Sessions/2026-12-02 Payments.md`" in out


@pytest.mark.parametrize("about, first", [(["src/pkg/a.py"], "vault/A.md"), (["how", "carts", "work"], "Design/Carts.md"), (["bar()"], "vault/B.md")])
def test_a_brief_for_a_task(shop, about, first):
    read = _part(br.brief(shop, V, about), "Read for")
    assert first in read.split("\n")[1]


def test_a_brief_of_a_bare_vault(repo, capsys):
    out = br.brief(repo, V)
    assert out.startswith("# r: brief") and "Status" not in out and "2 notes checked" in out
    (repo / "drift.lock").unlink()
    assert "Not checked: drift.lock is missing" in br.brief(repo, V)
    assert cli.main(["brief", "--vault", "nope"]) == 2


def test_status_age_is_the_newest_line_in_it(shop):
    text = (shop / V / "Home.md").read_text()
    s = br.find(text, br.STATUS)
    assert (s.title, text.split("\n")[s.start - 1]) == ("Current status", "## Current status")
    ages = br.blame(shop, f"{V}/Home.md")
    assert len(ages) == len(text.rstrip("\n").split("\n")) and all(sha for _, sha in ages.values())
    _sub(shop, f"{V}/Home.md", "are next", "are under way")
    out = br.brief(shop, V)
    assert "(edited, not committed)" in out and "Since that status" not in out


def test_a_home_note_too_long_to_read_first_is_said_once(shop, capsys):
    _write(shop, "Home.md", HOME + "word " * 2100)
    capsys.readouterr()
    _commit(shop)
    assert "Home.md is 2,1" in capsys.readouterr().out
    _write(shop, "Home.md", HOME + "word " * 2200)
    _commit(shop)
    assert "more than a fresh agent" not in capsys.readouterr().out
    assert "## Upkeep" in br.brief(shop, V)


# --- claims that expire

def test_a_claim_that_something_is_not_there_expires_when_it_arrives(repo, capsys):
    _write(repo, "N.md", "# N\n\nNo export yet, until `run_export()`.\n\nIt will use `foo()`.\n")
    _commit(repo)
    (repo / "src/pkg/new.py").write_text("def run_export():\n    return 1\n")
    capsys.readouterr()
    _commit(repo, blocked=True)
    out = capsys.readouterr().out
    assert "src/pkg/new.py#run_export: exists now, and the note says something isn't there until `run_export()` does. Note lines mentioning it: 3." in out
    _git(repo, "commit", "-qm", "skipped the gate")
    assert _verify() == 1
    _sub(repo, f"{V}/N.md", "No export yet, until", "Export is")
    _commit(repo)
    assert _verify() == 0 and "src/pkg/new.py#run_export" in st.load(repo / V).latest("N.md").bindings


def test_a_note_with_nothing_but_such_a_claim_is_asked_too(repo):
    _write(repo, "N.md", "# N\n\nNot built until `run_export()`.\n")
    _commit(repo)
    assert _state(repo, "N.md").reasons == ["unbound"]
    (repo / "src/pkg/new.py").write_text("def run_export():\n    return 1\n")
    _commit(repo, blocked=True)
    assert cli.main(["ack", "N.md", "-m", "meant the command"]) == 0
    _commit(repo)


def test_until_a_name_that_was_there_already_claims_nothing(repo):
    _write(repo, "N.md", "# N\n\nIt waits until `foo()` returns.\n")
    _commit(repo)
    assert _state(repo, "N.md").state == ck.FRESH and _verify() == 0


# --- the scaffold and the instructions

def test_a_new_vault_has_what_projects_kept_adding(tmp_path):
    r = tmp_path / "new"
    r.mkdir()
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    scaffold.new_vault(r, "docs/vault")
    home = (r / "docs/vault/Home.md").read_text()
    for part in ("## Current status", "*As of 20", "## Reading order for a fresh agent", "## Working here", "[[Decision Log]]"):
        assert part in home
    assert (r / "CLAUDE.md").read_text() == "@AGENTS.md\n" and "asbuilt brief" in (r / "AGENTS.md").read_text()
    log = (r / "docs/vault/Decision Log.md").read_text()
    assert "## Accepted (user)" in log and "## Agent decisions" in log
    assert "Status, from docs/vault/Home.md" in br.brief(r, "docs/vault")  # before the first commit, too


def test_a_new_vault_leaves_an_existing_claude_md_alone(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "CLAUDE.md").write_text("# Mine\n")
    scaffold.new_vault(tmp_path, "docs/vault")
    assert (tmp_path / "CLAUDE.md").read_text().startswith("# Mine\n\n## Live documentation (asbuilt)") and not (tmp_path / "AGENTS.md").exists()


BLOCK_0_2 = """## Live documentation (livedocs)

Notes under `docs/vault/` are bound to the code they mention (names in backticks). A pre-commit gate blocks
any commit that changes code a note mentions until the note is reconciled: edit the note and commit
again (the commit stamps it), or if the note is still correct run
`livedocs stamp <note> --ack --reason "<why>"`, `git add -A`, and commit. New and edited notes are stamped
by the commit that contains them; nothing else to run. `livedocs affected` lists the notes your
uncommitted changes touch; `livedocs coverage` shows which claims are anchored. In notes, name symbols
(`getProjects()`, `Box.area`, `<ProjectCard />`): a path to a large module (over 600 lines) binds only
its default export, and a path to a small one binds the whole file, so every change to it asks again.
"""


def test_an_upgrade_replaces_its_own_instructions_and_nothing_else(tmp_path):
    p = tmp_path / "AGENTS.md"
    p.write_text("# Agents\n\nMine.\n\n" + BLOCK_0_2 + "Our own rule about `docs/vault/` notes.\n\n## Decisions\n\nAlso mine.\n")
    install.install_agents_block(tmp_path, "docs/vault")
    text = p.read_text()
    assert "asbuilt brief" in text and "livedocs" not in text and "{vault}" not in text
    assert text.startswith("# Agents\n\nMine.\n\n## Live documentation (asbuilt)\n\nBefore you start")
    assert text.endswith("\n\nOur own rule about `docs/vault/` notes.\n\n## Decisions\n\nAlso mine.\n")
    install.install_agents_block(tmp_path, "docs/vault")
    assert p.read_text() == text


def test_an_upgrade_keeps_instructions_somebody_rewrote(tmp_path):
    p = tmp_path / "AGENTS.md"
    p.write_text(BLOCK_0_2.replace("blocks\nany commit", "stops\nany commit"))
    w = install.Writer(tmp_path)
    install.install_agents_block(tmp_path, "docs/vault", w=w)
    assert "stops\nany commit" in p.read_text() and "`asbuilt affected`" in p.read_text()
    assert any("asbuilt brief" in l for l in w.log)


def test_an_upgrade_says_what_is_new_where_a_project_wrote_its_own_section(tmp_path):
    p = tmp_path / "CLAUDE.md"
    p.write_text("# Mine\n\n`livedocs stamp` the notes you change.\n")
    w = install.Writer(tmp_path)
    install.install_agents_block(tmp_path, "docs/vault", w=w)
    assert p.read_text() == "# Mine\n\n`livedocs stamp` the notes you change.\n"
    assert any("`livedocs` are now `asbuilt`" in l and "asbuilt brief" in l for l in w.log)
    p.write_text("# Mine\n\nRun `asbuilt brief` first.\n")
    w = install.Writer(tmp_path)
    install.install_agents_block(tmp_path, "docs/vault", w=w)
    assert not w.log
