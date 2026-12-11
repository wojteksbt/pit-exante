from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import assert_never
from zoneinfo import ZoneInfo

from .classifier import classify
from .country import UnknownCountryError, derive_country, is_below_upo_threshold, require_known, upo_rate
from .fifo import FifoEngine
from .models import (
    BARE_CURRENCIES,
    TAX_RATE,
    CountryDividend,
    DividendEvent,
    InstrumentKind,
    ShortSale,
    TaxCategory,
    TaxEvent,
    Transaction,
    UndeductedTaxRefund,
    UnknownCurrencyError,
    UnknownInstrumentError,
    YearReport,
    main_account,
    pit38_tax_due,
    read_json,
    to_pln,
)
from .nbp import get_rate, save_cache_if_dirty
from .parser import is_instrument_trade, parse_transactions
from .symbol_metadata import classify as classify_kind

# Stands in for the paper of a US tax recalculation booked without a dividend; not an instrument.
_US_TAX_RECALC = "US_TAX_RECALC"

_OVER_REFUND_NEXT_STEP = (
    "Compare the rows with the broker's statement before filing: the refund may belong to another dividend "
    "of the paper, or Exante refunded more than it withheld."
)
_UNLINKED_TAX_ROW_NEXT_STEP = (
    "Find in the broker's statement which dividend it belongs to, book it by hand and take the row out "
    "of the transactions file."
)


def _load_kind_lookup(
    transactions_path: Path,
    symbols_path: Path | None = None,
    overrides_path: Path | None = None,
) -> tuple[dict, dict]:
    """Load instrument metadata and manual symbolType overrides, by default from the transactions' directory.

    A missing file yields an empty dict: only a symbol that needs classifying
    and is in neither raises UnknownInstrumentError.
    """
    data_dir = Path(transactions_path).parent
    if symbols_path is None:
        symbols_path = data_dir / "symbols.json"
    if overrides_path is None:
        overrides_path = data_dir / "symbol_overrides.json"

    symbols: dict = {}
    if symbols_path.exists():
        symbols = read_json(symbols_path)

    overrides: dict = {}
    if overrides_path.exists():
        raw = read_json(overrides_path)
        overrides = {k: v for k, v in raw.items() if not k.startswith("_")}

    return symbols, overrides


def _classify_event_kind(
    event: TaxEvent,
    symbols: dict,
    overrides: dict,
) -> InstrumentKind:
    """Fees (including currency-conversion commissions) count as securities costs."""
    if event.event_type in ("rollover_cost", "rollover_income"):
        return InstrumentKind.DERIVATIVE
    if event.event_type == "fee":
        return InstrumentKind.SECURITY
    if event.event_type == "reimbursement":
        return InstrumentKind.OTHER_SOURCES
    return classify_kind(event.symbol, symbols, overrides)


def _effective_date(t: Transaction) -> date:
    if t.value_date is not None:
        return t.value_date
    return _timestamp_date(t)


_TZ_POLAND = ZoneInfo("Europe/Warsaw")


def _timestamp_date(t: Transaction) -> date:
    """Polish calendar date of the booking timestamp — the date dividends and their tax are dated by.

    The tax service's statements date them this way, not by valueDate
    (the payment date); see ADR-0003.
    """
    return datetime.fromtimestamp(t.timestamp / 1000, tz=_TZ_POLAND).date()


def _require[T](t: Transaction, value: T | None, missing: str) -> T:
    if value is None:
        raise ValueError(
            f"{t.operation_type} {t.sum} {t.asset} (uuid={t.uuid}) has {missing}. Check the row in the broker's "
            f"statement: if it has the field, download the history again (pit-exante-download); if not, ask "
            f"Exante to correct the row."
        )
    return value


def _require_currency(t: Transaction) -> str:
    if t.currency is None:
        raise UnknownCurrencyError(t)
    return t.currency


def _build_commission_map(transactions: list[Transaction]) -> dict[str, Decimal]:
    commissions: dict[str, Decimal] = defaultdict(Decimal)
    for t in transactions:
        if t.operation_type == "COMMISSION" and t.order_id:
            commissions[t.order_id] += abs(t.sum)
    return dict(commissions)


def _build_settlement_value_map(transactions: list[Transaction]) -> dict[str, Decimal]:
    """Traded value per order, taken from its cash leg.

    Exante cash legs contain the actual settlement amount which may differ
    slightly from qty × transactionPrice due to execution price precision.

    Only populated for single-fill orders. Multi-fill orders (partial executions)
    share cash legs across fills, making per-fill attribution impossible.
    """
    fills_per_order: dict[str, int] = defaultdict(int)
    for t in transactions:
        if (
            t.operation_type == "TRADE"
            and t.order_id
            and t.transaction_price is not None
            and t.asset not in BARE_CURRENCIES
        ):
            fills_per_order[t.order_id] += 1

    values: dict[str, Decimal] = {}
    for t in transactions:
        if (
            t.operation_type == "TRADE"
            and t.order_id
            and t.asset in BARE_CURRENCIES
            and fills_per_order.get(t.order_id, 0) == 1
        ):
            values[t.order_id] = values.get(t.order_id, Decimal("0")) + abs(t.sum)
    return values


def _build_execution_date_map(transactions: list[Transaction]) -> dict[str, date]:
    """Execution date per order.

    Exante COMMISSION valueDate is the trade execution date (T+0),
    while TRADE valueDate is the settlement date, a day or more later.
    """
    exec_dates: dict[str, date] = {}
    for t in transactions:
        if t.operation_type == "COMMISSION" and t.order_id and t.value_date and t.order_id not in exec_dates:
            exec_dates[t.order_id] = t.value_date
    return exec_dates


