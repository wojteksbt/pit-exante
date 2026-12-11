from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from pathlib import Path
from typing import Any

ZERO = Decimal("0")
TAX_RATE = Decimal("0.19")
BARE_CURRENCIES = frozenset({"USD", "EUR", "CAD", "SEK", "PLN"})

_Q0 = Decimal("1")
_Q2 = Decimal("0.01")


def read_json(path: str | Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise CalculationStopped(f"{path} is not valid JSON: {e}. Fix the file or create it again.") from e


def main_account(account_id: str) -> str:
    parts = account_id.rsplit(".", 1)
    if len(parts) == 2 and parts[1].isdigit():
        return parts[0]
    return account_id


def to_pln(amount: Decimal, rate: Decimal) -> Decimal:
    return (amount * rate).quantize(_Q2, rounding=ROUND_HALF_UP)


def full_zloty(amount: Decimal) -> Decimal:
    return amount.quantize(_Q0, rounding=ROUND_HALF_UP)


def pit38_base(income: Decimal) -> Decimal:
    return max(ZERO, income).quantize(_Q0, rounding=ROUND_HALF_UP)


def pit38_tax_due(income: Decimal) -> Decimal:
    return (pit38_base(income) * TAX_RATE).quantize(_Q0, rounding=ROUND_HALF_UP)


class TaxCategory(Enum):
    BUY = "buy"
    SELL = "sell"
    COMMISSION = "commission"
    DIVIDEND = "dividend"
    TAX_WITHHELD = "tax_withheld"
    SPLIT = "split"
    CORPORATE_ACTION = "corporate_action"
    ROLLOVER_COST = "rollover_cost"
    ROLLOVER_INCOME = "rollover_income"
    FEE = "fee"
    REIMBURSEMENT = "reimbursement"
    SKIP = "skip"


class InstrumentKind(Enum):
    SECURITY = "security"
    DERIVATIVE = "derivative"
    OTHER_SOURCES = "other_sources"


class CalculationStopped(Exception):
    """The data or the environment stops the calculation; the message says what to do next."""


class UnknownInstrumentError(CalculationStopped):
    """Raised when symbolId is not in metadata (data/symbols.json) nor overrides."""


class UnknownCurrencyError(CalculationStopped):
    def __init__(self, t: Transaction):
        super().__init__(
            f"Unknown settlement currency for {t.asset} ({t.operation_type}, uuid={t.uuid}): "
            f"the order has no cash leg and the exchange suffix is not in _EXCHANGE_CURRENCY "
            f"in parser.py. Add the exchange there if all its listings trade in one currency."
        )


class UnknownTypeError(CalculationStopped):
    def __init__(self, symbol_type: str, symbol_id: str):
        super().__init__(
            f"Unknown symbolType {symbol_type!r} for symbol {symbol_id!r}. Decide how the instrument "
            f"is taxed, then add its type to EXANTE_TYPE_TO_KIND in symbol_metadata.py."
        )
        self.symbol_type = symbol_type
        self.symbol_id = symbol_id


@dataclass
class Transaction:
    uuid: str
    timestamp: int  # ms since epoch
    value_date: date | None
    account_id: str
    symbol_id: str | None
    operation_type: str
    sum: Decimal  # quantity (TRADE) or amount
    transaction_price: Decimal | None
    asset: str  # instrument or currency
    currency: str | None  # settlement currency; None when the parser cannot derive it
    order_id: str | None
    parent_uuid: str | None
    comment: str | None
    id: int


@dataclass
class FifoLot:
    date: date
    quantity: Decimal
    price_per_unit: Decimal  # in original currency
    currency: str
    commission_per_unit: Decimal  # commission in currency
    nbp_rate: Decimal  # NBP rate from buy date

    @property
    def total_cost(self) -> Decimal:
        return self.quantity * (self.price_per_unit + self.commission_per_unit)


@dataclass
class TaxEvent:
    date: date
    symbol: str
    account_id: str
    event_type: str
    income_original: Decimal  # in original currency
    cost_original: Decimal
    income_pln: Decimal
    cost_pln: Decimal
    currency: str
    nbp_rate: Decimal
    details: str
    kind: InstrumentKind = InstrumentKind.SECURITY
    country: str = ""


@dataclass
class ShortSale:
    date: date
    symbol: str
    account_id: str
    quantity: Decimal
    price: Decimal
    currency: str


@dataclass
class UndeductedTaxRefund:
    date: date
    symbol: str
    account_id: str
    amount: Decimal
    currency: str
    dividend_year: int


@dataclass(eq=False)
class DividendEvent:
    date: date
    symbol: str
    account_id: str
    gross_amount: Decimal  # in original currency
    gross_amount_pln: Decimal
    tax_withheld: Decimal  # in original currency
    tax_withheld_pln: Decimal
    currency: str
    nbp_rate: Decimal
    comment: str
    country: str = ""
    deduct_pln: Decimal | None = None


@dataclass
class CountryDividend:
    country: str
    income_pln: Decimal = Decimal("0")
    tax_paid_pln: Decimal = Decimal("0")  # withheld abroad, before the treaty cap
    tax_due_pln: Decimal = Decimal("0")
    tax_to_deduct_pln: Decimal = Decimal("0")
    events: list[DividendEvent] = field(default_factory=list)


@dataclass
class YearReport:
    year: int
    # PIT-38 totals = papiery (securities) + pochodne (derivatives)
    pit38_income: Decimal = Decimal("0")
    pit38_cost: Decimal = Decimal("0")
    pit38_profit_loss: Decimal = Decimal("0")
    pit38_tax: Decimal = Decimal("0")
    pit38_events: list[TaxEvent] = field(default_factory=list)
    papiery_wart_income: Decimal = Decimal("0")
    papiery_wart_cost: Decimal = Decimal("0")
    papiery_wart_events: list[TaxEvent] = field(default_factory=list)
    pochodne_income: Decimal = Decimal("0")
    pochodne_cost: Decimal = Decimal("0")
    pochodne_events: list[TaxEvent] = field(default_factory=list)
    pit36_inne_zrodla_income_pln: Decimal = Decimal("0")
    pit36_inne_zrodla_events: list[TaxEvent] = field(default_factory=list)
    dividends_income_pln: Decimal = Decimal("0")
    dividends_tax_paid_pln: Decimal = Decimal("0")  # withholding paid abroad, for information
    dividends_tax_due_pln: Decimal = Decimal("0")
    dividends_tax_to_deduct_pln: Decimal = Decimal("0")  # after the treaty cap, per country
    dividends_tax_to_pay_pln: Decimal = Decimal("0")
    dividend_events: list[DividendEvent] = field(default_factory=list)
    dividends_by_country: dict[str, CountryDividend] = field(default_factory=dict)
    stock_short_sales: list[ShortSale] = field(default_factory=list)
    undeducted_tax_refunds: list[UndeductedTaxRefund] = field(default_factory=list)
    open_positions: dict[tuple[str, str], list[FifoLot]] = field(default_factory=dict)
    open_short_positions: dict[tuple[str, str], list[FifoLot]] = field(default_factory=dict)
