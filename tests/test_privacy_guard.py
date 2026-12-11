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


@pytest.mark.parametrize(
    "text",
    [
        "'12\\xa0345,67'",
        "12_345.67",
        "12\u202f345,67",
        "12\u2009345,67",
        "12\u2007345,67",
        "12  345,67",
        "'12\\u2009345,67'",
        "'12\\u2007345,67'",
        "12\u2009\u2009345,67",
        "12 \u2009345,67",
        "12\u00a0\u00a0345,67",
        "'12\\xa0\\xa0345,67'",
    ],
)
def test_amount_written_with_another_separator_is_caught(text):
    assert guard.amount_pattern("12345.67").search(guard.normalise(text))


@pytest.mark.parametrize(
    ("amount", "text"),
    [("54321.10", "54321.1"), ("54321.10", "54 321,10"), ("54321.10", "54321,1 zł"), ("54321.00", "54321.0")],
)
def test_amount_ending_in_zero_is_caught_without_it(amount, text):
    assert guard.amount_pattern(amount).search(text)


@pytest.mark.parametrize(
    ("amount", "text"),
    [
        ("54321.10", "54321.11"),
        ("54321.10", "54321.19"),
        ("54321.10", "54321.1.2"),
        ("54321.00", "54321.01"),
        ("54321.00", "54321.05"),
        ("54321.00", "54321.0.1"),
    ],
)
def test_amount_without_its_trailing_zero_does_not_match_a_neighbour(amount, text):
    assert not guard.amount_pattern(amount).search(text)


def test_whole_zloty_amounts(tmp_path):
    listing = tmp_path / "list.txt"
    listing.write_text("54321.00\n4321.56\n")
    patterns = guard.load_patterns(listing)
    assert guard.findings("PIT-8C poz. 35: 54 321 zł", patterns)
    assert guard.findings("koszt po zaokrągleniu 4322 zł", patterns)
    assert not guard.findings("4322.50", patterns)