@dataclass
class _Orders:
    commission: dict[str, Decimal]
    execution_date: dict[str, date]
    settlement_value: dict[str, Decimal]

    @classmethod
    def index(cls, transactions: list[Transaction]) -> _Orders:
        return cls(
            commission=_build_commission_map(transactions),
            execution_date=_build_execution_date_map(transactions),
            settlement_value=_build_settlement_value_map(transactions),
        )

    def trade_date(self, t: Transaction) -> date:
        exec_date = self.execution_date.get(t.order_id) if t.order_id else None
        return exec_date or _effective_date(t)

    def commission_of(self, t: Transaction) -> Decimal:
        return self.commission.get(t.order_id, Decimal("0")) if t.order_id else Decimal("0")


def _fx_commission_event(t: Transaction, symbol: str, orders: _Orders) -> TaxEvent | None:
    commission = orders.commission_of(t)
    if commission <= 0:
        return None
    currency = _require_currency(t)
    tx_date = orders.trade_date(t)
    nbp_rate = get_rate(currency, tx_date)
    return TaxEvent(
        date=tx_date,
        symbol=symbol,
        account_id=t.account_id,
        event_type="fee",
        income_original=Decimal("0"),
        cost_original=commission,
        income_pln=Decimal("0"),
        cost_pln=to_pln(commission, nbp_rate),
        currency=currency,
        nbp_rate=nbp_rate,
        details=f"FX exchange commission: {symbol}",
    )


def _handle_trade(
    t: Transaction,
    symbol: str,
    kind: InstrumentKind,
    orders: _Orders,
    fifo: FifoEngine,
    tax_events: list[TaxEvent],
    stock_short_sales: list[ShortSale],
) -> None:
    currency = _require_currency(t)
    account = main_account(t.account_id)
    tx_date = orders.trade_date(t)
    commission = orders.commission_of(t)
    nbp_rate = get_rate(currency, tx_date)
    quantity = abs(t.sum)

    # A security's cash leg is the exact traded value; a CFD's is only the P&L difference.
    settlement = orders.settlement_value.get(t.order_id) if t.order_id else None
    if kind == InstrumentKind.SECURITY and settlement:
        price = settlement / quantity
    else:
        price = _require(t, t.transaction_price, "no transactionPrice")

    if t.sum > 0:
        if fifo.has_short_position(account, symbol):
            tax_events.append(
                fifo.buy_to_close(
                    account_id=account,
                    symbol=symbol,
                    buy_date=tx_date,
                    quantity=quantity,
                    buy_price=price,
                    currency=currency,
                    commission=commission,
                    nbp_rate_buy=nbp_rate,
                )
            )
        else:
            fifo.buy(
                account_id=account,
                symbol=symbol,
                buy_date=tx_date,
                quantity=quantity,
                price_per_unit=price,
                currency=currency,
                commission=commission,
                nbp_rate=nbp_rate,
            )
        return

    if fifo.has_long_position(account, symbol):
        tax_events.append(
            fifo.sell(
                account_id=account,
                symbol=symbol,
                sell_date=tx_date,
                quantity=quantity,
                sell_price=price,
                currency=currency,
                sell_commission=commission,
                nbp_rate_sell=nbp_rate,
            )
        )
        return

    fifo.sell_short(
        account_id=account,
        symbol=symbol,
        sell_date=tx_date,
        quantity=quantity,
        sell_price=price,
        currency=currency,
        commission=commission,
        nbp_rate=nbp_rate,
    )
    if kind == InstrumentKind.SECURITY:
        stock_short_sales.append(
            ShortSale(
                date=tx_date,
                symbol=symbol,
                account_id=account,
                quantity=quantity,
                price=price,
                currency=currency,
            )
        )


def _is_share_leg(t: Transaction) -> bool:
    if t.asset in BARE_CURRENCIES:
        return False
    return t.asset == t.symbol_id or bool(t.symbol_id and t.asset.startswith(t.symbol_id.split(".")[0]))


_CASH_PAIRING_DAYS = 7
_CORPORATE_ACTION_NEXT_STEP = (
    "Check the corporate action in the broker's statement; _corporate_action_events in calculator.py "
    "needs a rule for this layout."
)


def _corporate_action_events(transactions: list[Transaction]) -> dict[str, list[Transaction]]:
    """Rows of one corporate action, keyed by each row's uuid.

    An event is the share legs of one symbol on one day; a cash row joins the only event of its
    symbol up to a week earlier, since the broker pays the fraction a day or more after the swap.
    """
    by_symbol: dict[str, list[Transaction]] = defaultdict(list)
    for t in transactions:
        if t.operation_type == "CORPORATE ACTION" and t.symbol_id:
            by_symbol[t.symbol_id].append(t)

    events: dict[str, list[Transaction]] = {}
    for symbol, rows in by_symbol.items():
        share_days: dict[date, list[Transaction]] = defaultdict(list)
        cash_rows = []
        for r in rows:
            if _is_share_leg(r):
                share_days[_effective_date(r)].append(r)
            else:
                cash_rows.append(r)
        for day, legs in share_days.items():
            if sum(r.sum < 0 for r in legs) > 1 or sum(r.sum > 0 for r in legs) > 1:
                raise ValueError(
                    f"Corporate actions on {symbol} ({day.isoformat()}): more than one removal or addition "
                    f"of shares on one day, so they cannot be paired. {_CORPORATE_ACTION_NEXT_STEP}"
                )
        for c in cash_rows:
            day = _effective_date(c)
            near = [d for d in share_days if 0 <= (day - d).days <= _CASH_PAIRING_DAYS]
            if len(near) != 1 or any(not _is_share_leg(r) for r in share_days[near[0]]):
                raise ValueError(
                    f"Corporate action cash {c.sum} {c.asset} on {symbol} ({day.isoformat()}) cannot be paired "
                    f"with one share event of the {_CASH_PAIRING_DAYS} days before it. {_CORPORATE_ACTION_NEXT_STEP}"
                )
            share_days[near[0]].append(c)
        for legs in share_days.values():
            for r in legs:
                events[r.uuid] = legs
    return events


