"""Write the synthetic Exante export in examples/: fictional instruments, one fictional account.

The scenario covers what the report has to render: a loss year followed by a
profit year (loss carry-forward note), US and Canadian dividends with
withholding above and at the treaty rate, a stock split, a fund whose country
comes from its ISIN, a CFD with an overnight rollover, a broker fee, a currency
conversion, a broker reimbursement and a stock short sale still open at year end.

    uv run python examples/generate.py
    uv run pit-exante --transactions examples/transactions.json --output examples/output

The second command fetches the NBP rates it needs into examples/nbp_cache.json.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

HERE = Path(__file__).parent
ACCOUNT = "ABC1234.001"

SYMBOLS = {
    "ACME.NYSE": ("STOCK", "US0000000001", "US", "USD"),
    "GLOBEX.NASDAQ": ("STOCK", "US0000000002", "US", "USD"),
    "INITECH.ARCA": ("STOCK", "US0000000003", "US", "USD"),
    "HOOLI.NASDAQ": ("STOCK", "US0000000004", "US", "USD"),
    "MAPLE.TMX": ("STOCK", "CA0000000005", "CA", "CAD"),
    "NORD.XETRA": ("STOCK", "IE0000000006", "DE", "EUR"),
    "ACME.US": ("CFD", "US0000000001", "US", "USD"),
}


class Export:
    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.orders = 0

    def _row(self, day: date, op: str, asset: str, amount: str, **extra) -> dict:
        ts = datetime(day.year, day.month, day.day, 15, 30, len(self.rows) % 60, tzinfo=UTC)
        row = {
            "uuid": f"00000000-0000-4000-8000-{len(self.rows) + 1:012d}",
            "id": len(self.rows) + 1,
            "timestamp": int(ts.timestamp() * 1000),
            "valueDate": day.isoformat(),
            "accountId": ACCOUNT,
            "symbolId": None,
            "operationType": op,
            "sum": amount,
            "transactionPrice": None,
            "asset": asset,
            "orderId": None,
            "orderPos": None,
            "parentUuid": None,
            "comment": None,
        }
        row.update(extra)
        self.rows.append(row)
        return row

    def trade(
        self, day: date, symbol: str, qty: str, price: str, commission: str, cash_leg: str | None = "auto"
    ) -> None:
        self.orders += 1
        order = f"order-{self.orders:04d}"
        currency = SYMBOLS[symbol][3] if symbol in SYMBOLS else symbol.split("/")[1].split(".")[0]
        settle = day + timedelta(days=1)
        self._row(
            settle, "TRADE", symbol, qty, symbolId=symbol, transactionPrice=price, orderId=order, orderPos=1
        )
        if cash_leg == "auto":
            cash_leg = f"{-Decimal(qty) * Decimal(price):.2f}"
        if cash_leg is not None:
            self._row(settle, "TRADE", currency, cash_leg, symbolId=symbol, orderId=order, orderPos=2)
        self._row(day, "COMMISSION", currency, f"-{commission}", symbolId=symbol, orderId=order, orderPos=3)

    def dividend(self, day: date, symbol: str, shares: int, per_share: str, wht_pct: int) -> None:
        currency = SYMBOLS[symbol][3]
        gross = shares * Decimal(per_share)
        tax = (gross * wht_pct / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        comment = (
            f"{shares}.0 shares {day.isoformat()} dividend {symbol} {gross:.2f} {currency} "
            f"({per_share} per share) tax {tax:.2f} {currency} ({wht_pct}.0%)"
        )
        div = self._row(day, "DIVIDEND", currency, f"{gross:.2f}", symbolId=symbol, comment=comment)
        self._row(day, "TAX", currency, f"{-tax:.2f}", symbolId=symbol, parentUuid=div["uuid"])


def build() -> list[dict]:
    x = Export()
    x._row(date(2023, 1, 9), "FUNDING/WITHDRAWAL", "USD", "50000.00")

    x.trade(date(2023, 2, 14), "INITECH.ARCA", "80", "52.40", "2.00")
    x.trade(date(2023, 3, 1), "GLOBEX.NASDAQ", "100", "61.10", "2.00")
    x.dividend(date(2023, 6, 15), "GLOBEX.NASDAQ", 100, "0.25", 15)
    x.trade(date(2023, 9, 19), "INITECH.ARCA", "-80", "44.15", "2.00")
    x.dividend(date(2023, 12, 14), "GLOBEX.NASDAQ", 100, "0.25", 15)

    x.trade(date(2024, 1, 10), "ACME.NYSE", "40", "120.00", "2.00")
    x.trade(date(2024, 2, 6), "MAPLE.TMX", "300", "18.20", "3.00")
    x.dividend(date(2024, 4, 15), "MAPLE.TMX", 300, "0.40", 25)
    x.dividend(date(2024, 6, 13), "GLOBEX.NASDAQ", 100, "0.27", 15)
    x._row(
        date(2024, 7, 1), "STOCK SPLIT", "GLOBEX.NASDAQ", "100",
        symbolId="GLOBEX.NASDAQ", transactionPrice="0", comment="Stock split 2 for 1",
    )  # fmt: skip
    x.trade(date(2024, 8, 20), "ACME.NYSE", "-15", "151.30", "2.00")
    x.dividend(date(2024, 10, 15), "MAPLE.TMX", 300, "0.40", 25)
    x.dividend(date(2024, 12, 12), "GLOBEX.NASDAQ", 200, "0.14", 15)

    x.trade(date(2025, 1, 8), "EUR/USD.E.FX", "-5000", "1.0321", "1.50", cash_leg=None)
    x.trade(date(2025, 2, 4), "NORD.XETRA", "60", "41.80", "4.00")
    x.trade(date(2025, 3, 11), "ACME.US", "30", "140.00", "1.50", cash_leg=None)
    x._row(
        date(2025, 3, 12), "ROLLOVER", "USD", "-1.84", symbolId="ACME.US",
        comment="long 30 ACME.US from 2025-03-12 till 2025-03-13",
    )  # fmt: skip
    x.trade(date(2025, 3, 27), "ACME.US", "-30", "131.50", "1.50", cash_leg="-255.00")
    x._row(date(2025, 5, 20), "SPECIAL FEE", "EUR", "-42.00", comment="Custody fee")
    x.dividend(date(2025, 4, 15), "MAPLE.TMX", 300, "0.42", 25)
    x.dividend(date(2025, 6, 12), "GLOBEX.NASDAQ", 200, "0.15", 15)
    x.trade(date(2025, 7, 22), "ACME.NYSE", "-25", "163.80", "2.00")
    x.trade(date(2025, 9, 16), "NORD.XETRA", "-60", "47.25", "4.00")
    x.trade(date(2025, 10, 7), "GLOBEX.NASDAQ", "-120", "38.90", "2.00")
    x._row(date(2025, 10, 21), "REIMBURSEMENT", "USD", "48.60")
    x.trade(date(2025, 11, 18), "HOOLI.NASDAQ", "-10", "212.40", "2.00")
    x.dividend(date(2025, 12, 11), "GLOBEX.NASDAQ", 80, "0.15", 15)
    return x.rows


def symbols() -> dict:
    out = {}
    for symbol_id, (symbol_type, isin, country, currency) in SYMBOLS.items():
        ticker, exchange = symbol_id.split(".")
        out[symbol_id] = {
            "symbolId": symbol_id,
            "symbolType": symbol_type,
            "ticker": ticker,
            "exchange": exchange,
            "country": country,
            "currency": currency,
            "name": f"{ticker.title()} (fictional)",
            "identifiers": {"ISIN": isin},
        }
    return out


def main() -> None:
    (HERE / "transactions.json").write_text(json.dumps(build(), indent=2) + "\n")
    (HERE / "symbols.json").write_text(json.dumps(symbols(), indent=2) + "\n")
    (HERE / "symbol_overrides.json").write_text(json.dumps({"OLDCO.NYSE": "STOCK"}, indent=2) + "\n")


if __name__ == "__main__":
    main()
