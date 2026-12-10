from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from .models import BARE_CURRENCIES, Transaction

# Fallback for instrument rows whose order has no cash leg. Only exchanges
# where every listing settles in one currency belong here: Toronto (.TMX)
# lists both CAD and USD classes, so its rows must get the cash-leg currency.
_EXCHANGE_CURRENCY: dict[str, str] = {
    ".NYSE": "USD",
    ".NASDAQ": "USD",
    ".ARCA": "USD",
    ".BATS": "USD",
    ".AMEX": "USD",
    ".US": "USD",
    ".SOMX": "SEK",
}


def _build_orderid_currency_map(raw: list[dict]) -> dict[str, str]:
    """Map each TRADE order to the currency of its cash leg.

    Each TRADE order in Exante has paired rows with the same orderId: the
    instrument leg (asset = symbolId) and the cash leg (asset is a bare
    currency). The cash leg's asset is the empirical settlement currency.

    AUTOCONVERSION rows (broker-internal forex bridging EUR↔USD↔CAD↔SEK
    around the trade) share the same orderId but are NOT the settlement
    currency, so we filter to operationType == "TRADE" only.
    """
    mapping: dict[str, str] = {}
    for r in raw:
        if r.get("operationType") != "TRADE":
            continue
        oid = r.get("orderId")
        asset = r.get("asset")
        if oid and asset in BARE_CURRENCIES:
            mapping[oid] = asset
    return mapping


def _derive_currency(
    asset: str,
    symbol_id: str | None,
    orderid_currency_map: dict[str, str] | None = None,
    order_id: str | None = None,
) -> str | None:
    if asset in BARE_CURRENCIES:
        return asset

    # Forex: EUR/USD.E.FX → settlement in USD
    if asset.endswith(".FX"):
        parts = asset.split("/")
        return parts[1].split(".")[0] if len(parts) == 2 else None

    if orderid_currency_map and order_id and order_id in orderid_currency_map:
        return orderid_currency_map[order_id]

    for suffix, currency in _EXCHANGE_CURRENCY.items():
        if asset.endswith(suffix):
            return currency

    if symbol_id:
        for suffix, currency in _EXCHANGE_CURRENCY.items():
            if symbol_id.endswith(suffix):
                return currency

    return None


def _parse_date(value: str | None) -> date | None:
    if value is None:
        return None
    return date.fromisoformat(value)


def parse_transactions(path: str | Path) -> list[Transaction]:
    with open(path) as f:
        raw = json.load(f)

    orderid_currency_map = _build_orderid_currency_map(raw)

    transactions: list[Transaction] = []
    for r in raw:
        asset = r["asset"]
        symbol_id = r.get("symbolId")
        order_id = r.get("orderId")
        currency = _derive_currency(asset, symbol_id, orderid_currency_map, order_id)

        t = Transaction(
            uuid=r["uuid"],
            timestamp=r["timestamp"],
            value_date=_parse_date(r.get("valueDate")),
            account_id=r["accountId"],
            symbol_id=symbol_id,
            operation_type=r["operationType"],
            sum=Decimal(str(r["sum"])),
            transaction_price=Decimal(str(r["transactionPrice"]))
            if r.get("transactionPrice") is not None
            else None,
            asset=asset,
            currency=currency,
            order_id=r.get("orderId"),
            parent_uuid=r.get("parentUuid"),
            comment=r.get("comment"),
            id=r["id"],
        )
        transactions.append(t)

    transactions.sort(key=lambda t: (t.timestamp, t.id))
    return transactions


def is_instrument_trade(t: Transaction) -> bool:
    if t.operation_type != "TRADE":
        return False
    return t.transaction_price is not None and t.asset not in BARE_CURRENCIES