def _handle_corporate_action(
    t: Transaction,
    ca_events: dict[str, list[Transaction]],
    fifo: FifoEngine,
    tax_events: list[TaxEvent],
    processed_uuids: set[str],
) -> None:
    """Apply a reverse split: old shares removed, new ones added, the fraction paid in cash.

    The cash leg uses the NBP rate of its own payout date, as the tax service's statement does.
    """
    symbol = _require(t, t.symbol_id, "no symbolId")

    ca_txns = ca_events[t.uuid]
    for ct in ca_txns:
        processed_uuids.add(ct.uuid)

    removal = None
    addition = None
    fractional_cash = None
    for ct in ca_txns:
        if _is_share_leg(ct):
            if ct.sum < 0:
                removal = ct
            elif ct.sum > 0 and ct.transaction_price is not None:
                addition = ct
        elif ct.asset in BARE_CURRENCIES:
            fractional_cash = ct

    if not (removal and addition):
        legs = ", ".join(f"{ct.asset} {ct.sum}" for ct in ca_txns)
        raise ValueError(
            f"Corporate action on {symbol} ({_effective_date(t).isoformat()}) is not a reverse split "
            f"with old and new shares: {legs}. A cash takeover, spin-off or merger needs its own rule."
        )

    removal_date = _effective_date(removal)
    fifo_acct_removal = main_account(removal.account_id)
    currency = _require_currency(removal)
    nbp_rate = get_rate(currency, removal_date)
    cash_amount = Decimal(str(fractional_cash.sum)) if fractional_cash else None
    cash_nbp = (
        get_rate(_require_currency(fractional_cash), _effective_date(fractional_cash))
        if fractional_cash
        else nbp_rate
    )

    events = fifo.apply_reverse_split(
        account_id=fifo_acct_removal,
        symbol=symbol,
        reverse_date=removal_date,
        old_quantity=abs(removal.sum),
        new_quantity=addition.sum,
        fractional_cash=cash_amount,
        currency=currency,
        nbp_rate=cash_nbp,
    )
    tax_events.extend(events)


_TAX_YEAR = re.compile(r"TY(\d{4})\b")
_PAYMENT_DATE = re.compile(r"\bPD (\d{4})-\d{2}-\d{2}\b")


def _stated_year(comment: str | None) -> int | None:
    m = _TAX_YEAR.match(comment or "") or _PAYMENT_DATE.search(comment or "")
    return int(m.group(1)) if m else None


def _recalculation_date(t: Transaction, tx_date: date, tax_years: dict[str, int]) -> date:
    """Date a tax recalculation is reported under; one that corrects another tax year needs a recorded year (ADR-0013)."""
    corrected = _stated_year(t.comment)
    if corrected is None or corrected == tx_date.year:
        return tx_date
    chosen = tax_years.get(t.uuid)
    if chosen == tx_date.year:
        return tx_date
    if chosen == corrected:
        return date(corrected, 12, 31)
    raise ValueError(
        f"{t.operation_type} {t.sum} {t.currency} booked {tx_date.isoformat()} (uuid={t.uuid}) corrects tax year "
        f"{corrected}: {t.comment!r}. A refund belongs to {tx_date.year}, the year it was received (art. 45 ust. 3a "
        f"of the PIT act); for an additional withholding the act names no year. Write the chosen year under its uuid "
        f"in tax_years.json next to the transactions file: {corrected} means correcting that return, which for a "
        f"refund goes against art. 45 ust. 3a; {tx_date.year} keeps it in the year it was booked (ADR-0013)."
    )


def _tax_correction(
    t: Transaction, symbol: str, country: str, nbp_rate: Decimal, tax_years: dict[str, int]
) -> DividendEvent:
    """A tax row with no dividend to attach to; a refund (a positive row) lowers the tax paid."""
    return DividendEvent(
        date=_recalculation_date(t, _timestamp_date(t), tax_years),
        symbol=symbol,
        account_id=t.account_id,
        gross_amount=Decimal("0"),
        gross_amount_pln=Decimal("0"),
        tax_withheld=-t.sum,
        tax_withheld_pln=to_pln(-t.sum, nbp_rate),
        currency=_require_currency(t),
        nbp_rate=nbp_rate,
        comment=t.comment or "",
        country=country,
    )


def _paper_tax_correction(
    t: Transaction, symbol: str, country: str, nbp_rate: Decimal, tax_years: dict[str, int]
) -> DividendEvent:
    if t.operation_type == "US TAX":
        return _tax_correction(t, _US_TAX_RECALC, "US", nbp_rate, tax_years)
    return _tax_correction(t, symbol, country, nbp_rate, tax_years)


@dataclass
class _LaterYearRefund:
    row: Transaction
    received: date
    what: str
    year: int
    dividends: list[DividendEvent]
    rate: Decimal


def _book_later_year_refunds(refunds: list[_LaterYearRefund], reports: list[YearReport]) -> None:
    """A refund of tax withheld above the treaty limit and left undeducted changes no tax; one returning deducted
    tax, or more than was withheld, stops (ADR-0014)."""
    by_year = {r.year: r for r in reports}
    returned: dict[tuple[int, str], Decimal] = defaultdict(Decimal)
    refunded: dict[tuple[DividendEvent, ...], Decimal] = defaultdict(Decimal)
    for refund in refunds:
        t = refund.row
        if refund.dividends:
            key = tuple(refund.dividends)
            refunded[key] += t.sum
            if refunded[key] > sum(d.tax_withheld for d in refund.dividends):
                raise ValueError(
                    f"Over-refund detected: refund {t.sum} {t.currency} (uuid={t.uuid}) received "
                    f"{refund.received.isoformat()}, with the earlier refunds of the same tax, exceeds the tax "
                    f"withheld on {refund.what}. {_OVER_REFUND_NEXT_STEP}"
                )
        if not refund.dividends:
            raise _deducted_tax_refunded(refund)
        country = refund.dividends[0].country
        report = by_year.get(refund.year)
        paid = report.dividends_by_country.get(country) if report else None
        undeducted = paid.tax_paid_pln - paid.tax_to_deduct_pln if paid else Decimal("0")
        returned[(refund.year, country)] += to_pln(t.sum, refund.rate)
        if returned[(refund.year, country)] > undeducted:
            raise _deducted_tax_refunded(refund)
        by_year[refund.received.year].undeducted_tax_refunds.append(
            UndeductedTaxRefund(
                date=refund.received,
                symbol=refund.dividends[0].symbol,
                account_id=t.account_id,
                amount=t.sum,
                currency=_require_currency(t),
                dividend_year=refund.year,
            )
        )


