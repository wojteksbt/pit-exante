from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "privacy_guard", Path(__file__).parent.parent / "tools" / "privacy_guard.py"
)
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)

# Split so that this file does not trip the guard it tests.
LINK = "https://claude.ai/code/" + "session_abc"


@pytest.mark.parametrize(
    "text", ["koszt 12345.67 PLN", "koszt 12345,67", "12 345,67 zł", "12 345,67", "(12,345.67)"]
)
def test_amount_is_caught_in_every_spelling(text):
    assert guard.amount_pattern("12345.67").search(text)


@pytest.mark.parametrize("text", ["112345.67", "12345.678", "2345.67", "12345.6", "12345.67.2024"])
def test_amount_does_not_match_a_neighbour(text):
    assert not guard.amount_pattern("12345.67").search(text)


def test_list_entries_and_regexes(tmp_path):
    listing = tmp_path / "list.txt"
    listing.write_text("# private\n4321.09\nre:ACC\\d{4}\n")
    patterns = guard.load_patterns(listing)
    assert guard.findings("dywidendy 4 321,09 PLN", patterns) == [(1, "entry from the private list")]
    assert guard.findings("konto ACC0001", patterns) == [(1, "entry from the private list")]
    assert guard.findings("nothing here", patterns) == []


def test_session_link_is_refused_without_a_list():
    assert guard.findings(f"Claude-Session: {LINK}", []) == [(1, "Claude session link")]


def test_commit_message_comment_lines_are_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIVACY_GUARD_LIST", str(tmp_path / "missing.txt"))
    msg = tmp_path / "COMMIT_EDITMSG"
    msg.write_text("Fix rounding\n\n# Claude-Session: lines starting with # are stripped by git\n")
    assert guard.main(["--commit-msg", str(msg)]) == 0
    msg.write_text(f"Fix rounding\n\nClaude-Session: {LINK}\n")
    assert guard.main(["--commit-msg", str(msg)]) == 1
