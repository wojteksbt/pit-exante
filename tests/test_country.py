"""Unit tests for dividend country derivation (pure logic)."""

from datetime import date
from decimal import Decimal

import pytest

from pit_exante.country import UnknownCountryError, derive_country, require_known
from pit_exante.models import DividendEvent


class TestDeriveCountryFromExchange:
    @pytest.mark.parametrize(
        ("symbol", "country"),
        [
            ("ACME.NYSE", "US"),
            ("GLOBEX.NASDAQ", "US"),
            ("INITECH.ARCA", "US"),
            ("HOOLI.BATS", "US"),
            ("MAPLE.TMX", "CA"),
            ("NORDIC.SOMX", "SE"),
        ],
    )
    def test_domestic_exchange_gives_the_country(self, symbol, country):
        assert derive_country(symbol) == country

    def test_exchange_wins_over_isin(self):
        # A Canadian issuer listed on NYSE stays US: only exchanges outside the map consult the ISIN.
        assert derive_country("MAPLE.NYSE", isin="CA0000000001") == "US"


class TestDeriveCountryFromIsin:
    def test_fund_exchange_takes_the_isin_country(self):
        # An Irish fund on XETRA is Irish, not German.
        assert derive_country("FUND.XETRA", currency="EUR", isin="IE0000000001") == "IE"

    def test_lowercase_isin_prefix(self):
        assert derive_country("FUND.LSE", isin="ie0000000001") == "IE"

    def test_no_isin_on_a_fund_exchange_is_unknown(self):
        assert derive_country("FUND.XETRA", currency="EUR") == "??"


class TestDeriveCountryCurrencyOverride:
    """CAD dividend on a US exchange → Canada."""

    def test_cad_on_nyse_is_canada(self):
        assert derive_country("MAPLE.NYSE", currency="CAD") == "CA"

    def test_usd_on_nyse_stays_us(self):
        assert derive_country("ACME.NYSE", currency="USD") == "US"

    def test_cad_on_tmx_stays_canada(self):
        assert derive_country("MAPLE.TMX", currency="CAD") == "CA"

    def test_no_currency_defaults_to_exchange(self):
        assert derive_country("MAPLE.NYSE") == "US"


class TestDeriveCountryUnknown:
    def test_unknown_exchange(self):
        assert derive_country("WEIRD.XYZZ") == "??"

    def test_no_dot_in_symbol(self):
        assert derive_country("US_TAX_RECALC") == "??"


class TestRequireKnown:
    def test_country_with_treaty_rate_and_name_passes(self):
        assert require_known("IE", "x") == "IE"

    def test_country_from_isin_without_treaty_rate_raises(self):
        with pytest.raises(UnknownCountryError, match="'LU'"):
            require_known("LU", "dividend FUND.XETRA")

    def test_unknown_marker_raises(self):
        with pytest.raises(UnknownCountryError):
            require_known("??", "x")


class TestDividendEventCountry:
    """DividendEvent model has country field."""

    def test_dividend_event_has_country(self):
        ev = DividendEvent(
            date=date(2024, 1, 1),
            symbol="GLOBEX.NASDAQ",
            account_id="TEST001",
            gross_amount=Decimal("10"),
            gross_amount_pln=Decimal("40"),
            tax_withheld=Decimal("1.5"),
            tax_withheld_pln=Decimal("6"),
            currency="USD",
            nbp_rate=Decimal("4.0"),
            comment="test",
            country="US",
        )
        assert ev.country == "US"


class TestUpoRate:
    """UPO (treaty) rates per country — limit z art. 30a ust. 9."""

    def test_us_is_15_percent(self):
        from pit_exante.country import upo_rate

        assert upo_rate("US") == Decimal("0.15")

    def test_ca_is_15_percent(self):
        from pit_exante.country import upo_rate

        assert upo_rate("CA") == Decimal("0.15")

    def test_se_is_15_percent(self):
        from pit_exante.country import upo_rate

        assert upo_rate("SE") == Decimal("0.15")

    def test_country_without_an_entry_has_no_rate(self):
        from pit_exante.country import upo_rate

        with pytest.raises(KeyError):
            upo_rate("XX")


class TestIsBelowUpoThreshold:
    """Country branch: WHT effective rate ≤ UPO + tolerance → no cap clamping."""

    def _ev(self, gross, paid, currency="USD"):
        return DividendEvent(
            date=date(2025, 1, 1),
            symbol="X",
            account_id="A",
            gross_amount=Decimal(gross),
            gross_amount_pln=Decimal(gross) * 4,
            tax_withheld=Decimal(paid),
            tax_withheld_pln=Decimal(paid) * 4,
            currency=currency,
            nbp_rate=Decimal("4"),
            comment="",
            country="US",
        )

    def test_usa_at_15_percent_is_below(self):
        # Effective WHT 15.00% = UPO → no cap branch
        from pit_exante.country import is_below_upo_threshold

        events = [self._ev("100.00", "15.00")]
        assert is_below_upo_threshold("US", events) is True

    def test_usa_at_14_70_percent_is_below(self):
        # Exante's per-share rounding leaves USA withholding slightly under 15%
        from pit_exante.country import is_below_upo_threshold

        events = [self._ev("80.00", "11.76")]
        assert is_below_upo_threshold("US", events) is True

    def test_usa_at_15_05_percent_within_tolerance(self):
        # Within 0.1pp tolerance → still no cap branch
        from pit_exante.country import is_below_upo_threshold

        events = [self._ev("100.00", "15.05")]
        assert is_below_upo_threshold("US", events) is True

    def test_usa_at_15_2_percent_exceeds_tolerance(self):
        # 15.2% > 15% + 0.1pp → cap clamping branch
        from pit_exante.country import is_below_upo_threshold

        events = [self._ev("100.00", "15.20")]
        assert is_below_upo_threshold("US", events) is False

    def test_canada_at_25_percent_is_above(self):
        # Canada withholds 25% without a reduced-rate form → above the 15% treaty rate
        from pit_exante.country import is_below_upo_threshold

        events = [self._ev("100.00", "25.00", currency="CAD")]
        assert is_below_upo_threshold("CA", events) is False

    def test_zero_gross_returns_false(self):
        # Edge case: no income → not "below threshold" (avoids div-by-zero)
        from pit_exante.country import is_below_upo_threshold

        events = [self._ev("0.00", "0.00")]
        assert is_below_upo_threshold("US", events) is False

    def test_a_dividend_above_the_treaty_rate_is_not_averaged_away(self):
        from pit_exante.country import is_below_upo_threshold

        events = [self._ev("100.00", "16.00"), self._ev("100.00", "13.00")]
        assert is_below_upo_threshold("US", events) is False

    def test_the_brokers_rounding_to_the_cent_stays_within_the_treaty_rate(self):
        from pit_exante.country import is_below_upo_threshold

        events = [self._ev("0.13", "0.02"), self._ev("100.00", "15.00")]
        assert is_below_upo_threshold("US", events) is True

    def test_several_currencies_within_the_treaty_rate(self):
        from pit_exante.country import is_below_upo_threshold

        events = [self._ev("540.00", "81.00", currency="CAD"), self._ev("220.00", "33.00", currency="USD")]
        assert is_below_upo_threshold("CA", events) is True

    def test_rate_is_checked_in_each_currency_separately(self):
        from pit_exante.country import is_below_upo_threshold

        events = [
            self._ev("540.00", "75.60", currency="CAD"),
            self._ev("220.00", "37.40", currency="USD"),
        ]
        assert is_below_upo_threshold("CA", events) is False
