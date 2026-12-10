from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from pit_exante import calculator
from pit_exante.country import UnknownCountryError
from pit_exante.models import InstrumentKind, Transaction, UnknownCurrencyError, YearReport
from pit_exante.report import generate_positions_report, generate_year_report

RATE = Decimal("4.0")
SYMBOLS = {
    "ACME.NYSE": {"symbolType": "STOCK", "identifiers": {"ISIN": "US0000000001"}},
    "ACME.US": {"symbolType": "CFD", "identifiers": {"ISIN": "US0000000001"}},
    "FUND.XETRA": {"symbolType": "STOCK", "identifiers": {"ISIN": "IE0000000006"}},
    "LUXFUND.XETRA": {"symbolType": "STOCK", "identifiers": {"ISIN": "LU0000000007"}},
    "ODD.XYZ": {"symbolType": "STOCK", "identifiers": {}},
}


@pytest.fixture(autouse=True)
def flat_rate(monkeypatch):
    monkeypatch.setattr(
        calculator, "get_rate", lambda currency, d: Decimal("1") if currency == "PLN" else RATE
    )


class _Export:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def row(self, when: datetime, op: str, asset: str, amount: str, **extra) -> None:
        self.rows.append(
            {
                "uuid": f"u{len(self.rows)}",
                "id": len(self.rows),
                "timestamp": int(when.timestamp() * 1000),
                "valueDate": when.date().isoformat(),
                "accountId": "ABC1234.001",
                "symbolId": None,
                "operationType": op,
                "sum": amount,
                "transactionPrice": None,
                "asset": asset,
                "orderId": None,
                "parentUuid": None,
                "comment": None,
                **extra,
            }
        )

    def trade(self, day: date, symbol: str, qty: str, price: str, cash: str | None, currency: str = "USD"):
        when = datetime(day.year, day.month, day.day, 15, 0, tzinfo=UTC)
        order = f"o{len(self.rows)}"
        self.row(when, "TRADE", symbol, qty, symbolId=symbol, transactionPrice=price, orderId=order)
        if cash is not None:
            self.row(when, "TRADE", currency, cash, symbolId=symbol, orderId=order)

    def run(self, tmp_path: Path) -> list[YearReport]:
        data = tmp_path / "data"
        data.mkdir(exist_ok=True)
        (data / "transactions.json").write_text(json.dumps(self.rows))
        (data / "symbols.json").write_text(json.dumps(SYMBOLS))
        reports, _ = calculator.calculate(data / "transactions.json")
        return reports


def _year(reports: list[YearReport], year: int) -> YearReport:
    return next(r for r in reports if r.year == year)


class TestStockShortSale:
    def _short_across_years(self) -> _Export:
        x = _Export()
        x.trade(date(2024, 11, 5), "ACME.NYSE", "-10", "50", "500")
        x.trade(date(2025, 2, 3), "ACME.NYSE", "10", "40", "-400")
        return x

    def test_opening_year_lists_the_sale_and_the_open_short(self, tmp_path):
        r2024 = _year(self._short_across_years().run(tmp_path), 2024)

        assert [(s.symbol, s.quantity) for s in r2024.stock_short_sales] == [("ACME.NYSE", Decimal("10"))]
        assert "KRÓTKA SPRZEDAŻ AKCJI" in generate_year_report(r2024)
        assert "Krótkie pozycje otwarte na 31.12.2024" in generate_positions_report(r2024)

    def test_income_lands_in_the_buyback_year(self, tmp_path):
        reports = self._short_across_years().run(tmp_path)
        r2025 = _year(reports, 2025)

        assert r2025.papiery_wart_income == Decimal("2000.00")
        assert r2025.papiery_wart_cost == Decimal("1600.00")
        assert r2025.open_short_positions == {}
        assert "Krótkie pozycje" not in generate_positions_report(r2025)

    def test_cfd_short_is_not_flagged(self, tmp_path):
        x = _Export()
        x.trade(date(2025, 5, 12), "ACME.US", "-10", "50", None)
        x.trade(date(2025, 5, 13), "ACME.US", "10", "45", "50")

        r2025 = _year(x.run(tmp_path), 2025)

        assert r2025.stock_short_sales == []
        assert r2025.pochodne_income == Decimal("200.00")


