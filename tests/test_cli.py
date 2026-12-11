"""Tests for the command line: arguments, and how a stop reaches the user."""

from __future__ import annotations

import inspect
import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from exports import exante_row, write_export
from pit_exante import cli
from pit_exante.classifier import UnknownOperationTypeError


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
    monkeypatch.setattr(
        nbp.NbpApi, "fetch", lambda self, currency, d: pytest.fail(f"network: {currency} {d}")
    )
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


class TestStops:
    def test_a_stop_prints_its_message_without_a_traceback(self, tmp_path, capsys):
        path = write_export(tmp_path, [exante_row(operationType="MYSTERY")])
        out = tmp_path / "out"

        with pytest.raises(SystemExit) as stop:
            cli.main(["--transactions", str(path), "--output", str(out)])

        err = capsys.readouterr().err
        assert stop.value.code == 1
        assert "Stopped, no report written:\nUnknown operationType 'MYSTERY'" in err
        assert "--traceback" in err
        assert not out.exists()

    def test_the_command_shows_no_traceback(self, tmp_path):
        path = write_export(tmp_path, [exante_row(operationType="MYSTERY")])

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

    def test_a_malformed_file_is_named(self, tmp_path, capsys):
        path = write_export(tmp_path, [exante_row(operationType="MYSTERY")])
        (path.parent / "tax_years.json").write_text('{"test-uuid": 2024,}')

        with pytest.raises(SystemExit):
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out")])

        assert f"{path.parent / 'tax_years.json'} is not valid JSON" in capsys.readouterr().err

    def test_a_malformed_row_is_named(self, tmp_path, capsys):
        path = write_export(tmp_path, [exante_row(), exante_row(uuid="u2", valueDate="2025-13-01")])

        with pytest.raises(SystemExit):
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out")])

        assert f"Row 1 of {path} (uuid=u2) is not an Exante transaction" in capsys.readouterr().err

    def test_traceback_flag_raises_the_stop(self, tmp_path):
        path = write_export(tmp_path, [exante_row(operationType="MYSTERY")])

        with pytest.raises(UnknownOperationTypeError):
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out"), "--traceback"])

    def test_unknown_instrument_message_is_printed_as_written(self, tmp_path, capsys):
        path = write_export(
            tmp_path,
            [
                exante_row(
                    operationType="TRADE", symbolId="NOVA.NYSE", asset="NOVA.NYSE", transactionPrice="10"
                )
            ],
        )

        with pytest.raises(SystemExit):
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out")])

        assert "\nSymbol 'NOVA.NYSE' not in metadata" in capsys.readouterr().err

    @pytest.mark.parametrize("bug", [TypeError, ValueError, RuntimeError, KeyError])
    def test_a_bug_still_shows_its_traceback(self, tmp_path, monkeypatch, bug):
        def broken(*args, **kwargs):
            raise bug("bug")

        monkeypatch.setattr(cli, "calculate", broken)
        path = write_export(tmp_path, [exante_row()])

        with pytest.raises(bug, match="bug"):
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out")])

    def test_an_nbp_failure_is_a_stop(self, tmp_path, monkeypatch, capsys):
        from urllib.error import URLError

        def unreachable(*args, **kwargs):
            raise URLError("no route to host")

        monkeypatch.setattr("pit_exante.nbp.urlopen", unreachable)
        monkeypatch.setattr("pit_exante.nbp.time.sleep", lambda s: None)
        path = write_export(tmp_path, [exante_row()])

        with pytest.raises(SystemExit) as stop:
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out")])

        assert stop.value.code == 1
        assert "Stopped, no report written:\nNBP API failed after 4 attempts for USD 2024-01-14" in (
            capsys.readouterr().err
        )

    def test_a_cache_that_cannot_be_written_stops(self, tmp_path, monkeypatch, capsys):
        from pit_exante import nbp

        monkeypatch.setattr(nbp.NbpApi, "fetch", lambda self, currency, d: Decimal("4.0"))
        path = write_export(
            tmp_path, [exante_row(symbolId="AAPL.NASDAQ")], symbol_overrides={"AAPL.NASDAQ": "STOCK"}
        )
        cache = path.parent / "nbp_cache.json"
        cache.write_text("{}")
        cache.chmod(0o444)

        with pytest.raises(SystemExit) as stop:
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out")])

        assert stop.value.code == 1
        assert (
            f"Stopped, no report written:\n[Errno 13] Permission denied: '{cache}'" in capsys.readouterr().err
        )
        assert not (tmp_path / "out").exists()

    def test_a_file_in_another_encoding_is_named(self, tmp_path, capsys):
        path = write_export(tmp_path, [exante_row(operationType="MYSTERY")])
        (path.parent / "tax_years.json").write_bytes(b'{"test-uuid": "\xb3"}')

        with pytest.raises(SystemExit):
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out")])

        assert f"{path.parent / 'tax_years.json'} is not valid JSON" in capsys.readouterr().err

    def test_a_timestamp_out_of_range_names_its_row(self, tmp_path, capsys):
        path = write_export(tmp_path, [exante_row(uuid="far", timestamp=10**20)])

        with pytest.raises(SystemExit):
            cli.main(["--transactions", str(path), "--output", str(tmp_path / "out")])

        assert f"Row 0 of {path} (uuid=far) is not an Exante transaction" in capsys.readouterr().err


def test_summary_prints_the_dividend_tax_in_full_zloty(tmp_path, monkeypatch, capsys):
    from pit_exante import nbp

    examples = Path(__file__).parent.parent / "examples"
    cache = tmp_path / "nbp_cache.json"
    cache.write_bytes((examples / "nbp_cache.json").read_bytes())
    monkeypatch.setattr(
        nbp.NbpApi, "fetch", lambda self, currency, d: pytest.fail(f"network: {currency} {d}")
    )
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


def test_a_rate_fetched_before_a_stop_stays_in_the_cache(tmp_path, monkeypatch):
    from pit_exante import nbp

    monkeypatch.setattr(nbp.NbpApi, "fetch", lambda self, currency, d: Decimal("4.0"))
    path = write_export(tmp_path, [exante_row(), exante_row(uuid="u2", id=2, operationType="MYSTERY")])

    with pytest.raises(SystemExit):
        cli.main(["--transactions", str(path), "--output", str(tmp_path / "out")])

    assert json.loads((path.parent / "nbp_cache.json").read_text()) == {"USD_2024-01-14": "4.0"}
