"""Rows and files of a synthetic Exante export for tests that build their own."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path


def exante_row(**fields) -> dict:
    """One row of an Exante transactions export; by default a USD dividend booked 2024-01-15 12:00 UTC."""
    return {
        "uuid": "test-uuid",
        "id": 1,
        "timestamp": 1705320000000,
        "valueDate": "2024-01-15",
        "accountId": "TEST0001.001",
        "symbolId": None,
        "operationType": "DIVIDEND",
        "sum": "1.0",
        "transactionPrice": None,
        "asset": "USD",
        "orderId": None,
        "parentUuid": None,
        "comment": None,
        **fields,
    }


def write_export(
    tmp_path: Path,
    transactions: list[dict],
    symbol_overrides: dict | None = None,
    symbols: dict | None = None,
) -> Path:
    """transactions.json, and the optional symbol_overrides.json and symbols.json, in one data directory."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = data_dir / "transactions.json"
    path.write_text(json.dumps(transactions))
    if symbol_overrides is not None:
        (data_dir / "symbol_overrides.json").write_text(json.dumps(symbol_overrides))
    if symbols is not None:
        (data_dir / "symbols.json").write_text(json.dumps(symbols))
    return path


class StubRates:
    """NBP rates for tests: 1 for PLN and 4.0 for any other currency, unless `by` gives the rate."""

    def __init__(self, by: Callable[[str, date], Decimal] | None = None) -> None:
        self.by = by

    def rate(self, currency: str, transaction_date: date) -> Decimal:
        if self.by is not None:
            return self.by(currency, transaction_date)
        return Decimal("1") if currency == "PLN" else Decimal("4.0")