class TestYearEndPositions:
    def test_each_year_shows_its_own_closing_lots(self, tmp_path):
        x = _Export()
        x.trade(date(2024, 3, 1), "ACME.NYSE", "10", "50", "-500")
        x.trade(date(2025, 3, 1), "ACME.NYSE", "-4", "60", "240")
        reports = x.run(tmp_path)

        def qty(r: YearReport) -> Decimal:
            return sum(lot.quantity for lot in r.open_positions[("ABC1234", "ACME.NYSE")])

        assert qty(_year(reports, 2025)) == Decimal("6")
        assert "Pozycje otwarte na 31.12.2025" in generate_positions_report(_year(reports, 2025))


class TestCfdPriceComesFromTheInstrumentType:
    def test_large_pnl_cash_leg_is_not_taken_for_the_price(self, tmp_path):
        # The CFD's cash leg (P&L 400) exceeds half the traded value (300); only the type says it is not a price.
        x = _Export()
        x.trade(date(2025, 5, 5), "ACME.US", "10", "100", None)
        x.trade(date(2025, 5, 6), "ACME.US", "-10", "60", "-400")

        r2025 = _year(x.run(tmp_path), 2025)

        assert r2025.pochodne_cost == Decimal("1600.00")

    def test_security_uses_the_cash_leg(self, tmp_path):
        x = _Export()
        x.trade(date(2025, 5, 5), "ACME.NYSE", "3", "10.00", "-30.03")
        x.trade(date(2025, 5, 6), "ACME.NYSE", "-3", "11.00", "33.00")

        event = _year(x.run(tmp_path), 2025).papiery_wart_events[0]

        assert event.cost_pln == Decimal("120.12")


class TestUnknownCurrency:
    def test_trade_on_unmapped_exchange_without_cash_leg_raises(self, tmp_path):
        x = _Export()
        x.trade(date(2025, 5, 5), "ODD.XYZ", "10", "100", None)

        with pytest.raises(UnknownCurrencyError, match="ODD.XYZ"):
            x.run(tmp_path)


class TestPolishCalendarDate:
    def test_summer_late_evening_utc_is_the_next_polish_day(self):
        t = Transaction(
            uuid="u",
            timestamp=int(datetime(2025, 7, 1, 22, 30, tzinfo=UTC).timestamp() * 1000),
            value_date=None,
            account_id="A",
            symbol_id=None,
            operation_type="DIVIDEND",
            sum=Decimal("1"),
            transaction_price=None,
            asset="USD",
            currency="USD",
            order_id=None,
            parent_uuid=None,
            comment=None,
            id=1,
        )
        assert calculator._timestamp_date(t) == date(2025, 7, 2)


class TestCountryFromIsin:
    def test_fund_sale_on_a_fund_exchange_takes_the_isin_country(self, tmp_path):
        x = _Export()
        x.trade(date(2025, 2, 3), "FUND.XETRA", "10", "40", "-400", currency="EUR")
        x.trade(date(2025, 6, 3), "FUND.XETRA", "-10", "45", "450", currency="EUR")

        event = _year(x.run(tmp_path), 2025).papiery_wart_events[0]

        assert event.country == "IE"
        assert event.kind == InstrumentKind.SECURITY

    def test_isin_country_without_a_treaty_rate_raises(self, tmp_path):
        x = _Export()
        x.trade(date(2025, 2, 3), "LUXFUND.XETRA", "10", "40", "-400", currency="EUR")
        x.trade(date(2025, 6, 3), "LUXFUND.XETRA", "-10", "45", "450", currency="EUR")

        with pytest.raises(UnknownCountryError, match="'LU'"):
            x.run(tmp_path)
