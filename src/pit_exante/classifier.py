from __future__ import annotations

from .models import CalculationStopped, TaxCategory, Transaction

# Cash movements with no tax consequence of their own: deposits, transfers
# between sub-accounts, the broker's currency bridging around a trade, and
# write-offs of rounding remainders.
NO_TAX_EFFECT = frozenset(
    {"AUTOCONVERSION", "BALANCE WRITE-OFF", "FUNDING/WITHDRAWAL", "SUBACCOUNT TRANSFER"}
)


class UnknownOperationTypeError(CalculationStopped):
    def __init__(self, t: Transaction):
        super().__init__(
            f"Unknown operationType {t.operation_type!r} (uuid={t.uuid}, {t.sum} {t.asset}). "
            f"Decide its tax treatment: map it in classifier.py, or add it to NO_TAX_EFFECT "
            f"if it moves cash without a tax consequence."
        )


_CATEGORY = {
    "COMMISSION": TaxCategory.COMMISSION,
    "DIVIDEND": TaxCategory.DIVIDEND,
    "TAX": TaxCategory.TAX_WITHHELD,
    "US TAX": TaxCategory.TAX_WITHHELD,
    "STOCK SPLIT": TaxCategory.SPLIT,
    "CORPORATE ACTION": TaxCategory.CORPORATE_ACTION,
    "SPECIAL FEE": TaxCategory.FEE,
    "EXCESS MARGIN FEE": TaxCategory.FEE,
    "REIMBURSEMENT": TaxCategory.REIMBURSEMENT,
}


def classify(t: Transaction) -> TaxCategory:
    match t.operation_type:
        case "TRADE":
            return TaxCategory.BUY if t.sum > 0 else TaxCategory.SELL
        case "ROLLOVER":
            return TaxCategory.ROLLOVER_COST if t.sum < 0 else TaxCategory.ROLLOVER_INCOME
        case op if op in _CATEGORY:
            return _CATEGORY[op]
        case op if op in NO_TAX_EFFECT:
            return TaxCategory.SKIP
        case _:
            raise UnknownOperationTypeError(t)
