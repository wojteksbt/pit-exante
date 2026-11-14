from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from .models import TAX_RATE

if TYPE_CHECKING:
    from .models import DividendEvent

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

_SYMBOL_COUNTRY: dict[str, str] = {
    "SIRIUS.LSE": "IE",
    "ANTARES.XETRA": "IE",
    "VEGA.XETRA": "IE",
    "SCHEAT.XETRA": "DE",
}


class UnknownCountryError(ValueError):
    def __init__(self, what: str):
        super().__init__(
            f"Unknown country for {what}. "
            f"Add the paper to _SYMBOL_COUNTRY in country.py under its issuer's country "
            f"(a fund's exchange misleads: iShares Plc on XETRA is IE), "
            f"the country's UPO rate to _COUNTRY_UPO_RATE "
            f"and its PIT/ZG name to _COUNTRY_FULL_NAME in report.py."
        )


# Stawki UPO (umów o unikaniu podwójnego opodatkowania) dla dywidend portfelowych.
_COUNTRY_UPO_RATE: dict[str, Decimal] = {
    "US": Decimal("0.15"),  # UPO PL-USA art. 11 (Dz.U. 1976 nr 31 poz. 178)
    "CA": Decimal("0.15"),  # UPO PL-Kanada art. 10 (Dz.U. 2013 poz. 1371)
    "SE": Decimal("0.15"),  # UPO PL-Szwecja art. 10
    "IE": Decimal("0.15"),  # UPO PL-Irlandia art. 10
    "DE": Decimal("0.15"),  # UPO PL-Niemcy art. 10
}

# Tolerancja na zaokrąglenia kursów — gdy efektywna stawka WHT w walucie
# oryginalnej jest ≤ stawce UPO + tej tolerancji, traktujemy to jako "WHT
# pobrany na poziomie UPO" (np. USA 15% = UPO 15%) i nie cap-ujemy w PLN.
# Cap w PLN dawałby sztuczne straty groszowe wynikające wyłącznie z konwersji
# walutowych (różne kursy NBP dla różnych dywidend w roku).
UPO_RATE_TOLERANCE: Decimal = Decimal("0.001")


def derive_country(
    symbol: str,
    currency: str | None = None,
    overrides: dict[str, str] | None = None,
) -> str:
    if overrides and symbol in overrides:
        return overrides[symbol]
    if symbol in _SYMBOL_COUNTRY:
        return _SYMBOL_COUNTRY[symbol]

    exchange = symbol.rsplit(".", 1)[-1] if "." in symbol else ""
    country = _EXCHANGE_COUNTRY.get(exchange, "??")

    if country == "US" and currency == "CAD":
        country = "CA"

    return country


def upo_rate(country: str) -> Decimal:
    """Default = 19% PL (TAX_RATE) gdy brak UPO — zgodnie z art. 30a ust. 9
    cap nie może przekroczyć krajowych 19% i tyle.
    """
    return _COUNTRY_UPO_RATE.get(country, TAX_RATE)


def is_below_upo_threshold(country: str, events: list[DividendEvent]) -> bool:
    gross_orig = sum((e.gross_amount for e in events), Decimal("0"))
    paid_orig = sum((e.tax_withheld for e in events), Decimal("0"))
    if gross_orig <= 0:
        return False
    effective_rate = paid_orig / gross_orig
    return effective_rate <= upo_rate(country) + UPO_RATE_TOLERANCE
