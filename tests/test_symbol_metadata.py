"""Tests for symbol_metadata module — InstrumentKind classification."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pit_exante.models import InstrumentKind, UnknownInstrumentError, UnknownTypeError
from pit_exante.symbol_metadata import classify, get_symbol_type

ROOT = Path(__file__).parent.parent

# Minimal in-memory fixtures (independent of data/ files)
_SYMBOLS = {
    "ACME.US": {"symbolType": "CFD", "name": "Acme CFD"},
    "ACME.NYSE": {"symbolType": "STOCK", "name": "Acme"},
    "GLOBEX.NASDAQ": {"symbolType": "STOCK", "name": "Globex"},
    "INITECH.ARCA": {"symbolType": "STOCK", "name": "Initech ETF"},
    "MYSTERY.X": {"symbolType": "WEIRD_TYPE", "name": "Mystery instrument"},
}
_OVERRIDES = {
    "DELISTED.ARCA": "STOCK",
    "MAPLE/U.TMX": "STOCK",
    "EUR/USD.E.FX": "FX",
}


class TestClassify:
    def test_cfd_symbol_is_derivative(self):
        assert classify("ACME.US", _SYMBOLS, _OVERRIDES) == InstrumentKind.DERIVATIVE

    def test_stock_symbol_is_security(self):
        assert classify("ACME.NYSE", _SYMBOLS, _OVERRIDES) == InstrumentKind.SECURITY

    def test_unknown_symbol_raises(self):
        with pytest.raises(UnknownInstrumentError) as exc:
            classify("DOES_NOT_EXIST", _SYMBOLS, _OVERRIDES)
        assert "DOES_NOT_EXIST" in str(exc.value)

    def test_unknown_type_raises(self):
        with pytest.raises(UnknownTypeError) as exc:
            classify("MYSTERY.X", _SYMBOLS, _OVERRIDES)
        assert "WEIRD_TYPE" in str(exc.value)

    @pytest.mark.parametrize("symbol_type", ["OPTION", "FUTURE", "BOND"])
    def test_types_without_a_rule_of_their_own_raise(self, symbol_type):
        with pytest.raises(UnknownTypeError, match=symbol_type):
            classify("X", {"X": {"symbolType": symbol_type}}, {})

    def test_override_used_when_404(self):
        # DELISTED.ARCA not in _SYMBOLS but in _OVERRIDES
        assert classify("DELISTED.ARCA", _SYMBOLS, _OVERRIDES) == InstrumentKind.SECURITY

    def test_override_fx_is_unknown_type(self):
        # FX is intentionally NOT in EXANTE_TYPE_TO_KIND — calculator handles fee
        # event from FX trades as SECURITY directly; classify() must
        # raise so caller knows symbol classification is not applicable.
        with pytest.raises(UnknownTypeError):
            classify("EUR/USD.E.FX", _SYMBOLS, _OVERRIDES)

    def test_classify_uses_symbolType_only_not_rollover_history(self):
        # Intent guard: classifier must not introspect rollover events.
        # Function signature has only (symbol_id, symbols, overrides) — by
        # construction it cannot peek at rollover history. This test pins
        # the API surface so a future "improvement" adding rollover-based
        # heuristic would require changing the signature (visible diff).
        import inspect

        sig = inspect.signature(classify)
        assert list(sig.parameters) == ["symbol_id", "symbols", "overrides"]


class TestGetSymbolType:
    def test_returns_metadata_symbolType(self):
        assert get_symbol_type("ACME.US", _SYMBOLS, _OVERRIDES) == "CFD"

    def test_returns_override(self):
        assert get_symbol_type("DELISTED.ARCA", _SYMBOLS, _OVERRIDES) == "STOCK"

    def test_metadata_takes_precedence_over_override(self):
        # If symbol exists in both, metadata wins (more authoritative)
        symbols = {"X": {"symbolType": "STOCK"}}
        overrides = {"X": "CFD"}
        assert get_symbol_type("X", symbols, overrides) == "STOCK"


class TestExampleMetadata:
    def test_every_example_instrument_is_classified(self):
        symbols = json.loads((ROOT / "examples" / "symbols.json").read_text())
        kinds = {sid: classify(sid, symbols, {}) for sid in symbols}
        assert kinds["ACME.US"] == InstrumentKind.DERIVATIVE
        assert all(k == InstrumentKind.SECURITY for sid, k in kinds.items() if sid != "ACME.US")
