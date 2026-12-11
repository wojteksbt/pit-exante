from __future__ import annotations

from decimal import ROUND_UP, Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import DividendEvent

# Exchanges whose listings are domestic issuers. A fund exchange such as XETRA
# or LSE lists Irish and Luxembourg funds next to German or British shares, so
# papers from exchanges outside this map take their country from the ISIN.
_EXCHANGE_COUNTRY: dict[str, str] = {
    "NYSE": "US",
    "NASDAQ": "US",
    "ARCA": "US",
    "BATS": "US",
    "AMEX": "US",
    "US": "US",
    "TMX": "CA",
    "SOMX": "SE",
}

# Treaty (UPO) withholding rate on portfolio dividends, and the country name PIT/ZG expects.
_COUNTRY_UPO_RATE: dict[str, Decimal] = {
    "US": Decimal("0.15"),  # UPO PL-USA art. 11 (Dz.U. 1976 nr 31 poz. 178)
    "CA": Decimal("0.15"),  # UPO PL-Kanada art. 10 (Dz.U. 2013 poz. 1371)
    "SE": Decimal("0.15"),  # UPO PL-Szwecja art. 10
    "IE": Decimal("0.15"),  # UPO PL-Irlandia art. 10
    "DE": Decimal("0.15"),  # UPO PL-Niemcy art. 10
}

COUNTRY_FULL_NAME: dict[str, str] = {
    "US": "STANY ZJEDNOCZONE AMERYKI",
    "CA": "KANADA",
    "SE": "SZWECJA",
    "IE": "IRLANDIA",
    "DE": "NIEMCY",
}

UPO_RATE_TOLERANCE: Decimal = Decimal("0.001")


class UnknownCountryError(ValueError):
    def __init__(self, what: str):
        super().__init__(
            f"Unknown country for {what}. Either the exchange is not in _EXCHANGE_COUNTRY "
            f"(country.py) and the instrument metadata has no ISIN, or the country has no entry "
            f"in _COUNTRY_UPO_RATE and COUNTRY_FULL_NAME. Map the exchange only if every paper "
            f"listed there is a domestic issuer; add the country's treaty dividend rate and its "
            f"PIT/ZG name."
        )


def derive_country(
    symbol: str,
    currency: str | None = None,
    isin: str | None = None,
) -> str:
    """ISO country of the paper's issuer, or '??' when neither the exchange nor the ISIN tells."""
    exchange = symbol.rsplit(".", 1)[-1] if "." in symbol else ""
    country = _EXCHANGE_COUNTRY.get(exchange)
    if country is None:
        return isin[:2].upper() if isin else "??"

    if country == "US" and currency == "CAD":
        return "CA"
    return country


def require_known(country: str, what: str) -> str:
    if country not in _COUNTRY_UPO_RATE or country not in COUNTRY_FULL_NAME:
        raise UnknownCountryError(f"{what} (country {country!r})")
    return country


def upo_rate(country: str) -> Decimal:
    return _COUNTRY_UPO_RATE[country]


def is_below_upo_threshold(country: str, events: list[DividendEvent]) -> bool:
    """Whether the country's whole withheld tax is deductible without the treaty cap in PLN (ADR-0015).

    Every dividend must be withheld at most at the treaty rate plus UPO_RATE_TOLERANCE, or less than
    a cent above it (the broker rounds small dividends up to the cent), and so must each currency's
    total, which also takes in tax corrections booked without a dividend.
    """
    rate = upo_rate(country)
    limit = rate + UPO_RATE_TOLERANCE
    gross: dict[str, Decimal] = {}
    paid: dict[str, Decimal] = {}
    for e in events:
        gross[e.currency] = gross.get(e.currency, Decimal("0")) + e.gross_amount
        paid[e.currency] = paid.get(e.currency, Decimal("0")) + e.tax_withheld
        if e.gross_amount > 0 and e.tax_withheld > max(
            e.gross_amount * limit, (e.gross_amount * rate).quantize(Decimal("0.01"), rounding=ROUND_UP)
        ):
            return False
    return bool(gross) and all(g > 0 and paid[c] / g <= limit for c, g in gross.items())
