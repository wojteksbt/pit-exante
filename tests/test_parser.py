"""Unit tests for parser module (pure logic, no data dependencies)."""

from decimal import Decimal

from pit_exante.models import Transaction
from pit_exante.parser import (
    _build_orderid_currency_map,
    _derive_currency,
    is_instrument_trade,
)


class TestDeriveCurrency:
    def test_nyse_is_usd(self):
        assert _derive_currency("ACME.NYSE", "ACME.NYSE") == "USD"

    def test_nasdaq_is_usd(self):
        assert _derive_currency("GLOBEX.NASDAQ", "GLOBEX.NASDAQ") == "USD"

    def test_arca_is_usd(self):
        assert _derive_currency("INITECH.ARCA", "INITECH.ARCA") == "USD"

    def test_bats_is_usd(self):
        assert _derive_currency("HOOLI.BATS", "HOOLI.BATS") == "USD"

    def test_us_cfd_exchange_is_usd(self):
        assert _derive_currency("ACME.US", "ACME.US") == "USD"

    def test_somx_is_sek(self):
        assert _derive_currency("NORDIC.SOMX", "NORDIC.SOMX") == "SEK"

    def test_forex_quote_currency(self):
        assert _derive_currency("EUR/USD.E.FX", None) == "USD"

    def test_malformed_forex_is_unknown(self):
        assert _derive_currency("EURUSD.FX", None) is None

    def test_bare_usd(self):
        assert _derive_currency("USD", None) == "USD"

    def test_bare_eur(self):
        assert _derive_currency("EUR", None) == "EUR"

    def test_bare_pln(self):
        assert _derive_currency("PLN", None) == "PLN"

    def test_fallback_uses_symbol_id(self):
        assert _derive_currency("UNKNOWN", "INITECH.ARCA") == "USD"

    def test_unknown_exchange_is_unknown_not_usd(self):
        assert _derive_currency("UNKNOWN", None) is None

    def test_cash_leg_decides_on_a_dual_currency_exchange(self):
        # Toronto lists USD-class units next to CAD shares; only the cash leg tells them apart.
        ccy_map = {"order-u": "USD"}
        assert _derive_currency("MAPLE/U.TMX", "MAPLE/U.TMX", ccy_map, "order-u") == "USD"

    def test_cash_leg_lookup_returns_cad(self):
        ccy_map = {"order-m": "CAD"}
        assert _derive_currency("MAPLE.TMX", "MAPLE.TMX", ccy_map, "order-m") == "CAD"

    def test_cash_leg_miss_falls_back_to_suffix(self):
        assert _derive_currency("GLOBEX.NASDAQ", "GLOBEX.NASDAQ", {"other": "EUR"}, "missing") == "USD"

    def test_tmx_without_cash_leg_is_unknown(self):
        assert _derive_currency("MAPLE/U.TMX", "MAPLE/U.TMX") is None


class TestBuildOrderidCurrencyMap:
    def test_trade_cash_leg_recorded(self):
        raw = [
            {"operationType": "TRADE", "orderId": "o1", "asset": "MAPLE/U.TMX", "symbolId": "MAPLE/U.TMX"},
            {"operationType": "TRADE", "orderId": "o1", "asset": "USD", "symbolId": "MAPLE/U.TMX"},
        ]
        assert _build_orderid_currency_map(raw) == {"o1": "USD"}

    def test_autoconversion_does_not_pollute_map(self):
        # AUTOCONVERSION shares orderId with TRADE but is broker-internal forex,
        # not the settlement currency. Must be filtered out.
        raw = [
            {"operationType": "TRADE", "orderId": "o1", "asset": "MAPLE.TMX", "symbolId": "MAPLE.TMX"},
            {"operationType": "TRADE", "orderId": "o1", "asset": "CAD", "symbolId": "MAPLE.TMX"},
            {"operationType": "AUTOCONVERSION", "orderId": "o1", "asset": "USD", "symbolId": None},
            {"operationType": "AUTOCONVERSION", "orderId": "o1", "asset": "CAD", "symbolId": None},
        ]
        assert _build_orderid_currency_map(raw) == {"o1": "CAD"}

    def test_commission_does_not_pollute_map(self):
        # COMMISSION shares orderId — should not contribute to map (the cash
        # leg of TRADE is the truth; commission is incidental).
        raw = [
            {
                "operationType": "TRADE",
                "orderId": "o1",
                "asset": "GLOBEX.NASDAQ",
                "symbolId": "GLOBEX.NASDAQ",
            },
            {"operationType": "TRADE", "orderId": "o1", "asset": "USD", "symbolId": "GLOBEX.NASDAQ"},
            {"operationType": "COMMISSION", "orderId": "o1", "asset": "USD", "symbolId": "GLOBEX.NASDAQ"},
        ]
        assert _build_orderid_currency_map(raw) == {"o1": "USD"}

    def test_skips_rows_without_orderid(self):
        raw = [
            {"operationType": "TRADE", "orderId": None, "asset": "USD", "symbolId": None},
            {"operationType": "DIVIDEND", "orderId": None, "asset": "USD", "symbolId": "GLOBEX.NASDAQ"},
        ]
        assert _build_orderid_currency_map(raw) == {}

    def test_skips_non_bare_assets(self):
        # The instrument-leg row (asset == symbolId) should not contribute.
        raw = [
            {
                "operationType": "TRADE",
                "orderId": "o1",
                "asset": "GLOBEX.NASDAQ",
                "symbolId": "GLOBEX.NASDAQ",
            },
        ]
        assert _build_orderid_currency_map(raw) == {}


class TestIsInstrumentTrade:
    def _make_trade(self, asset, price=Decimal("10"), op="TRADE"):
        return Transaction(
            uuid="test",
            timestamp=0,
            value_date=None,
            account_id="X",
            symbol_id=asset,
            operation_type=op,
            sum=Decimal("1"),
            transaction_price=price,
            asset=asset,
            currency="USD",
            order_id=None,
            parent_uuid=None,
            comment=None,
            id=0,
        )

    def test_instrument_trade_true(self):
        assert is_instrument_trade(self._make_trade("INITECH.ARCA")) is True

    def test_cash_leg_false(self):
        assert is_instrument_trade(self._make_trade("USD", price=None)) is False

    def test_bare_currency_with_price_false(self):
        assert is_instrument_trade(self._make_trade("USD", price=Decimal("1"))) is False

    def test_non_trade_false(self):
        assert is_instrument_trade(self._make_trade("INITECH.ARCA", op="COMMISSION")) is False
