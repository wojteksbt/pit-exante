from __future__ import annotations

from pathlib import Path

import pytest

from exports import StubRates
from pit_exante import nbp
from pit_exante.calculator import calculate
from pit_exante.nbp import NbpRates

EXAMPLES = Path(__file__).parent.parent / "examples"


def _refuse_network(currency, d):
    raise AssertionError(f"tests run offline: NBP rate {currency} {d} missing from examples/nbp_cache.json")


def calculate_offline(transactions_path: Path, nbp_cache: Path):
    """Run the calculator on a fixed rate cache with the NBP API disabled."""
    return calculate(transactions_path, rates=NbpRates(nbp_cache, fetch=_refuse_network))


@pytest.fixture(scope="session")
def example_run():
    """(reports, positions) for the synthetic export in examples/."""
    return calculate_offline(EXAMPLES / "transactions.json", EXAMPLES / "nbp_cache.json")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """A test that needs answers from the NBP API patches urlopen or NbpApi.fetch itself."""

    def refuse(*args, **kwargs):
        raise AssertionError("tests run offline: a test reached the NBP API")

    monkeypatch.setattr(nbp, "urlopen", refuse)


@pytest.fixture
def stable_nbp_rate():
    return StubRates()
