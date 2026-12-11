"""The committed sample in examples/ is what the generator and the calculator produce today."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from pit_exante.report import write_reports

EXAMPLES = Path(__file__).parent.parent / "examples"


def _generator():
    spec = importlib.util.spec_from_file_location("examples_generate", EXAMPLES / "generate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_transactions_match_the_generator():
    generate = _generator()
    assert json.loads((EXAMPLES / "transactions.json").read_text()) == generate.build()
    assert json.loads((EXAMPLES / "symbols.json").read_text()) == generate.symbols()


@pytest.mark.parametrize("name", ["pit_2023.txt", "pit_2024.txt", "pit_2025.txt", "pit_all.csv"])
def test_sample_report_is_current(example_run, tmp_path, name):
    reports, _ = example_run
    write_reports(reports, tmp_path)
    expected = (EXAMPLES / "output" / name).read_text(encoding="utf-8")
    assert (tmp_path / name).read_text(encoding="utf-8") == expected, (
        "examples/output is stale: rerun `uv run pit-exante --transactions examples/transactions.json "
        "--output examples/output` and review the diff"
    )
