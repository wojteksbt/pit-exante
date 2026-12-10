"""Tests for CLI argument parsing."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from pit_exante import cli


class TestCli:
    def test_main_signature_includes_argv(self):
        sig = inspect.signature(cli.main)
        assert "argv" in sig.parameters

    def test_help_runs(self, capsys):
        with pytest.raises(SystemExit):
            cli.main(["--help"])
        captured = capsys.readouterr()
        assert "--transactions" in captured.out
        assert "--year" in captured.out


def test_a_single_year_report_matches_the_full_run(tmp_path, monkeypatch):
    from pit_exante import nbp

    examples = Path(__file__).parent.parent / "examples"
    cache = tmp_path / "nbp_cache.json"
    cache.write_bytes((examples / "nbp_cache.json").read_bytes())
    saved = (nbp._CACHE_PATH, nbp._cache, nbp._cache_loaded, nbp._cache_dirty)
    monkeypatch.setattr(nbp, "_fetch_from_api", lambda currency, d: pytest.fail(f"network: {currency} {d}"))
    try:
        cli.main(
            [
                "--transactions",
                str(examples / "transactions.json"),
                "--nbp-cache",
                str(cache),
                "--output",
                str(tmp_path / "out"),
                "--year",
                "2024",
            ]
        )
    finally:
        nbp._CACHE_PATH, nbp._cache, nbp._cache_loaded, nbp._cache_dirty = saved

    assert (tmp_path / "out" / "pit_2024.txt").read_text(encoding="utf-8") == (
        examples / "output" / "pit_2024.txt"
    ).read_text(encoding="utf-8")
