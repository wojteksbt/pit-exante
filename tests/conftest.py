from __future__ import annotations

from pathlib import Path

import pytest

from pit_exante import nbp
from pit_exante.calculator import calculate

EXAMPLES = Path(__file__).parent.parent / "examples"


def _refuse_network(currency, d):
    raise AssertionError(f"tests run offline: NBP rate {currency} {d} missing from examples/nbp_cache.json")


def calculate_offline(transactions_path: Path, nbp_cache: Path):
    """Run the calculator on a fixed rate cache with the NBP API disabled, restoring nbp's module state after."""
    saved = (nbp._CACHE_PATH, nbp._cache, nbp._cache_loaded, nbp._cache_dirty, nbp._fetch_from_api)
    nbp.use_cache(nbp_cache)
    nbp._fetch_from_api = _refuse_network
    try:
        return calculate(transactions_path)
    finally:
        nbp._CACHE_PATH, nbp._cache, nbp._cache_loaded, nbp._cache_dirty, nbp._fetch_from_api = saved


@pytest.fixture(scope="session")
def example_run():
    """(reports, positions) for the synthetic export in examples/."""
    return calculate_offline(EXAMPLES / "transactions.json", EXAMPLES / "nbp_cache.json")
