"""Stamps must not look like secrets to scanners (GitGuardian flagged a user's stamps.jsonl, 2026-09-28)."""

import json
import re

import pytest

from asbuilt import install, stamps as st

pytestmark = pytest.mark.unit

# The exact line GitGuardian flagged (stamp format v1, of livedocs 0.1), trimmed to the relevant binding.
V1_LINE = json.dumps({
    "note": "Modules/ALCF Gateway.md", "note_hash": "sha256:" + "41a9" * 16,
    "bindings": {"benchmark/src/smbench/alcf/auth.py#get_access_token": {
        "sig": "5d95c969dc260ad9", "deco": "", "qualnames": ["get_access_token"],
        "members": {"get_access_token": "4bda567785f5c517"}}},
    "mentions": {"benchmark/src/smbench/alcf/auth.py#get_access_token": [["get_access_token", 26]]},
    "unresolved": [], "stamped": "2026-09-28T14:37:48Z", "by": "human", "verdict": "ack",
    "reason": "r", "dangling": [], "snapshot": False})

# A secret-ish key mapped straight to a bare hex string: the shape generic detectors match.
SECRET_SHAPE = re.compile(r'"[^"]*(token|secret|key|password|passwd|auth|sig)[^"]*"\s*:\s*"[0-9a-f]{12,}"', re.I)


def test_a_stamp_has_no_secret_shape_and_round_trips():
    assert SECRET_SHAPE.search(V1_LINE)  # sanity: the regex reproduces the incident
    target = "benchmark/src/smbench/alcf/auth.py#get_access_token"
    s = st.Stamp("Modules/ALCF Gateway.md", "sha256:" + "41a9" * 16,
                 {target: st.Binding("5d95c969dc260ad9", "0f1e2d3c4b5a6978", ["get_access_token"], {"get_access_token": "py3:4bda567785f5c517"})},
                 {target: [["get_access_token", 26]]}, [], "2026-09-28T14:37:48Z", "human", st.ACK, "r")
    out = s.to_json()
    assert not SECRET_SHAPE.search(out), out
    assert out.startswith('{"v":3,"note":') and '"fp":"drift:5d95c969dc260ad9","deco":"ast:0f1e2d3c4b5a6978"' in out
    assert '["get_access_token","py3:4bda567785f5c517"]' in out
    assert st.Stamp.from_json(out) == s  # `ast:` on the decorators is no old hash


def test_gitguardian_config_created_and_merged(tmp_path):
    p, changed = install.install_gitguardian(tmp_path, "docs/vault")
    text = p.read_text()
    assert changed and "version: 2" in text and "'drift.lock'" in text and "'**/.asbuilt/stamps.jsonl'" in text
    assert install.install_gitguardian(tmp_path, "docs/vault") == (p, False)  # idempotent

    existing = tmp_path / "other"
    existing.mkdir()
    (existing / ".gitguardian.yaml").write_text("version: 2\nsecret:\n  ignored_paths:\n    - 'fixtures/*'\n  show_secrets: false\n")
    p2, changed2 = install.install_gitguardian(existing, "vault")
    t2 = p2.read_text()
    assert changed2 and "    - 'fixtures/*'" in t2 and "    - 'drift.lock'" in t2 and "  show_secrets: false" in t2
    assert t2.count("ignored_paths:") == 1 and t2.count("secret:") == 1


@pytest.mark.parametrize("before, after", [
    # another section has a key of the same name, which scanners of secrets don't read
    ("iac:\n  ignored_paths:\n    - infra/old\nsecret:\n  ignored_paths:\n    - tests/**\n",
     "iac:\n  ignored_paths:\n    - infra/old\nsecret:\n  ignored_paths:\n    - 'drift.lock'\n"),
    ("iac:\n  ignored_paths:\n    - drift.lock\n", "    - drift.lock\nsecret:\n  ignored_paths:\n    - 'drift.lock'\n"),
    # the section's own indentation, and a comment after the key
    ("secret:  # ours\n    show_secrets: false\n", "secret:  # ours\n    ignored_paths:\n      - 'drift.lock'\n"),
    ("secret:\n    ignored_paths:  # fixtures\n    - tests/**\n", "    ignored_paths:  # fixtures\n    - 'drift.lock'\n"),
])
def test_the_paths_go_in_the_section_that_scanners_of_secrets_read(tmp_path, before, after):
    p = tmp_path / ".gitguardian.yaml"
    p.write_text("version: 2\n" + before)
    assert install.install_gitguardian(tmp_path, "vault") == (p, True)
    assert after in p.read_text()
    assert install.install_gitguardian(tmp_path, "vault") == (p, False)


@pytest.mark.parametrize("text", ['secret:\n  ignored_paths: ["tests/**"]\n', "secret: {show_secrets: false}\n"])
def test_a_list_on_one_line_is_left_to_its_owner(tmp_path, text):
    """A second key of the same name went in above it. YAML readers take the last one, so neither side's paths
    were safe."""
    p = tmp_path / ".gitguardian.yaml"
    p.write_text(text)
    w = install.Writer(tmp_path)
    assert install.install_gitguardian(tmp_path, "vault", w=w) == (p, False) and p.read_text() == text
    assert w.log[0].startswith("CHECK .gitguardian.yaml") and "'drift.lock'" in w.log[0] and "'vault/.asbuilt/stamps.jsonl'" in w.log[0]
