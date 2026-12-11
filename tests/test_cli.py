"""Tests for the command line: arguments, and how a stop reaches the user."""

from __future__ import annotations

import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest

from pit_exante import cli
from pit_exante.classifier import UnknownOperationTypeError


@pytest.fixture
def nbp_state():
    from pit_exante import nbp

    saved = (nbp._CACHE_PATH, nbp._cache, nbp._cache_loaded, nbp._cache_dirty)
    yield
    nbp._CACHE_PATH, nbp._cache, nbp._cache_loaded, nbp._cache_dirty = saved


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


def test_a_single_year_report_matches_the_full_run(tmp_path, monkeypatch, nbp_state):
    from pit_exante import nbp

    examples = Path(__file__).parent.parent / "examples"
    cache = tmp_path / "nbp_cache.json"
    cache.write_bytes((examples / "nbp_cache.json").read_bytes())
    monkeypatch.setattr(nbp, "_fetch_from_api", lambda currency, d: pytest.fail(f"network: {currency} {d}"))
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

    assert (tmp_path / "out" / "pit_2024.txt").read_text(encoding="utf-8") == (
        examples / "output" / "pit_2024.txt"
    ).read_text(encoding="utf-8")


def _export(tmp_path: Path, rows: list[dict]) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    path = data / "transactions.json"
    path.write_text(json.dumps(rows))
    return path


def _row(**fields) -> dict:
    return {
        "uuid": "u1",
        "id": 1,
        "timestamp": 1_736_942_400_000,
        "valueDate": "2025-01-15",
        "accountId": "ABC1234.001",
        "symbolId": None,
        "operationType": "TRADE",
        "sum": "1",
        "transactionPrice": None,
        "asset": "USD",
        "orderId": None,
        "parentUuid": None,
        "comment": None,
        **fields,
    }


class TestStops:
    def test_a_stop_prints_its_message_without_a_traceback(self, tmp_path, capsys, nbp_state):
        path = _export(tmp_path, [_row(operationType="MYSTERY")])
        out = tmp_path / "out"

        with pytest.raises(SystemExit) as stop:
            cli.main(["--transactions", str(path), "--output", str(out)])

        err = capsys.readouterr().err
        assert stop.value.code == 1
        assert "Stopped, no report written:\nUnknown operationType 'MYSTERY'" in err
        assert "--traceback" in err
        assert not out.exists()

    def test_the_command_shows_no_traceback(self, tmp_path):
        path = _export(tmp_path, [_row(operationType="MYSTERY")])

        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "pit_exante.cli",
                "--transactions",
                str(path),
                "--output",
                str(tmp_path / "out"),
            ],
            capture_output=True,
            text=True,
        )

        assert done.returncode == 1
        assert "Unknown operationType 'MYSTERY'" in done.stderr
        assert "Traceback" not in done.stderr

    def test_a_malformed_file_is_named(self, tmp_path, capsys, nbp_state):
        path = _export(tmp_path, [_row(operationType="MYSTERY")])
        (path.parent / "tax_years.json").write_text('{"u1": 2024,}')

        with pytest.raises(SystemExit):
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out")])

        assert f"{path.parent / 'tax_years.json'} is not valid JSON" in capsys.readouterr().err

    def test_a_malformed_row_is_named(self, tmp_path, capsys, nbp_state):
        path = _export(tmp_path, [_row(), _row(uuid="u2", valueDate="2025-13-01")])

        with pytest.raises(SystemExit):
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out")])

        assert f"Row 1 of {path} (uuid=u2) is not an Exante transaction" in capsys.readouterr().err

    def test_traceback_flag_raises_the_stop(self, tmp_path, nbp_state):
        path = _export(tmp_path, [_row(operationType="MYSTERY")])

        with pytest.raises(UnknownOperationTypeError):
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out"), "--traceback"])

    def test_unknown_instrument_message_is_printed_as_written(self, tmp_path, capsys, nbp_state):
        path = _export(tmp_path, [_row(symbolId="NOVA.NYSE", asset="NOVA.NYSE", transactionPrice="10")])

        with pytest.raises(SystemExit):
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out")])

        assert "\nSymbol 'NOVA.NYSE' not in metadata" in capsys.readouterr().err

    def test_a_bug_still_shows_its_traceback(self, tmp_path, monkeypatch, nbp_state):
        def broken(*args, **kwargs):
            raise TypeError("bug")

        monkeypatch.setattr(cli, "calculate", broken)
        path = _export(tmp_path, [_row()])

        with pytest.raises(TypeError, match="bug"):
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out")])


def test_summary_prints_the_dividend_tax_in_full_zloty(tmp_path, monkeypatch, capsys, nbp_state):
    from pit_exante import nbp

    examples = Path(__file__).parent.parent / "examples"
    cache = tmp_path / "nbp_cache.json"
    cache.write_bytes((examples / "nbp_cache.json").read_bytes())
    monkeypatch.setattr(nbp, "_fetch_from_api", lambda currency, d: pytest.fail(f"network: {currency} {d}"))
    cli.main(
        [
            "--transactions",
            str(examples / "transactions.json"),
            "--nbp-cache",
            str(cache),
            "--output",
            str(tmp_path / "out"),
            "--year",
            "2023",
        ]
    )

    assert "Div tax to pay:            8.00 PLN (exactly 8.15)" in capsys.readouterr().out