def _deducted_tax_refunded(refund: _LaterYearRefund) -> ValueError:
    t, received = refund.row, refund.received
    cover = (
        f"the tax withheld above the treaty limit and not deducted in {refund.year} does not cover it, so it returns "
        f"deducted tax"
        if refund.dividends
        else f"the account has no {refund.what}, so whether it returns deducted tax is unknown"
    )
    return ValueError(
        f"Refund cross-year detected: {t.sum} {t.currency} received {received.isoformat()} (uuid={t.uuid}) relates "
        f"to {refund.what}, and {cover}. Under art. 45 ust. 3a of the PIT act the return for {refund.year} "
        f"stays as filed and the deducted part is added back in the return for {received.year}. No source names a "
        f"PIT-38 field for that add-back; the ways on record are PIT-36 for the year of the refund (Izba Skarbowa "
        f"w Warszawie, IPPB2/415-1047/08-6/MG, for a dividend settled in PIT-36), lowering the tax paid abroad in "
        f"section G of the PIT-38 for {received.year} (poz. 46, from 2025 poz. 48; by analogy to KIS "
        f"0113-KDIPT2-3.4011.550.2026.2.SJ), or an individual interpretation. Take the refund row out of the "
        f"transactions file and report the add-back by hand (ADR-0006)."
    )


def _later_year_withholding(t: Transaction, tx_date: date, what: str) -> ValueError:
    return ValueError(
        f"{t.operation_type} {t.sum} {t.currency} booked {tx_date.isoformat()} (uuid={t.uuid}) changes the tax "
        f"withheld on {what}, an earlier year. The PIT act names no "
        f"year for an additional withholding: decide it with a tax adviser, book it by hand and take the row out of "
        f"the transactions file."
    )


def _names_earlier_year(t: Transaction, tx_date: date) -> bool:
    stated = _stated_year(t.comment)
    return stated is not None and stated < tx_date.year


def _book_tax_row(div: DividendEvent, t: Transaction, rate: Decimal) -> None:
    amount = abs(t.sum)
    if t.sum > 0:
        div.tax_withheld -= amount
        div.tax_withheld_pln -= to_pln(amount, rate)
    else:
        div.tax_withheld += amount
        div.tax_withheld_pln += to_pln(amount, rate)


