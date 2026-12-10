"""Fail-fast guards for tax anomalies (ADR-0002): over-refund, unknown country, cross-year refund, CFD dividend, unknown instrument."""

import json
from datetime import UTC
from decimal import Decimal
from pathlib import Path

import pytest

from pit_exante import calculator

# Timestamps — use 2024 dates so any NBP lookup hits a stable epoch.
# (get_rate is mocked in fixtures below, so the values are nominal.)
TS_2024_01_15 = 1705320000000  # 2024-01-15 12:00 UTC
TS_2024_01_15_PLUS_3MIN = TS_2024_01_15 + 3 * 60 * 1000  # >2 min, fails timestamp match
TS_2025_02_03 = 1738580400000  # 2025-02-03 12:00 UTC


@pytest.fixture
def stable_nbp_rate(monkeypatch):
    """Make get_rate deterministic — return 4.0 for any non-PLN, 1.0 for PLN."""

    def fake_get_rate(currency, transaction_date):
        return Decimal("1") if currency == "PLN" else Decimal("4.0")

    monkeypatch.setattr(calculator, "get_rate", fake_get_rate)


def _txn(**overrides):
    """Build an Exante-style transaction dict with sensible defaults."""
    base = {
        "uuid": "test-uuid",
        "id": 1,
        "timestamp": TS_2024_01_15,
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
    }
    base.update(overrides)
    return base


