from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import replace
from datetime import date
from decimal import Decimal

from .models import CalculationStopped, FifoLot, TaxEvent, to_pln


class FifoEngine:
    """FIFO lot queues per (account, symbol), long and short.

    A sale with no long lots opens a short queue; the next buy closes it and
    produces the tax event, so a short's income lands in the year it is bought back.
    """

    def __init__(self) -> None:
        self._queues: dict[tuple[str, str], deque[FifoLot]] = defaultdict(deque)
        self._short_queues: dict[tuple[str, str], deque[FifoLot]] = defaultdict(deque)

    def _key(self, account_id: str, symbol: str) -> tuple[str, str]:
        return (account_id, symbol)

    def has_long_position(self, account_id: str, symbol: str) -> bool:
        key = self._key(account_id, symbol)
        return bool(self._queues.get(key))

    def has_short_position(self, account_id: str, symbol: str) -> bool:
        key = self._key(account_id, symbol)
        return bool(self._short_queues.get(key))

    def buy(
        self,
        account_id: str,
        symbol: str,
        buy_date: date,
        quantity: Decimal,
        price_per_unit: Decimal,
        currency: str,
        commission: Decimal,
        nbp_rate: Decimal,
    ) -> None:
        commission_per_unit = commission / quantity if quantity else Decimal("0")
        lot = FifoLot(
            date=buy_date,
            quantity=quantity,
            price_per_unit=price_per_unit,
            currency=currency,
            commission_per_unit=commission_per_unit,
            nbp_rate=nbp_rate,
        )
        self._queues[self._key(account_id, symbol)].append(lot)

    def sell(
        self,
        account_id: str,
        symbol: str,
        sell_date: date,
        quantity: Decimal,
        sell_price: Decimal,
        currency: str,
        sell_commission: Decimal,
        nbp_rate_sell: Decimal,
    ) -> TaxEvent:
        key = self._key(account_id, symbol)
        queue = self._queues[key]

        remaining = abs(quantity)
        cost_pln = Decimal("0")
        cost_original = Decimal("0")
        consumed_lots: list[str] = []

        while remaining > 0 and queue:
            lot = queue[0]
            qty_used = min(lot.quantity, remaining)
            cost_pln += to_pln(qty_used * lot.price_per_unit, lot.nbp_rate) + to_pln(
                qty_used * lot.commission_per_unit, lot.nbp_rate
            )
            cost_original += qty_used * (lot.price_per_unit + lot.commission_per_unit)
            consumed_lots.append(f"{lot.date}:{qty_used}@{lot.price_per_unit}")
            if lot.quantity <= remaining:
                remaining -= lot.quantity
                queue.popleft()
            else:
                lot.quantity -= remaining
                remaining = Decimal("0")

        if remaining > 0:
            raise CalculationStopped(
                f"FIFO underflow: trying to sell {abs(quantity)} of {symbol} "
                f"on {account_id} but only had {abs(quantity) - remaining} in queue. If the transactions "
                f"file lacks a purchase or split before this sale, check that EXANTE_SUBACCOUNTS names every "
                f"subaccount and download the history again (pit-exante-download); if one order closed the "
                f"position and opened a short, _handle_trade in calculator.py needs a rule for it."
            )

        sell_qty = abs(quantity)
        income_original = sell_qty * sell_price
        income_pln = to_pln(income_original, nbp_rate_sell)

        cost_pln += to_pln(abs(sell_commission), nbp_rate_sell)
        cost_original += abs(sell_commission)

        return TaxEvent(
            date=sell_date,
            symbol=symbol,
            account_id=account_id,
            event_type="sell",
            income_original=income_original,
            cost_original=cost_original,
            income_pln=income_pln,
            cost_pln=cost_pln,
            currency=currency,
            nbp_rate=nbp_rate_sell,
            details=f"SELL {sell_qty} {symbol} @ {sell_price} {currency}, FIFO lots: {'; '.join(consumed_lots)}",
        )

    def sell_short(
        self,
        account_id: str,
        symbol: str,
        sell_date: date,
        quantity: Decimal,
        sell_price: Decimal,
        currency: str,
        commission: Decimal,
        nbp_rate: Decimal,
    ) -> None:
        commission_per_unit = commission / quantity if quantity else Decimal("0")
        lot = FifoLot(
            date=sell_date,
            quantity=quantity,
            price_per_unit=sell_price,
            currency=currency,
            commission_per_unit=commission_per_unit,
            nbp_rate=nbp_rate,
        )
        self._short_queues[self._key(account_id, symbol)].append(lot)

    def buy_to_close(
        self,
        account_id: str,
        symbol: str,
        buy_date: date,
        quantity: Decimal,
        buy_price: Decimal,
        currency: str,
        commission: Decimal,
        nbp_rate_buy: Decimal,
    ) -> TaxEvent:
        key = self._key(account_id, symbol)
        queue = self._short_queues[key]

        remaining = abs(quantity)
        income_pln = Decimal("0")
        income_original = Decimal("0")
        cost_pln = Decimal("0")
        cost_original = Decimal("0")
        consumed_lots: list[str] = []

        while remaining > 0 and queue:
            lot = queue[0]
            qty_used = min(lot.quantity, remaining)
            income_pln += to_pln(qty_used * lot.price_per_unit, lot.nbp_rate)
            income_original += qty_used * lot.price_per_unit
            cost_pln += to_pln(qty_used * lot.commission_per_unit, lot.nbp_rate)
            cost_original += qty_used * lot.commission_per_unit
            consumed_lots.append(f"{lot.date}:{qty_used}@{lot.price_per_unit}")
            if lot.quantity <= remaining:
                remaining -= lot.quantity
                queue.popleft()
            else:
                lot.quantity -= remaining
                remaining = Decimal("0")

        if remaining > 0:
            raise CalculationStopped(
                f"Short FIFO underflow: trying to close {abs(quantity)} of {symbol} "
                f"on {account_id} but only had {abs(quantity) - remaining} short. If the transactions "
                f"file lacks a short sale before this buy, check that EXANTE_SUBACCOUNTS names every "
                f"subaccount and download the history again (pit-exante-download); if one order closed the "
                f"short and opened a long position, _handle_trade in calculator.py needs a rule for it."
            )

        buy_qty = abs(quantity)
        cost_original += buy_qty * buy_price + abs(commission)
        cost_pln += to_pln(buy_qty * buy_price, nbp_rate_buy) + to_pln(abs(commission), nbp_rate_buy)

        return TaxEvent(
            date=buy_date,
            symbol=symbol,
            account_id=account_id,
            event_type="sell",
            income_original=income_original,
            cost_original=cost_original,
            income_pln=income_pln,
            cost_pln=cost_pln,
            currency=currency,
            nbp_rate=nbp_rate_buy,
            details=(
                f"Close short {buy_qty} {symbol} @ {buy_price} {currency}, short lots: {'; '.join(consumed_lots)}"
            ),
        )

    def apply_split(
        self,
        account_id: str,
        symbol: str,
        new_for_old: int,
        old_shares: int,
    ) -> None:
        key = self._key(account_id, symbol)
        queue = self._queues[key]

        ratio = Decimal(str(new_for_old)) / Decimal(str(old_shares))
        for lot in queue:
            lot.quantity *= ratio
            lot.price_per_unit /= ratio
            lot.commission_per_unit /= ratio

    def apply_reverse_split(
        self,
        account_id: str,
        symbol: str,
        reverse_date: date,
        old_quantity: Decimal,
        new_quantity: Decimal,
        fractional_cash: Decimal | None,
        currency: str,
        nbp_rate: Decimal,
    ) -> list[TaxEvent]:
        key = self._key(account_id, symbol)
        queue = self._queues[key]

        held = sum((lot.quantity for lot in queue), Decimal("0"))
        if held != old_quantity:
            raise CalculationStopped(
                f"Reverse split of {symbol} on {reverse_date.isoformat()} ({account_id}) removes {old_quantity} "
                f"shares, but {held} are on record, so the cost of the new shares is unknown. Check {symbol} "
                f"in the broker's statement for a trade or corporate action the transactions file lacks."
            )

        total_cost_pln = Decimal("0")
        total_cost_original = Decimal("0")
        old_lots: list[FifoLot] = []

        consumed = Decimal("0")
        while consumed < old_quantity and queue:
            lot = queue.popleft()
            old_lots.append(lot)
            total_cost_pln += to_pln(lot.quantity * lot.price_per_unit, lot.nbp_rate) + to_pln(
                lot.quantity * lot.commission_per_unit, lot.nbp_rate
            )
            total_cost_original += lot.quantity * (lot.price_per_unit + lot.commission_per_unit)
            consumed += lot.quantity

        events: list[TaxEvent] = []

        effective_rate = total_cost_pln / total_cost_original if total_cost_original else nbp_rate

        # All cost stays with the new whole shares and the fractional cash has cost 0, as the
        # PitFx statement books it (ADR-0005); the total across years is the same, only the timing differs.
        new_lot = FifoLot(
            date=old_lots[0].date if old_lots else reverse_date,
            quantity=new_quantity,
            price_per_unit=total_cost_original / new_quantity,
            currency=currency,
            commission_per_unit=Decimal("0"),
            nbp_rate=effective_rate,
        )
        queue.append(new_lot)

        if fractional_cash and fractional_cash > 0:
            fractional_income_pln = to_pln(fractional_cash, nbp_rate)

            events.append(
                TaxEvent(
                    date=reverse_date,
                    symbol=symbol,
                    account_id=account_id,
                    event_type="fractional_cash",
                    income_original=fractional_cash,
                    cost_original=Decimal("0"),
                    income_pln=fractional_income_pln,
                    cost_pln=Decimal("0"),
                    currency=currency,
                    nbp_rate=nbp_rate,
                    details=f"Reverse split {symbol} fractional share payment: {fractional_cash} {currency}",
                )
            )

        return events

    def get_positions(self) -> dict[tuple[str, str], list[FifoLot]]:
        return {k: list(v) for k, v in self._queues.items() if v}

    def snapshot(self) -> tuple[dict[tuple[str, str], list[FifoLot]], dict[tuple[str, str], list[FifoLot]]]:
        """Copies of the open long and short lots; later sales and splits mutate the live lots."""
        longs = {k: [replace(lot) for lot in v] for k, v in self._queues.items() if v}
        shorts = {k: [replace(lot) for lot in v] for k, v in self._short_queues.items() if v}
        return longs, shorts

    @staticmethod
    def parse_split_ratio(comment: str) -> tuple[int, int]:
        """Parse split ratio from comment like 'Stock split 2 for 1' or 'Stock Split 1 for 3'.

        Returns (new, old) — e.g., (2, 1) for 2-for-1 split.
        """
        m = re.search(r"(\d+)\s+for\s+(\d+)", comment, re.IGNORECASE)
        if not m:
            raise CalculationStopped(
                f"Cannot parse split ratio from: {comment}. Add its wording to "
                f"FifoEngine.parse_split_ratio in fifo.py."
            )
        return int(m.group(1)), int(m.group(2))