def _handle_tax_withheld(
    t: Transaction,
    dividend_events: list[DividendEvent],
    dividend_by_uuid: dict[str, DividendEvent],
    dividend_by_symbol_date: dict[tuple[str, str], list[DividendEvent]],
    dividend_txns_by_symbol: dict[str, list[tuple[int, DividendEvent]]],
    tax_to_dividend_map: dict[str, tuple[DividendEvent, Decimal, bool]],
    unlinked_tax_entries: list[Transaction],
    country_of: Callable[[str, str | None], str],
    tax_years: dict[str, int],
) -> _LaterYearRefund | None:
    tx_date = _timestamp_date(t)
    tax_amount = abs(t.sum)
    nbp_rate = get_rate(_require_currency(t), tx_date)
    tax_pln = to_pln(tax_amount, nbp_rate)

    parent = None
    if t.parent_uuid in dividend_by_uuid:
        div = dividend_by_uuid[t.parent_uuid]
        parent = (div, div.nbp_rate, False)
    elif t.parent_uuid in tax_to_dividend_map:
        parent = tax_to_dividend_map[t.parent_uuid]
    if parent is not None:
        div, parent_rate, parent_is_refund = parent
        if div.date.year < tx_date.year:
            if t.sum < 0:
                raise _later_year_withholding(
                    t, tx_date, f"the {div.symbol} dividend of {div.date.isoformat()}"
                )
            what = f"the {div.symbol} dividend of {div.date.isoformat()}"
            return _LaterYearRefund(t, tx_date, what, div.date.year, [div], parent_rate)
        rate = parent_rate if t.sum > 0 or parent_is_refund else nbp_rate
        _book_tax_row(div, t, rate)
        tax_to_dividend_map[t.uuid] = (div, rate, t.sum > 0)
        return None

    if (
        t.operation_type == "TAX"
        and not t.parent_uuid
        and t.symbol_id
        and not (t.sum > 0 and _names_earlier_year(t, tx_date))
    ):
        matched = _match_tax_by_timestamp(t, -t.sum, to_pln(-t.sum, nbp_rate), dividend_txns_by_symbol)
        if matched is None:
            unlinked_tax_entries.append(t)
        else:
            tax_to_dividend_map[t.uuid] = (matched, nbp_rate, t.sum > 0)
        return None

    unlinked = f"{t.operation_type} {t.sum} {t.currency} on {tx_date.isoformat()} (uuid={t.uuid}) links to no dividend"
    if t.parent_uuid:
        unlinked += f" (its parent {t.parent_uuid} is no dividend in the transactions file)"
    if not t.comment:
        raise ValueError(f"{unlinked} and has no comment naming one. {_UNLINKED_TAX_ROW_NEXT_STEP}")

    us_tax = t.operation_type == "US TAX"
    symbol = _parse_dividend_symbol_from_comment(t.comment)
    if not symbol:
        if not us_tax:
            raise ValueError(
                f"{unlinked} and its comment names no paper, so the country that took the tax is unknown. "
                f"{_UNLINKED_TAX_ROW_NEXT_STEP}"
            )
        dividend_events.append(_tax_correction(t, _US_TAX_RECALC, "US", nbp_rate, tax_years))
        return None

    if symbol not in dividend_txns_by_symbol:
        country = country_of(symbol, t.currency)
        if country == "??":
            raise UnknownCountryError(
                f"{t.currency} tax correction for {symbol} on {tx_date.isoformat()} (account={t.account_id})"
            )
        dividend_events.append(_paper_tax_correction(t, symbol, country, nbp_rate, tax_years))
        return None

    earlier = [
        (ts, ev)
        for ts, ev in dividend_txns_by_symbol.get(symbol, [])
        if main_account(ev.account_id) == main_account(t.account_id)
        and ev.gross_amount > 0
        and ts < t.timestamp
    ]
    payment = _PAYMENT_DATE.search(t.comment)
    named = [(ts, ev) for ts, ev in earlier if payment and payment.group(0) in ev.comment]
    stated = None if named else _stated_year(t.comment)
    if named:
        named_year = max(named, key=lambda x: x[0])[1].date.year
    else:
        named_year = stated if stated is not None else tx_date.year

    if named_year >= tx_date.year:
        sign_amount = tax_amount if t.sum < 0 else -tax_amount
        sign_pln = tax_pln if t.sum < 0 else -tax_pln
        matched = _match_tax_by_timestamp(
            t,
            sign_amount,
            sign_pln,
            dividend_txns_by_symbol,
            max_delta_ms=120_000,
            symbol_override=symbol,
        )
        if matched is not None:
            tax_to_dividend_map[t.uuid] = (matched, nbp_rate, t.sum > 0)
            return None

    if t.sum < 0:
        if named_year < tx_date.year:
            raise _later_year_withholding(t, tx_date, f"{symbol} dividends of {named_year}")
        key = (symbol, tx_date.isoformat())
        matching_divs = dividend_by_symbol_date.get(key, [])
        if not matching_divs:
            raise ValueError(
                f"Additional withholding {t.sum} {t.currency} for {symbol} on {tx_date.isoformat()} "
                f"(uuid={t.uuid}) matches no dividend paid that day. {_UNLINKED_TAX_ROW_NEXT_STEP}"
            )
        div = matching_divs[0]
        div.tax_withheld += tax_amount
        div.tax_withheld_pln += tax_pln
        return None

    # Per art. 11a ust. 3 a refund takes the NBP rate of the dividend whose tax it returns.
    parent_div = None
    if stated is not None and named_year < tx_date.year:
        of_year = [ev for _, ev in earlier if ev.date.year == named_year]
        if earlier:
            rate = max((ev.nbp_rate for ev in of_year), default=nbp_rate)
            return _LaterYearRefund(
                t, tx_date, f"{symbol} dividends of {named_year}", named_year, of_year, rate
            )
    elif earlier:
        parent_div = max(named or earlier, key=lambda x: x[0])[1]
        if parent_div.date.year < tx_date.year:
            what = f"the {symbol} dividend of {parent_div.date.isoformat()}"
            return _LaterYearRefund(t, tx_date, what, parent_div.date.year, [parent_div], parent_div.nbp_rate)

    if parent_div is not None:
        withheld = parent_div.tax_withheld
        parent_div.tax_withheld -= t.sum
        # The change of the rounded total at the dividend's rate, so rows booked at other rates keep their złoty.
        parent_div.tax_withheld_pln -= to_pln(withheld, parent_div.nbp_rate) - to_pln(
            parent_div.tax_withheld, parent_div.nbp_rate
        )
        if parent_div.tax_withheld < 0:
            raise ValueError(
                f"Over-refund detected: refund {t.sum} {t.currency} "
                f"(uuid={t.uuid}) exceeds original WHT for "
                f"{parent_div.symbol} on "
                f"{parent_div.date.isoformat()}. "
                f"parent.tax_withheld would become "
                f"{parent_div.tax_withheld}. "
                f"{_OVER_REFUND_NEXT_STEP}"
            )
        tax_to_dividend_map[t.uuid] = (parent_div, parent_div.nbp_rate, True)
        return None

    dividend_events.append(
        _paper_tax_correction(t, symbol, country_of(symbol, t.currency), nbp_rate, tax_years)
    )
    return None


def _parse_dividend_symbol_from_comment(comment: str) -> str | None:
    """Symbol named in a dividend or US TAX recalculation comment, or None for a recalculation of the whole year.

    Examples:
      '40 shares ExD 2024-03-04 PD 2024-03-15 dividend ACME.NYSE 10.00 USD ...'
      'TY2024 US TAX recalculation income Code: 06'
      'TY2025 H1 US TAX recalculation for GLOBEX.NASDAQ Income code:06'
    """
    m = re.search(r"dividend\s+(\S+)\s+\d", comment)
    if m:
        return m.group(1)

    m = re.search(r"recalculation\s+for\s+(\S+)", comment)
    if m:
        return m.group(1)

    return None


def _match_tax_by_timestamp(
    tax_txn: Transaction,
    tax_amount: Decimal,
    tax_pln: Decimal,
    dividend_txns_by_symbol: dict[str, list[tuple[int, DividendEvent]]],
    max_delta_ms: int = 60_000,
    symbol_override: str | None = None,
) -> DividendEvent | None:
    """Add the tax to the dividend of the same symbol booked closest in time and return it; None when none is near.

    Exante emits TAX and DIVIDEND with nearly identical timestamps (within ms)
    but different valueDates.
    tax_amount/tax_pln can be negative for refunds.
    """
    symbol = symbol_override or tax_txn.symbol_id
    if not symbol or symbol not in dividend_txns_by_symbol:
        return None

    best_div = None
    best_delta = float("inf")
    for ts, div_event in dividend_txns_by_symbol[symbol]:
        delta = abs(ts - tax_txn.timestamp)
        if delta < best_delta and delta < max_delta_ms:
            best_delta = delta
            best_div = div_event

    if best_div is not None:
        best_div.tax_withheld += tax_amount
        best_div.tax_withheld_pln += tax_pln
    return best_div