def _write_run(
    tmp_path: Path,
    transactions: list[dict],
    symbol_overrides: dict | None = None,
    symbols: dict | None = None,
) -> Path:
    """Write transactions.json, and optionally symbol_overrides.json and symbols.json, into one data dir."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    txn_path = data_dir / "transactions.json"
    txn_path.write_text(json.dumps(transactions))
    if symbol_overrides is not None:
        (data_dir / "symbol_overrides.json").write_text(json.dumps(symbol_overrides))
    if symbols is not None:
        (data_dir / "symbols.json").write_text(json.dumps(symbols))
    return txn_path


class TestOverRefund:
    def test_refund_exceeding_original_wht_raises(self, tmp_path, stable_nbp_rate):
        # AAPL.NASDAQ dividend 100 USD with WHT 15. Then standalone US TAX refund
        # of 20 USD (positive sum, refund) — exceeds the 15 WHT → over-refund.
        txns = [
            _txn(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                symbolId="AAPL.NASDAQ",
                operationType="DIVIDEND",
                sum="100.0",
                asset="AAPL.NASDAQ",
            ),
            _txn(
                uuid="tax1",
                id=2,
                timestamp=TS_2024_01_15 + 1000,
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="-15.0",
                asset="USD",
                parentUuid="div1",
            ),
            # Standalone US TAX refund (no parentUuid, comment with symbol).
            # Timestamp >2 min after dividend → _match_tax_by_timestamp fails →
            # falls into parent_div lookup → over-refund.
            _txn(
                uuid="refund1",
                id=3,
                timestamp=TS_2024_01_15 + 3 * 24 * 3600 * 1000,  # 3 days later
                valueDate="2024-01-18",
                symbolId=None,
                operationType="US TAX",
                sum="20.0",
                asset="USD",
                comment="2 shares ExD 2024-01-15 PD 2024-01-15 dividend AAPL.NASDAQ 100.00 USD",
            ),
        ]
        path = _write_run(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(ValueError, match="Over-refund detected"):
            calculator.calculate(path)


class TestPlnDividendUnknownCountry:
    def test_pln_dividend_unknown_exchange_raises(self, tmp_path, stable_nbp_rate):
        # PLN dividend with unrecognized exchange → derive_country returns "??"
        # → fail-fast (we don't know which UPO rate applies for an unknown source).
        # asset="PLN" makes parser._derive_currency return PLN; symbolId points to
        # an unknown exchange (.WSE not in _EXCHANGE_COUNTRY).
        txns = [
            _txn(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                symbolId="MYSTERY.WSE",
                operationType="DIVIDEND",
                sum="50.0",
                asset="PLN",
            ),
        ]
        path = _write_run(tmp_path, txns, symbol_overrides={"MYSTERY.WSE": "STOCK"})
        with pytest.raises(ValueError, match="Unknown country for PLN dividend"):
            calculator.calculate(path)


class TestUnknownCountry:
    def test_eur_dividend_unknown_exchange_raises(self, tmp_path, stable_nbp_rate):
        from pit_exante.country import UnknownCountryError

        txns = [
            _txn(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                symbolId="SAP.XETRA",
                operationType="DIVIDEND",
                sum="100.0",
                asset="EUR",
            ),
        ]
        path = _write_run(tmp_path, txns, symbol_overrides={"SAP.XETRA": "STOCK"})
        with pytest.raises(UnknownCountryError, match="_EXCHANGE_COUNTRY"):
            calculator.calculate(path)

    def test_message_names_every_table_to_extend(self):
        from pit_exante.country import UnknownCountryError

        msg = str(UnknownCountryError("x"))
        for table in ("_EXCHANGE_COUNTRY", "_COUNTRY_UPO_RATE", "COUNTRY_FULL_NAME"):
            assert table in msg

    def test_sale_unknown_exchange_raises_before_any_file_is_written(self, tmp_path, stable_nbp_rate):
        from pit_exante import cli
        from pit_exante.country import UnknownCountryError

        ts_2023 = TS_2024_01_15 - 365 * 86_400_000
        ts_sell = TS_2024_01_15 + 86_400_000
        txns = [
            _txn(
                uuid="d23",
                id=1,
                timestamp=ts_2023,
                valueDate="2023-01-15",
                symbolId="AAPL.NASDAQ",
                operationType="DIVIDEND",
                sum="10",
                asset="USD",
            ),
            _txn(
                uuid="b",
                id=2,
                operationType="TRADE",
                symbolId="SAP.XETRA",
                sum="10",
                asset="SAP.XETRA",
                transactionPrice="100",
                orderId="o1",
            ),
            _txn(
                uuid="bc",
                id=3,
                operationType="TRADE",
                symbolId="SAP.XETRA",
                sum="-1000",
                asset="EUR",
                orderId="o1",
            ),
            _txn(
                uuid="s",
                id=4,
                operationType="TRADE",
                symbolId="SAP.XETRA",
                sum="-10",
                asset="SAP.XETRA",
                transactionPrice="50",
                timestamp=ts_sell,
                valueDate="2024-01-16",
                orderId="o2",
            ),
            _txn(
                uuid="sc",
                id=5,
                operationType="TRADE",
                symbolId="SAP.XETRA",
                sum="500",
                asset="EUR",
                timestamp=ts_sell,
                valueDate="2024-01-16",
                orderId="o2",
            ),
        ]
        path = _write_run(tmp_path, txns, symbol_overrides={"SAP.XETRA": "STOCK", "AAPL.NASDAQ": "STOCK"})
        out = tmp_path / "out"
        out.mkdir()
        for name in ("pit_2023.txt", "pit_2024.txt", "pit_all.csv"):
            (out / name).write_text("STALE")

        with pytest.raises(UnknownCountryError, match="SAP.XETRA"):
            cli.main(["--transactions", str(path), "--output", str(out)])

        assert {f.name: f.read_text() for f in out.iterdir()} == {
            "pit_2023.txt": "STALE",
            "pit_2024.txt": "STALE",
            "pit_all.csv": "STALE",
        }

    def test_tax_refund_for_unknown_exchange_without_dividend_raises(self, tmp_path, stable_nbp_rate):
        from pit_exante.country import UnknownCountryError

        txns = [
            _txn(
                uuid="t1",
                id=1,
                operationType="US TAX",
                sum="5.0",
                asset="EUR",
                comment="10 shares ExD 2024-01-10 PD 2024-01-15 dividend SAP.XETRA 50.00 EUR",
            ),
        ]
        path = _write_run(tmp_path, txns, symbol_overrides={"SAP.XETRA": "STOCK"})
        with pytest.raises(UnknownCountryError, match="SAP.XETRA"):
            calculator.calculate(path)


class TestRefundCrossYear:
    def test_refund_in_later_year_raises(self, tmp_path, stable_nbp_rate):
        # Dividend in 2024, standalone US TAX refund in 2025 → cross-year.
        txns = [
            _txn(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                valueDate="2024-01-15",
                symbolId="AAPL.NASDAQ",
                operationType="DIVIDEND",
                sum="100.0",
                asset="AAPL.NASDAQ",
            ),
            _txn(
                uuid="tax1",
                id=2,
                timestamp=TS_2024_01_15 + 1000,
                valueDate="2024-01-15",
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="-15.0",
                asset="USD",
                parentUuid="div1",
            ),
            # Smaller than the withheld tax, so only the cross-year guard can fire
            _txn(
                uuid="refund1",
                id=3,
                timestamp=TS_2025_02_03,
                valueDate="2025-02-03",
                symbolId=None,
                operationType="US TAX",
                sum="5.0",
                asset="USD",
                comment="2 shares ExD 2024-01-15 PD 2024-01-15 dividend AAPL.NASDAQ 100.00 USD",
            ),
        ]
        path = _write_run(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(ValueError, match="Refund cross-year detected"):
            calculator.calculate(path)


class TestCfdDividendRaises:
    def test_dividend_on_cfd_raises(self, tmp_path, stable_nbp_rate):
        # Dividend on a symbol classified as CFD → DERIVATIVE → fail-fast.
        # No anomaly at parsing stage — the fail-fast happens in post-loop
        # kind classification.
        txns = [
            _txn(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                symbolId="FAKE.CFD",
                operationType="DIVIDEND",
                sum="10.0",
                asset="USD",
            ),
        ]
        path = _write_run(tmp_path, txns, symbol_overrides={"FAKE.CFD": "CFD"})
        with pytest.raises(ValueError, match="CFD/derivative dividend not supported"):
            calculator.calculate(path)


class TestUnknownInstrumentRaises:
    def test_dividend_on_unknown_symbol_raises(self, tmp_path, stable_nbp_rate):
        # Dividend on a symbol with no metadata and no overrides → fail-fast
        # in the post-loop classification.
        txns = [
            _txn(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                symbolId="UNKNOWN.SYM",
                operationType="DIVIDEND",
                sum="10.0",
                asset="USD",
            ),
        ]
        # No symbol_overrides written → empty dict
        path = _write_run(tmp_path, txns, symbol_overrides={})
        with pytest.raises(ValueError, match="Unknown instrument"):
            calculator.calculate(path)


class TestUnknownSymbolTypeRaises:
    """symbolType not in EXANTE_TYPE_TO_KIND (e.g. WARRANT, RIGHT, ETN) must
    bubble up as UnknownTypeError through `calculate()`, not silently default.
    Mirrors test_dividend_on_unknown_symbol_raises but exercises the post-loop
    classification path on a symbol with metadata-but-unknown-type.
    """

    def test_dividend_on_unknown_symbolType_raises(self, tmp_path, stable_nbp_rate):
        from pit_exante.models import UnknownTypeError

        txns = [
            _txn(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                symbolId="WAR.NYSE",
                operationType="DIVIDEND",
                sum="10.0",
                asset="WAR.NYSE",
            ),
        ]
        # Override declares WARRANT type — not in EXANTE_TYPE_TO_KIND.
        path = _write_run(tmp_path, txns, symbol_overrides={"WAR.NYSE": "WARRANT"})
        with pytest.raises((UnknownTypeError, ValueError)):
            calculator.calculate(path)


class TestTimezoneYearBoundary:
    """Timestamps near year boundary must be attributed using Polish
    timezone (CET = UTC+1), not UTC. A timestamp at 2024-12-31 23:30 UTC is
    2025-01-01 00:30 CET → must land in year 2025.
    """

    def test_late_dec_utc_lands_in_january_pl(self):
        from datetime import date, datetime
        from decimal import Decimal as D

        from pit_exante.calculator import _timestamp_date
        from pit_exante.models import Transaction

        ts_ms = int(datetime(2024, 12, 31, 23, 30, tzinfo=UTC).timestamp() * 1000)
        t = Transaction(
            uuid="t",
            timestamp=ts_ms,
            value_date=None,
            account_id="A",
            symbol_id=None,
            operation_type="DIVIDEND",
            sum=D("0"),
            transaction_price=None,
            asset="USD",
            currency="USD",
            order_id=None,
            parent_uuid=None,
            comment=None,
            id=1,
        )
        assert _timestamp_date(t) == date(2025, 1, 1)

    def test_early_jan_utc_stays_in_january_pl(self):
        from datetime import date, datetime
        from decimal import Decimal as D

        from pit_exante.calculator import _timestamp_date
        from pit_exante.models import Transaction

        ts_ms = int(datetime(2025, 1, 1, 0, 30, tzinfo=UTC).timestamp() * 1000)
        t = Transaction(
            uuid="t",
            timestamp=ts_ms,
            value_date=None,
            account_id="A",
            symbol_id=None,
            operation_type="DIVIDEND",
            sum=D("0"),
            transaction_price=None,
            asset="USD",
            currency="USD",
            order_id=None,
            parent_uuid=None,
            comment=None,
            id=2,
        )
        # 1:30 CET on Jan 1 → still Jan 1, year 2025.
        assert _timestamp_date(t) == date(2025, 1, 1)

    def test_dec_31_local_morning_stays_dec(self):
        from datetime import date, datetime
        from decimal import Decimal as D

        from pit_exante.calculator import _timestamp_date
        from pit_exante.models import Transaction

        # 2024-12-31 12:00 UTC → 13:00 CET → Dec 31, 2024.
        ts_ms = int(datetime(2024, 12, 31, 12, 0, tzinfo=UTC).timestamp() * 1000)
        t = Transaction(
            uuid="t",
            timestamp=ts_ms,
            value_date=None,
            account_id="A",
            symbol_id=None,
            operation_type="DIVIDEND",
            sum=D("0"),
            transaction_price=None,
            asset="USD",
            currency="USD",
            order_id=None,
            parent_uuid=None,
            comment=None,
            id=3,
        )
        assert _timestamp_date(t) == date(2024, 12, 31)


class TestReverseSplitOrchestration:
    """End-to-end test of CORPORATE_ACTION processing — removal + addition
    + fractional_cash payment legs, grouped by parent_uuid. Calculator must
    apply reverse split to FIFO and book fractional_cash as a SECURITY sale.
    """

    def test_reverse_split_with_fractional_cash(self, tmp_path, stable_nbp_rate):
        # Reverse 2:1 split: 100 shares → 50 shares + 0.5 fractional → cash payment.
        # Reality has 3 transactions sharing parent_uuid = "ca-parent".
        txns = [
            # Initial buy: 100 shares at $10.00 each
            _txn(
                uuid="buy1",
                id=1,
                timestamp=TS_2024_01_15,
                valueDate="2024-01-15",
                symbolId="SPLIT.NYSE",
                operationType="TRADE",
                sum="100.0",
                transactionPrice="10.00",
                asset="SPLIT.NYSE",
                orderId="o1",
            ),
            _txn(
                uuid="buy1c",
                id=2,
                timestamp=TS_2024_01_15,
                valueDate="2024-01-15",
                symbolId="SPLIT.NYSE",
                operationType="TRADE",
                sum="-1000.0",
                transactionPrice=None,
                asset="USD",
                orderId="o1",
            ),
            # CORPORATE_ACTION: removal of 100 old shares
            _txn(
                uuid="ca-remove",
                id=3,
                timestamp=TS_2024_01_15 + 100 * 24 * 3600 * 1000,
                valueDate="2024-04-25",
                symbolId="SPLIT.NYSE",
                operationType="CORPORATE ACTION",
                sum="-100.0",
                asset="SPLIT.NYSE",
                parentUuid="ca-parent",
            ),
            # CORPORATE_ACTION: addition of 50 new shares (transactionPrice required —
            # calculator only detects addition leg when ct.transaction_price is not None)
            _txn(
                uuid="ca-add",
                id=4,
                timestamp=TS_2024_01_15 + 100 * 24 * 3600 * 1000,
                valueDate="2024-04-25",
                symbolId="SPLIT.NYSE",
                operationType="CORPORATE ACTION",
                sum="50.0",
                transactionPrice="20.00",
                asset="SPLIT.NYSE",
                parentUuid="ca-parent",
            ),
            # CORPORATE_ACTION: fractional cash payment for the 0.5 leftover
            _txn(
                uuid="ca-cash",
                id=5,
                timestamp=TS_2024_01_15 + 100 * 24 * 3600 * 1000,
                valueDate="2024-04-25",
                symbolId="SPLIT.NYSE",
                operationType="CORPORATE ACTION",
                sum="11.0",
                asset="USD",
                parentUuid="ca-parent",
            ),
        ]
        path = _write_run(tmp_path, txns, symbol_overrides={"SPLIT.NYSE": "STOCK"})
        reports, _ = calculator.calculate(path)
        # Must produce a report for 2024 with at least one fractional_cash event
        r2024 = next((r for r in reports if r.year == 2024), None)
        assert r2024 is not None, "Expected 2024 report after reverse split"
        fractional = [e for e in r2024.pit38_events if e.event_type == "fractional_cash"]
        assert len(fractional) >= 1, (
            f"Expected at least one fractional_cash event; got events: "
            f"{[(e.event_type, e.symbol) for e in r2024.pit38_events]}"
        )
        # fractional_cash must be classified as SECURITY (papiery wartościowe)
        from pit_exante.models import InstrumentKind

        for e in fractional:
            assert e.kind == InstrumentKind.SECURITY, (
                f"fractional_cash event {e.symbol} kind {e.kind} != SECURITY"
            )
