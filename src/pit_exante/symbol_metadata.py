"""STOCK vs CFD (security vs derivative) from Exante's symbolType, with manual overrides for delisted symbols.

FX is intentionally NOT in EXANTE_TYPE_TO_KIND. Manual currency exchange at
broker (EUR/USD.E.FX with sum=0 P&L, only commission booked) is handled
directly in calculator.py — the resulting fee event gets kind=SECURITY because
it's a broker commission, not a forex derivative trade.
"""

from __future__ import annotations

from .models import (
    InstrumentKind,
    UnknownInstrumentError,
    UnknownTypeError,
)

EXANTE_TYPE_TO_KIND: dict[str, InstrumentKind] = {
    "STOCK": InstrumentKind.SECURITY,
    "BOND": InstrumentKind.SECURITY,
    "FUND": InstrumentKind.SECURITY,
    "CFD": InstrumentKind.DERIVATIVE,
    "FUTURE": InstrumentKind.DERIVATIVE,
    "OPTION": InstrumentKind.DERIVATIVE,
}


def get_symbol_type(
    symbol_id: str,
    symbols: dict[str, dict],
    overrides: dict[str, str],
) -> str:
    """Metadata wins over override if both present."""
    if symbol_id in symbols:
        return symbols[symbol_id]["symbolType"]
    if symbol_id in overrides:
        return overrides[symbol_id]
    raise UnknownInstrumentError(
        f"Symbol {symbol_id!r} not in metadata (symbols.json) nor overrides "
        f"(symbol_overrides.json), both next to the transactions file. Run "
        f"pit-exante-download to refresh metadata, or add the symbol to the overrides."
    )


def classify(
    symbol_id: str,
    symbols: dict[str, dict],
    overrides: dict[str, str],
) -> InstrumentKind:
    symbol_type = get_symbol_type(symbol_id, symbols, overrides)
    if symbol_type not in EXANTE_TYPE_TO_KIND:
        raise UnknownTypeError(symbol_type, symbol_id)
    return EXANTE_TYPE_TO_KIND[symbol_type]