def calculate(
    transactions_path: str | Path,
    *,
    symbols_path: Path | None = None,
    overrides_path: Path | None = None,
    tax_years_path: Path | None = None,
) -> tuple[list[YearReport], dict]:
    """Compute per-year PIT reports from an Exante transactions export.

    Returns (reports, open_positions), open_positions being the FIFO long lots after the last transaction.
    """
    transactions = parse_transactions(transactions_path)
    orders = _Orders.index(transactions)
    symbols, overrides = _load_kind_lookup(Path(transactions_path), symbols_path, overrides_path)
    tax_years_path = tax_years_path or Path(transactions_path).parent / "tax_years.json"
    tax_years: dict[str, int] = read_json(tax_years_path) if tax_years_path.exists() else {}
    isin_by_symbol = {sid: (meta.get("identifiers") or {}).get("ISIN") for sid, meta in symbols.items()}

    def country_of(symbol: str, currency: str | None) -> str:
        return derive_country(symbol, currency, isin=isin_by_symbol.get(symbol))

    fifo = FifoEngine()
    tax_events: list[TaxEvent] = []
    dividend_events: list[DividendEvent] = []
    stock_short_sales: list[ShortSale] = []
    year_end: dict[int, tuple[dict, dict]] = {}

    dividend_by_uuid: dict[str, DividendEvent] = {}
    dividend_by_symbol_date: dict[tuple[str, str], list[DividendEvent]] = defaultdict(list)
    dividend_txns_by_symbol: dict[str, list[tuple[int, DividendEvent]]] = defaultdict(list)
    unlinked_tax_entries: list[Transaction] = []
    tax_to_dividend_map: dict[str, tuple[DividendEvent, Decimal, bool]] = {}
    later_year_refunds: list[_LaterYearRefund] = []

    stock_splits: dict[tuple[str, str], list[Transaction]] = defaultdict(list)

    for t in transactions:
        if t.operation_type == "STOCK SPLIT" and t.symbol_id:
            key = (t.symbol_id, t.value_date.isoformat() if t.value_date else "")
            stock_splits[key].append(t)

    ca_events = _corporate_action_events(transactions)

    processed_uuids: set[str] = set()
    current_year = _timestamp_date(transactions[0]).year if transactions else 0

    for t in transactions:
        while _timestamp_date(t).year > current_year:
            year_end[current_year] = fifo.snapshot()
            current_year += 1

        if t.uuid in processed_uuids:
            continue

        category = classify(t)

        match category:
            case TaxCategory.BUY | TaxCategory.SELL:
                if not is_instrument_trade(t):
                    continue
                symbol = _require(t, t.symbol_id, "no symbolId")
                if t.asset.endswith(".FX"):
                    fx_event = _fx_commission_event(t, symbol, orders)
                    if fx_event is not None:
                        tax_events.append(fx_event)
                    continue
                kind = classify_kind(symbol, symbols, overrides)
                _handle_trade(t, symbol, kind, orders, fifo, tax_events, stock_short_sales)

            case TaxCategory.COMMISSION:
                pass  # folded into its trade through _Orders.commission

            case TaxCategory.DIVIDEND:
                tx_date = _timestamp_date(t)
                currency = _require_currency(t)
                nbp_rate = get_rate(currency, tx_date)
                symbol = t.symbol_id or t.asset

                div_event = DividendEvent(
                    date=tx_date,
                    symbol=symbol,
                    account_id=t.account_id,
                    gross_amount=t.sum,
                    gross_amount_pln=to_pln(t.sum, nbp_rate),
                    tax_withheld=Decimal("0"),
                    tax_withheld_pln=Decimal("0"),
                    currency=currency,
                    nbp_rate=nbp_rate,
                    comment=t.comment or "",
                    country=country_of(symbol, currency),
                )
                dividend_events.append(div_event)
                dividend_by_uuid[t.uuid] = div_event
                dividend_by_symbol_date[(symbol, tx_date.isoformat())].append(div_event)
                dividend_txns_by_symbol[symbol].append((t.timestamp, div_event))

            case TaxCategory.TAX_WITHHELD:
                later_year_refund = _handle_tax_withheld(
                    t,
                    dividend_events,
                    dividend_by_uuid,
                    dividend_by_symbol_date,
                    dividend_txns_by_symbol,
                    tax_to_dividend_map,
                    unlinked_tax_entries,
                    country_of,
                    tax_years,
                )
                if later_year_refund is not None:
                    later_year_refunds.append(later_year_refund)
                    if later_year_refund.dividends:
                        latest = max(later_year_refund.dividends, key=lambda d: d.date)
                        tax_to_dividend_map[t.uuid] = (latest, later_year_refund.rate, True)

            case TaxCategory.SPLIT:
                symbol = _require(t, t.symbol_id, "no symbolId")
                comment = _require(t, t.comment, "no comment, so its ratio is unknown")
                tx_date = _effective_date(t)
                fifo_acct = main_account(t.account_id)

                key = (symbol, tx_date.isoformat())
                split_txns = stock_splits.get(key, [t])
                for st in split_txns:
                    processed_uuids.add(st.uuid)

                new_for_old, old_shares = FifoEngine.parse_split_ratio(comment)
                fifo.apply_split(
                    account_id=fifo_acct,
                    symbol=symbol,
                    new_for_old=new_for_old,
                    old_shares=old_shares,
                )

            case TaxCategory.CORPORATE_ACTION:
                _handle_corporate_action(t, ca_events, fifo, tax_events, processed_uuids)

            case TaxCategory.ROLLOVER_COST | TaxCategory.ROLLOVER_INCOME:
                tax_events.append(_rollover_event(t, category))

            case TaxCategory.FEE:
                tx_date = _effective_date(t)
                currency = _require_currency(t)
                nbp_rate = get_rate(currency, tx_date)
                event = TaxEvent(
                    date=tx_date,
                    symbol=t.symbol_id or "FEE",
                    account_id=t.account_id,
                    event_type="fee",
                    income_original=Decimal("0"),
                    cost_original=abs(t.sum),
                    income_pln=Decimal("0"),
                    cost_pln=to_pln(abs(t.sum), nbp_rate),
                    currency=currency,
                    nbp_rate=nbp_rate,
                    details=f"Fee: {t.sum} {currency} — {t.comment or ''}",
                )
                tax_events.append(event)

            case TaxCategory.REIMBURSEMENT:
                tx_date = _effective_date(t)
                if t.currency not in BARE_CURRENCIES:
                    raise ValueError(
                        f"REIMBURSEMENT in unsupported currency {t.currency!r} "
                        f"(uuid={t.uuid}, date={tx_date.isoformat()}). "
                        f"Add the currency to BARE_CURRENCIES in models.py and "
                        f"_VALID_NBP_CURRENCIES in nbp.py."
                    )
                nbp_rate = get_rate(t.currency, tx_date)
                amount_orig = abs(t.sum)
                amount_pln = to_pln(amount_orig, nbp_rate)
                event = TaxEvent(
                    date=tx_date,
                    symbol=t.symbol_id or "REIMBURSEMENT",
                    account_id=t.account_id,
                    event_type="reimbursement",
                    income_original=amount_orig,
                    cost_original=Decimal("0"),
                    income_pln=amount_pln,
                    cost_pln=Decimal("0"),
                    currency=t.currency,
                    nbp_rate=nbp_rate,
                    details=f"Broker reimbursement (PIT-36 other sources): {t.sum} {t.currency} — uuid={t.uuid}",
                )
                tax_events.append(event)

            case TaxCategory.SKIP:
                pass

            case _:
                assert_never(category)

    if transactions:
        year_end[current_year] = fifo.snapshot()

    # A tax row can be booked a moment before its dividend; retry now that all dividends exist.
    for t in unlinked_tax_entries:
        tx_date = _timestamp_date(t)
        currency = _require_currency(t)
        nbp_rate = get_rate(currency, tx_date)
        if _match_tax_by_timestamp(t, -t.sum, to_pln(-t.sum, nbp_rate), dividend_txns_by_symbol) is None:
            raise ValueError(
                f"{t.operation_type} {t.sum} {currency} for {t.symbol_id} on {tx_date.isoformat()} "
                f"(uuid={t.uuid}) matches no dividend of {t.symbol_id} booked within a minute of it, "
                f"so there is no dividend to deduct it from. {_UNLINKED_TAX_ROW_NEXT_STEP}"
            )

    save_cache_if_dirty()

    for div in dividend_events:
        if div.gross_amount > 0 and div.tax_withheld < 0:
            raise ValueError(
                f"Over-refund detected: refunds of the tax withheld on the {div.symbol} dividend of "
                f"{div.date.isoformat()} (account={div.account_id}) exceed it; it would become "
                f"{div.tax_withheld} {div.currency}. {_OVER_REFUND_NEXT_STEP}"
            )

    for event in tax_events:
        event.kind = _classify_event_kind(event, symbols, overrides)

    # A CFD paying a dividend, or a dividend on an unknown instrument or from
    # an unknown country, needs a manual decision; skipping it would file a wrong PIT.
    for div in dividend_events:
        if div.symbol == _US_TAX_RECALC:
            continue
        try:
            kind = classify_kind(div.symbol, symbols, overrides)
        except UnknownInstrumentError as e:
            raise ValueError(
                f"Unknown instrument {div.symbol} for dividend on "
                f"{div.date.isoformat()} (account={div.account_id}). "
                f"Add it to symbols.json or symbol_overrides.json "
                f"next to the transactions file before running the calculator. "
                f"({e})"
            ) from e
        if kind == InstrumentKind.DERIVATIVE:
            raise ValueError(
                f"CFD/derivative dividend not supported: {div.symbol} on {div.date.isoformat()}. "
                f"Whether it is a foreign dividend (section G) or derivatives income (section C) "
                f"needs a tax adviser; the calculator has a rule for neither, so add one to "
                f"calculator.py once decided."
            )
        require_known(
            div.country,
            f"{div.currency} dividend {div.symbol} on {div.date.isoformat()} (account={div.account_id})",
        )

    for event in tax_events:
        if event.kind == InstrumentKind.SECURITY and event.income_pln > 0:
            event.country = require_known(
                country_of(event.symbol, event.currency),
                f"security sale {event.symbol} on {event.date.isoformat()}",
            )

    # The broker's PIT-8C wiersz 3 (art. 30b ust. 2 pkt 3) reports derivatives net
    # because the client never acquires the underlying; gross overstates both sides.
    # Opening and closing legs are converted at different days' rates, so the P&L
    # in PLN and in the original currency can differ in sign.
    for event in tax_events:
        if event.kind == InstrumentKind.DERIVATIVE:
            event.income_pln, event.cost_pln = _net(event.income_pln, event.cost_pln)
            event.income_original, event.cost_original = _net(event.income_original, event.cost_original)

    reports = _aggregate_by_year(
        tax_events,
        dividend_events,
        {s.date.year for s in stock_short_sales} | {r.received.year for r in later_year_refunds},
    )
    _book_later_year_refunds(later_year_refunds, reports)
    final = fifo.snapshot()
    for report in reports:
        report.open_positions, report.open_short_positions = year_end.get(report.year, final)
        report.stock_short_sales = [s for s in stock_short_sales if s.date.year == report.year]

    return reports, fifo.get_positions()


def _net(income: Decimal, cost: Decimal) -> tuple[Decimal, Decimal]:
    pl = income - cost
    return (pl, Decimal("0")) if pl >= 0 else (Decimal("0"), -pl)


def _rollover_event(t: Transaction, category: TaxCategory) -> TaxEvent:
    tx_date = _effective_date(t)
    currency = _require_currency(t)
    nbp_rate = get_rate(currency, tx_date)
    amount = abs(t.sum)
    amount_pln = to_pln(amount, nbp_rate)
    is_cost = category == TaxCategory.ROLLOVER_COST
    return TaxEvent(
        date=tx_date,
        symbol=t.symbol_id or "ROLLOVER",
        account_id=t.account_id,
        event_type="rollover_cost" if is_cost else "rollover_income",
        income_original=Decimal("0") if is_cost else t.sum,
        cost_original=amount if is_cost else Decimal("0"),
        income_pln=Decimal("0") if is_cost else amount_pln,
        cost_pln=amount_pln if is_cost else Decimal("0"),
        currency=currency,
        nbp_rate=nbp_rate,
        details=f"Rollover {'cost' if is_cost else 'income'}: {t.sum} {currency} — {t.comment or ''}",
    )


def _aggregate_by_year(
    tax_events: list[TaxEvent],
    dividend_events: list[DividendEvent],
    extra_years: set[int],
) -> list[YearReport]:
    tax_by_year: dict[int, list[TaxEvent]] = defaultdict(list)
    div_by_year: dict[int, list[DividendEvent]] = defaultdict(list)
    for ev in tax_events:
        tax_by_year[ev.date.year].append(ev)
    for e in dividend_events:
        div_by_year[e.date.year].append(e)

    all_years = sorted(set(tax_by_year) | set(div_by_year) | extra_years)
    reports: list[YearReport] = []
    for year in all_years:
        report = YearReport(year=year)

        year_tax_events = sorted(tax_by_year.get(year, []), key=lambda e: e.date)

        report.papiery_wart_events = [e for e in year_tax_events if e.kind == InstrumentKind.SECURITY]
        report.pochodne_events = [e for e in year_tax_events if e.kind == InstrumentKind.DERIVATIVE]
        report.pit36_inne_zrodla_events = [
            e for e in year_tax_events if e.kind == InstrumentKind.OTHER_SOURCES
        ]
        report.pit36_inne_zrodla_income_pln = sum(
            (e.income_pln for e in report.pit36_inne_zrodla_events), Decimal("0")
        )
        report.pit38_events = report.papiery_wart_events + report.pochodne_events

        report.papiery_wart_income = sum((e.income_pln for e in report.papiery_wart_events), Decimal("0"))
        report.papiery_wart_cost = sum((e.cost_pln for e in report.papiery_wart_events), Decimal("0"))
        report.pochodne_income = sum((e.income_pln for e in report.pochodne_events), Decimal("0"))
        report.pochodne_cost = sum((e.cost_pln for e in report.pochodne_events), Decimal("0"))

        report.pit38_income = report.papiery_wart_income + report.pochodne_income
        report.pit38_cost = report.papiery_wart_cost + report.pochodne_cost
        report.pit38_profit_loss = report.pit38_income - report.pit38_cost
        report.pit38_tax = pit38_tax_due(report.pit38_profit_loss)

        year_div_events = div_by_year.get(year, [])
        report.dividend_events = year_div_events

        by_country: dict[str, list[DividendEvent]] = {}
        for e in year_div_events:
            by_country.setdefault(e.country or "??", []).append(e)

        per_country: dict[str, CountryDividend] = {}
        total_to_deduct = Decimal("0")
        total_due = Decimal("0")

        for country, events in by_country.items():
            country_upo = upo_rate(country)
            sorted_events = sorted(events, key=lambda x: x.date)

            c_income = Decimal("0")
            c_paid = Decimal("0")
            c_due = Decimal("0")
            c_cap = Decimal("0")
            cap_per_event: dict[DividendEvent, Decimal] = {}
            for e in sorted_events:
                c_income += e.gross_amount_pln
                c_paid += e.tax_withheld_pln
                c_due += (e.gross_amount_pln * TAX_RATE).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                cap_i = (e.gross_amount_pln * country_upo).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                cap_per_event[e] = cap_i
                c_cap += cap_i

            below_upo = is_below_upo_threshold(country, events)
            if below_upo:
                c_to_deduct = min(c_paid, c_due)
            else:
                c_to_deduct = min(c_paid, c_cap)

            # Spread the country's deduction over its dividends for the per-row table:
            # each row first gets min(WHT, its cap); if that falls short of
            # c_to_deduct (rows withheld at different rates), the rest goes, oldest
            # first, to rows whose WHT exceeds their cap. Σ deduct_pln == c_to_deduct.
            if below_upo:
                for e in sorted_events:
                    e.deduct_pln = e.tax_withheld_pln
            else:
                allocated = {e: min(e.tax_withheld_pln, cap_per_event[e]) for e in sorted_events}
                residual = c_to_deduct - sum(allocated.values(), Decimal("0"))
                for e in sorted_events:
                    if residual <= 0:
                        break
                    give = min(e.tax_withheld_pln - allocated[e], residual)
                    if give <= 0:
                        continue
                    allocated[e] += give
                    residual -= give
                for e in sorted_events:
                    e.deduct_pln = allocated[e]

            per_country[country] = CountryDividend(
                country=country,
                income_pln=c_income,
                tax_paid_pln=c_paid,
                tax_due_pln=c_due,
                tax_to_deduct_pln=c_to_deduct,
                events=events,
            )
            total_to_deduct += c_to_deduct
            total_due += c_due

        report.dividends_income_pln = sum((e.gross_amount_pln for e in year_div_events), Decimal("0"))
        report.dividends_tax_paid_pln = sum((e.tax_withheld_pln for e in year_div_events), Decimal("0"))
        report.dividends_tax_due_pln = max(Decimal("0"), total_due)
        report.dividends_tax_to_deduct_pln = total_to_deduct
        report.dividends_tax_to_pay_pln = max(Decimal("0"), report.dividends_tax_due_pln - total_to_deduct)
        report.dividends_by_country = per_country

        reports.append(report)

    return reports
