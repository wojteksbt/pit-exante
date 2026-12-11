"""Tests for the report module; the scenario-level ones run on the synthetic export in examples/."""

from __future__ import annotations

import csv
import io
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

from pit_exante.models import YearReport
from pit_exante.report import _country_label, generate_csv, generate_year_report

ROOT = Path(__file__).parent.parent


# Polish locale helpers — mirror src/pit_exante/report.py::_fmt convention.
# _fmt produces "12 345,67" (NBSP thousand sep, comma decimal sep).
def _pl_fmt(value) -> str:
    s = f"{value:,.2f}"
    return s.replace(",", "\xa0").replace(".", ",")


def _pl_to_decimal(s: str) -> Decimal:
    return Decimal(s.replace("\xa0", "").replace(" ", "").replace(",", "."))


# Regex group capturing PL-formatted amount (digits + NBSP/space thousand sep + comma decimal).
_PL_AMOUNT_RE = r"[\d  ]+,\d{2}"


@pytest.fixture(scope="module")
def report_2025(example_run):
    """2025 has securities, a CFD, a fee, a reimbursement and dividends from two countries."""
    reports, _ = example_run
    r = next(r for r in reports if r.year == 2025)
    return generate_year_report(r, all_reports=reports), r


@pytest.fixture(scope="module")
def all_year_reports(example_run):
    reports, _ = example_run
    return [(r.year, generate_year_report(r, all_reports=reports), r) for r in reports]


class TestSectionHeaders:
    def test_papiery_section_header_present(self, report_2025):
        text, _ = report_2025
        assert "Papiery wartościowe" in text

    def test_pochodne_section_header_present(self, report_2025):
        text, _ = report_2025
        assert "Instrumenty pochodne" in text

    def test_dividends_section_header_present(self, report_2025):
        text, _ = report_2025
        assert "Dywidendy zagraniczne" in text


class TestPIT38Labels:
    """PIT-38 section C depends on the year:

    variant 17 (up to 2024): a foreign broker issues no PIT-8C → row 2 'Inne przychody' (poz. 22-23);
    variant 18 (from 2025): the broker (Exante, Cyprus) issues a PIT-8C → row 1 (poz. 20-21,
    prefilled by the tax office).
    """

    def test_papiery_header_year_aware_w18(self, report_2025):
        text, _ = report_2025
        idx = text.find("Papiery wartościowe")
        assert idx != -1
        section_header = text[idx : idx + 200]
        assert "wiersz 1" in section_header, (
            "Variant 18: securities → PIT-8C poz. 35/36 → PIT-38 row 1 (poz. 20-21)"
        )
        assert "poz. 20-21" in section_header

    def test_papiery_header_year_aware_w17(self, all_year_reports):
        for year, text, _r in all_year_reports:
            if year >= 2025:
                continue
            idx = text.find("Papiery wartościowe")
            assert idx != -1
            section_header = text[idx : idx + 200]
            assert "wiersz 2" in section_header, f"Year {year}: w17 → wiersz 2"
            assert "poz. 22-23" in section_header
            return
        pytest.skip("No w17 year")

    def test_pochodne_header_year_aware_w18(self, report_2025):
        text, _ = report_2025
        idx = text.find("Instrumenty pochodne")
        assert idx != -1
        section_header = text[idx : idx + 200]
        # Variant 18: the broker's PIT-8C puts CFDs in poz. 35/36 together with securities
        assert "PIT-8C poz. 35/36" in section_header
        assert "broker łączy CFD i akcje" in section_header

    def test_pochodne_header_year_aware_w17(self, all_year_reports):
        for year, text, _r in all_year_reports:
            if year >= 2025:
                continue
            idx = text.find("Instrumenty pochodne")
            assert idx != -1
            section_header = text[idx : idx + 200]
            assert "wiersz 2" in section_header, f"Year {year}: w17 → wiersz 2"
            assert "poz. 22-23" in section_header
            return
        pytest.skip("No w17 year")

    def test_no_legacy_pit8c_position_references_in_section_headers(self, report_2025):
        text, _ = report_2025
        for header in ("Papiery wartościowe", "Instrumenty pochodne"):
            idx = text.find(header)
            if idx == -1:
                continue
            chunk = text[idx : idx + 250]
            assert "PIT-8C poz. 23-24" not in chunk
            assert "PIT-8C poz. 27-28" not in chunk

    def test_dividends_maps_to_sekcja_g(self, report_2025):
        text, _ = report_2025
        assert "sekcja G" in text or "PIT/ZG" in text


class TestSectionSums:
    def test_papiery_income_in_text(self, report_2025):
        text, r = report_2025
        # papiery_wart_income should appear formatted with grosze (PL: NBSP + comma)
        formatted = _pl_fmt(r.papiery_wart_income)
        assert formatted in text, f"Expected papiery income {formatted} in report"

    def test_pochodne_income_in_text(self, report_2025):
        text, r = report_2025
        formatted = _pl_fmt(r.pochodne_income)
        assert formatted in text, f"Expected pochodne income {formatted} in report"

    def test_pit38_total_in_text(self, report_2025):
        text, r = report_2025
        formatted = _pl_fmt(r.pit38_income)
        # Total appears in summary section
        assert formatted in text


class TestCfdInPochodneSection:
    """A CFD's events belong to the pochodne block, not papiery."""

    def test_pochodne_section_contains_the_cfd(self, report_2025):
        text, _ = report_2025
        idx_pochodne = text.find("Instrumenty pochodne")
        idx_next = text.find("Dywidendy zagraniczne", idx_pochodne)
        assert idx_pochodne != -1
        assert idx_next != -1
        assert "ACME.US" in text[idx_pochodne:idx_next]
        assert "ACME.US" not in text[:idx_pochodne]


class TestPerRowDeductSumsToCountryAggregate:
    """The "Do odliczenia" column of each country sums to `cd.tax_to_deduct_pln`, the amount filed.

    Per-row display used to clamp every row to the cap while the country
    total skipped the cap when WHT ≤ UPO+0.1pp, so the column summed to a
    different number than the one filed.
    """

    def _parse_country_table_deducts(self, text: str, country_name: str) -> list[Decimal]:
        idx = text.find(f"Kraj: {country_name}")
        if idx == -1:
            return []
        end = text.find("Kraj:", idx + 1)
        if end == -1:
            end = len(text)
        section = text[idx:end]
        deducts: list[Decimal] = []
        for line in section.splitlines():
            line = line.strip()
            if len(line) >= 10 and line[:4].isdigit() and line[4] == "-":
                tokens = line.split()
                deducts.append(_pl_to_decimal(tokens[-1]))
        return deducts

    def test_usa_per_row_sum_equals_aggregate(self, report_2025):
        text, r = report_2025
        cd = r.dividends_by_country["US"]
        rows = self._parse_country_table_deducts(text, "STANY ZJEDNOCZONE AMERYKI (US)")
        assert len(rows) > 0, "Expected at least one USA dividend row"
        per_row_sum = sum(rows, Decimal("0"))
        assert per_row_sum == cd.tax_to_deduct_pln, (
            f"Per-row sum {per_row_sum} != country aggregate {cd.tax_to_deduct_pln}. "
            f"The per-row display (capped or not) must follow the calculator."
        )

    def test_canada_per_row_sum_equals_aggregate(self, report_2025):
        text, r = report_2025
        cd = r.dividends_by_country["CA"]
        rows = self._parse_country_table_deducts(text, "KANADA (CA)")
        assert len(rows) > 0, "Expected at least one Canada dividend row"
        per_row_sum = sum(rows, Decimal("0"))
        assert per_row_sum == cd.tax_to_deduct_pln, (
            f"Per-row sum {per_row_sum} != country aggregate {cd.tax_to_deduct_pln}"
        )

    def test_all_countries_per_row_sum_equals_aggregate(self, report_2025):
        text, r = report_2025
        for code, cd in r.dividends_by_country.items():
            rows = self._parse_country_table_deducts(text, _country_label(code))
            assert rows, f"{code}: no dividend rows under its heading"
            per_row_sum = sum(rows, Decimal("0"))
            assert per_row_sum == cd.tax_to_deduct_pln, (
                f"{code}: per-row {per_row_sum} != aggregate {cd.tax_to_deduct_pln}"
            )


class TestPerRowDeductSumsAllYears:
    """The same per-row invariant on every year of the scenario."""

    def _parse_country_table_deducts(self, text: str, country_name: str) -> list[Decimal]:
        idx = text.find(f"Kraj: {country_name}")
        if idx == -1:
            return []
        end = text.find("Kraj:", idx + 1)
        if end == -1:
            end = len(text)
        section = text[idx:end]
        deducts: list[Decimal] = []
        for line in section.splitlines():
            line = line.strip()
            if len(line) >= 10 and line[:4].isdigit() and line[4] == "-":
                tokens = line.split()
                deducts.append(_pl_to_decimal(tokens[-1]))
        return deducts

    def test_per_row_sum_equals_aggregate_for_every_year(self, all_year_reports):
        for year, text, r in all_year_reports:
            for code, cd in r.dividends_by_country.items():
                rows = self._parse_country_table_deducts(text, _country_label(code))
                assert rows, f"Year {year} country {code}: no dividend rows under its heading"
                per_row_sum = sum(rows, Decimal("0"))
                assert per_row_sum == cd.tax_to_deduct_pln, (
                    f"Year {year} country {code}: per-row {per_row_sum} != aggregate {cd.tax_to_deduct_pln}"
                )


class TestPit38DividendPositions:
    """PIT-38 section G field numbers, shifted by 2 from 2025."""

    def test_2020_uses_legacy_numbering(self):
        from pit_exante.report import _pit38_dividend_positions

        assert _pit38_dividend_positions(2020) == (45, 46, 47)

    def test_2024_uses_legacy_numbering(self):
        from pit_exante.report import _pit38_dividend_positions

        assert _pit38_dividend_positions(2024) == (45, 46, 47)

    def test_2025_uses_new_numbering(self):
        from pit_exante.report import _pit38_dividend_positions

        assert _pit38_dividend_positions(2025) == (47, 48, 49)

    def test_2026_uses_new_numbering(self):
        from pit_exante.report import _pit38_dividend_positions

        assert _pit38_dividend_positions(2026) == (47, 48, 49)


class TestPit38SectionCPositions:
    """Numeracja sekcji C wg wariantu formularza."""

    def test_w17_2024(self):
        from pit_exante.report import _pit38_section_c_positions

        positions = _pit38_section_c_positions(2024)
        assert positions == {
            "wiersz_2_inc": 22,
            "wiersz_2_cost": 23,
            "razem_inc": 24,
            "razem_cost": 25,
            "razem_dochod": 26,
            "razem_strata": 27,
        }

    def test_w17_2020(self):
        from pit_exante.report import _pit38_section_c_positions

        positions = _pit38_section_c_positions(2020)
        assert positions["wiersz_2_inc"] == 22
        assert positions["razem_inc"] == 24
        assert "wiersz_1_inc" not in positions
        assert "wiersz_3_inc" not in positions

    def test_w18_2025(self):
        from pit_exante.report import _pit38_section_c_positions

        positions = _pit38_section_c_positions(2025)
        assert positions == {
            "wiersz_1_inc": 20,
            "wiersz_1_cost": 21,
            "wiersz_2_inc": 22,
            "wiersz_2_cost": 23,
            "wiersz_3_inc": 24,
            "wiersz_3_cost": 25,
            "razem_inc": 26,
            "razem_cost": 27,
            "razem_dochod": 28,
            "razem_strata": 29,
        }

    def test_w18_2026(self):
        from pit_exante.report import _pit38_section_c_positions

        positions = _pit38_section_c_positions(2026)
        assert positions["wiersz_1_inc"] == 20
        assert positions["razem_strata"] == 29


class TestPit38SectionDPositions:
    """Numeracja sekcji D — w17 (28-33) vs w18 (30-35)."""

    def test_w17_2024(self):
        from pit_exante.report import _pit38_section_d_positions

        assert _pit38_section_d_positions(2024) == {
            "straty_lat": 28,
            "podstawa": 29,
            "stawka": 30,
            "podatek_dochodu": 31,
            "podatek_za_granica": 32,
            "podatek_nalezny": 33,
        }

    def test_w17_2020(self):
        from pit_exante.report import _pit38_section_d_positions

        positions = _pit38_section_d_positions(2020)
        assert positions["straty_lat"] == 28
        assert positions["podatek_nalezny"] == 33

    def test_w18_2025(self):
        from pit_exante.report import _pit38_section_d_positions

        assert _pit38_section_d_positions(2025) == {
            "straty_lat": 30,
            "podstawa": 31,
            "stawka": 32,
            "podatek_dochodu": 33,
            "podatek_za_granica": 34,
            "podatek_nalezny": 35,
        }

    def test_w18_2026(self):
        from pit_exante.report import _pit38_section_d_positions

        positions = _pit38_section_d_positions(2026)
        assert positions["straty_lat"] == 30
        assert positions["podatek_nalezny"] == 35


class TestPit38PitZGCountPosition:
    """Poz. PIT/ZG count w sekcji L — 69 (w17) vs 72 (w18)."""

    def test_w17_2020(self):
        from pit_exante.report import _pit38_pitzg_count_position

        assert _pit38_pitzg_count_position(2020) == 69

    def test_w17_2024(self):
        from pit_exante.report import _pit38_pitzg_count_position

        assert _pit38_pitzg_count_position(2024) == 69

    def test_w18_2025(self):
        from pit_exante.report import _pit38_pitzg_count_position

        assert _pit38_pitzg_count_position(2025) == 72

    def test_w18_2026(self):
        from pit_exante.report import _pit38_pitzg_count_position

        assert _pit38_pitzg_count_position(2026) == 72


class TestPit38FillingInstructions:
    def test_section_header_present(self, report_2025):
        text, _ = report_2025
        assert "INSTRUKCJA WYPEŁNIENIA PIT-38" in text

    def test_specifies_section_a(self, report_2025):
        text, _ = report_2025
        idx = text.find("INSTRUKCJA WYPEŁNIENIA PIT-38")
        instr = text[idx:]
        assert "SEKCJA A" in instr
        assert "poz. 6" in instr

    def test_specifies_papiery_positions_22_23(self, report_2025):
        # From 2025 row 2 (poz. 22-23) is named but left empty: the broker's PIT-8C covers CFDs in its row 3.
        text, r = report_2025
        if not r.papiery_wart_events:
            pytest.skip("No papiery wart events in 2025")
        idx = text.find("INSTRUKCJA WYPEŁNIENIA PIT-38")
        instr = text[idx:]
        assert "poz. 22-23" in instr
        assert "Zostaw puste" in instr

    def test_specifies_section_l_pitzg_count(self, report_2025):
        from pit_exante.report import _pit38_pitzg_count_position

        text, r = report_2025
        idx = text.find("INSTRUKCJA WYPEŁNIENIA PIT-38")
        instr = text[idx:]
        assert "SEKCJA L" in instr
        expected_pos = _pit38_pitzg_count_position(r.year)
        assert f"poz. {expected_pos}" in instr
        assert "PIT/ZG" in instr

    def test_specifies_pit38_total_to_pay_position(self, report_2025):
        """The PODATEK DO ZAPŁATY total: poz. 49 up to 2024, poz. 51 from 2025."""
        from pit_exante.report import _pit38_total_to_pay_position

        text, r = report_2025
        idx = text.find("INSTRUKCJA WYPEŁNIENIA PIT-38")
        instr = text[idx:]
        expected_pos = _pit38_total_to_pay_position(r.year)
        assert f"POZYCJA {expected_pos} — PODATEK DO ZAPŁATY" in instr

    def test_2024_uses_legacy_dividend_position_47(self, all_year_reports):
        for year, text, r in all_year_reports:
            if year != 2024 or r.dividends_income_pln <= 0:
                continue
            idx = text.find("INSTRUKCJA WYPEŁNIENIA PIT-38")
            instr = text[idx:]
            assert "poz. 47" in instr, "2024 should reference poz. 47 (dividends)"
            return
        pytest.skip("No 2024 report with dividends")


class TestPit38Wariant18CompareWithPrefill:
    """Variant 18 (from 2025): compare with the prefill.

    The tax office prefills poz. 20-21 from the broker's PIT-8C; the report prints its own
    securities figure for comparison and says to leave row 2 (poz. 22-23) empty. Section D
    is at poz. 31-35, section L at poz. 72.
    """

    def test_wiersz_1_compare_block_present(self, all_year_reports):
        for year, text, r in all_year_reports:
            if year < 2025 or not (r.papiery_wart_events or r.pochodne_events):
                continue
            idx = text.find("INSTRUKCJA WYPEŁNIENIA PIT-38")
            instr = text[idx:]
            assert "Wiersz 1 'Z PIT-8C cz. D' (poz. 20-21)" in instr
            assert "Wyliczenie kalkulatora (papiery wartościowe):" in instr
            assert "KAS wstępnie wypełnia" in instr
            return
        pytest.skip("No variant-18 year with section C")

    def test_wiersz_2_zostaw_puste(self, all_year_reports):
        for year, text, r in all_year_reports:
            if year < 2025 or not (r.papiery_wart_events or r.pochodne_events):
                continue
            idx = text.find("INSTRUKCJA WYPEŁNIENIA PIT-38")
            instr = text[idx:]
            assert "Wiersz 2 'Inne przychody' (poz. 22-23)" in instr
            assert "Zostaw puste" in instr
            return
        pytest.skip("No variant-18 year with section C")

    def test_wiersz_4_razem_pre_fill(self, all_year_reports):
        for year, text, r in all_year_reports:
            if year < 2025 or not (r.papiery_wart_events or r.pochodne_events):
                continue
            idx = text.find("INSTRUKCJA WYPEŁNIENIA PIT-38")
            instr = text[idx:]
            assert "Wiersz 4 'Razem' (poz. 26-29)" in instr
            assert "Pole wstępnie wypełnione = wiersz 1" in instr
            return
        pytest.skip("No variant-18 year with section C")

    def test_section_d_at_poz_31_35(self, all_year_reports):
        for year, text, r in all_year_reports:
            if year < 2025 or not (r.papiery_wart_events or r.pochodne_events):
                continue
            idx = text.find("INSTRUKCJA WYPEŁNIENIA PIT-38")
            instr = text[idx:]
            assert "poz. 31 (Podstawa" in instr
            assert "poz. 33 (Podatek 19%)" in instr or "poz. 32-35:" in instr
            assert "poz. 29 (Podstawa" not in instr
            assert "poz. 30-33:" not in instr
            return
        pytest.skip("No variant-18 year with section C")


class TestPitZgAttachments:
    def test_section_header_present(self, report_2025):
        text, _ = report_2025
        assert "ZAŁĄCZNIKI PIT/ZG" in text

    def test_country_with_papiery_marked_required(self, all_year_reports):
        for year, text, r in all_year_reports:
            us_sales = [e for e in r.papiery_wart_events if e.income_pln > 0 and e.country == "US"]
            if not us_sales:
                continue
            idx = text.find("ZAŁĄCZNIKI PIT/ZG")
            section = text[idx:]
            assert "STANY ZJEDNOCZONE AMERYKI" in section, f"Year {year}: no PIT/ZG for the USA"
            assert "WYMAGANY" in section, f"Year {year}: no WYMAGANY mark"
            return
        pytest.skip("No year with US papiery sales")

    def test_dividend_only_country_marked_not_required(self, all_year_reports):
        for year, text, r in all_year_reports:
            if "CA" not in r.dividends_by_country:
                continue
            has_ca_papiery = any(e.income_pln > 0 and e.country == "CA" for e in r.papiery_wart_events)
            if has_ca_papiery:
                continue
            idx = text.find("ZAŁĄCZNIKI PIT/ZG")
            section = text[idx:]
            ca_idx = section.find("KANADA")
            assert ca_idx != -1, f"Year {year}: KANADA missing from PIT/ZG section"
            window = section[ca_idx : ca_idx + 200]
            assert "NIE WYMAGANY" in window, f"Year {year}: Canada with dividends only should be NIE WYMAGANY"
            return
        pytest.skip("No year with Canada dividends but no Canada papiery")

    def test_dividend_heading_does_not_send_dividends_to_pit_zg(self, all_year_reports):
        """PIT/ZG covers income under art. 27, 30b, 30c and 30e, not dividends (art. 30a)."""
        for year, text, _ in all_year_reports:
            lines = text.splitlines()
            i = next(i for i, line in enumerate(lines) if line.startswith(" Dywidendy zagraniczne"))
            assert "PIT/ZG" not in lines[i + 1], f"Year {year}: {lines[i + 1]!r}"


class TestPapieryCountryBreakdown:
    def test_breakdown_excludes_fees(self, report_2025):
        from pit_exante.report import _papiery_country_breakdown

        _, r = report_2025
        breakdown = _papiery_country_breakdown(r)
        sale_income_total = sum(
            (e.income_pln for e in r.papiery_wart_events if e.income_pln > 0),
            Decimal("0"),
        )
        breakdown_income_total = sum(
            (income for income, _cost in breakdown.values()),
            Decimal("0"),
        )
        assert breakdown_income_total == sale_income_total, (
            "Income per country must sum to the income from sales (fees excluded)"
        )

    def test_us_present_when_us_exchanges_traded(self, report_2025):
        from pit_exante.report import _papiery_country_breakdown

        _, r = report_2025
        breakdown = _papiery_country_breakdown(r)
        us_exchanges = (".ARCA", ".NASDAQ", ".NYSE", ".BATS")
        if any(any(ex in e.symbol for ex in us_exchanges) for e in r.papiery_wart_events if e.income_pln > 0):
            assert "US" in breakdown

    @staticmethod
    def _event(symbol: str, event_type: str, income: str, cost: str, currency: str = "EUR"):
        from pit_exante.models import TaxEvent

        return TaxEvent(
            date=date(2024, 3, 1),
            symbol=symbol,
            account_id="TEST0001",
            event_type=event_type,
            income_original=Decimal(income),
            cost_original=Decimal(cost),
            income_pln=Decimal(income),
            cost_pln=Decimal(cost),
            currency=currency,
            nbp_rate=Decimal("1"),
            details="",
        )

    def test_fx_and_generic_fees_do_not_raise(self):
        from pit_exante.models import YearReport
        from pit_exante.report import _papiery_country_breakdown

        r = YearReport(
            year=2024,
            papiery_wart_events=[
                self._event("EUR/USD.E.FX", "fee", "0", "2", currency="USD"),
                self._event("FEE", "fee", "0", "3"),
            ],
        )
        assert _papiery_country_breakdown(r) == {}


class TestPit38InstructionsNumericalCorrectness:
    """The amounts in 'INSTRUKCJA WYPEŁNIENIA PIT-38' match the YearReport: this section tells the
    user what to type into each field, so a wrong amount here goes straight into the return.
    """

    @staticmethod
    def _instr_section(text: str) -> str:
        idx = text.find("INSTRUKCJA WYPEŁNIENIA PIT-38")
        assert idx != -1
        end = text.find("ZAŁĄCZNIKI PIT/ZG", idx)
        return text[idx:end] if end != -1 else text[idx:]

    @staticmethod
    def _extract_pln_after_position(section: str, position_num: int) -> Decimal | None:
        """The PLN amount on the first line 'poz. N (...): X PLN'.

        A field named twice, such as poz. 49 from 2025 (section G and 'POZYCJA 49 — PODATEK DO
        ZAPŁATY'), yields the dividend one: only its line has 'PLN' right after the amount.
        """
        import re

        pattern = rf"poz\.\s*{position_num}\b[^\n]*?({_PL_AMOUNT_RE})\s*PLN"
        match = re.search(pattern, section)
        if not match:
            return None
        return _pl_to_decimal(match.group(1))

    def test_poz_22_w17_matches_combined_inne_income(self, all_year_reports):
        # From 2025 (variant 18) poz. 22 stays empty.
        verified = 0
        for year, text, r in all_year_reports:
            if year >= 2025:
                continue
            if not (r.papiery_wart_events or r.pochodne_events):
                continue
            section = self._instr_section(text)
            value = self._extract_pln_after_position(section, 22)
            assert value is not None, f"Year {year}: poz. 22 not found in INSTRUKCJA"
            expected = (r.papiery_wart_income + r.pochodne_income).quantize(Decimal("0.01"))
            assert value == expected, f"Year {year}: poz. 22 shown {value} != combined {expected}"
            verified += 1
        if verified == 0:
            pytest.skip("No variant-17 year with section C")

    def test_poz_23_w17_matches_combined_inne_cost(self, all_year_reports):
        verified = 0
        for year, text, r in all_year_reports:
            if year >= 2025:
                continue
            if not (r.papiery_wart_events or r.pochodne_events):
                continue
            section = self._instr_section(text)
            value = self._extract_pln_after_position(section, 23)
            assert value is not None, f"Year {year}: poz. 23 not found in INSTRUKCJA"
            expected = (r.papiery_wart_cost + r.pochodne_cost).quantize(Decimal("0.01"))
            assert value == expected, f"Year {year}: poz. 23 shown {value} != combined {expected}"
            verified += 1
        if verified == 0:
            pytest.skip("No variant-17 year with section C")

    def test_strata_position_matches_abs_when_loss_w17(self, all_year_reports):
        """Up to 2024 a net loss is shown in poz. 27 as an absolute value; from 2025 the 'Razem'
        row is the prefill and shows no amount."""
        from pit_exante.report import _pit38_section_c_positions

        for year, text, r in all_year_reports:
            if year >= 2025:
                continue
            if not (r.papiery_wart_events or r.pochodne_events):
                continue
            inne_inc = r.papiery_wart_income + r.pochodne_income
            inne_cost = r.papiery_wart_cost + r.pochodne_cost
            net = inne_inc - inne_cost
            if net >= 0:
                continue
            section = self._instr_section(text)
            pos_c = _pit38_section_c_positions(year)
            value = self._extract_pln_after_position(section, pos_c["razem_strata"])
            assert value is not None, f"Year {year}: poz. {pos_c['razem_strata']} not found"
            assert value == (-net).quantize(Decimal("0.01")), (
                f"Year {year}: poz. {pos_c['razem_strata']} shown {value} != |strata| {-net}"
            )

    def test_dividend_to_pay_position_matches_report(self, all_year_reports):
        from pit_exante.report import _pit38_dividend_positions

        verified = 0
        for year, text, r in all_year_reports:
            if r.dividends_income_pln <= 0:
                continue
            _, _, pos_to_pay = _pit38_dividend_positions(year)
            section = self._instr_section(text)
            value = self._extract_pln_after_position(section, pos_to_pay)
            assert value is not None, f"Year {year}: poz. {pos_to_pay} not found"
            expected = r.dividends_tax_to_pay_pln.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            assert value == expected, (
                f"Year {year}: poz. {pos_to_pay} shown {value} != dividends_to_pay {expected}"
            )
            verified += 1
        if verified == 0:
            pytest.skip("No years with dividends")

    def test_podatek_do_zaplaty_total_sums_correctly(self, all_year_reports):
        """'POZYCJA N — PODATEK DO ZAPŁATY' is the tax on securities plus the dividend tax to pay."""
        import re

        from pit_exante.models import TAX_RATE
        from pit_exante.report import _pit38_total_to_pay_position

        verified = 0
        for year, text, r in all_year_reports:
            section = self._instr_section(text)
            pos_total = _pit38_total_to_pay_position(year)
            idx = section.find(f"POZYCJA {pos_total} — PODATEK DO ZAPŁATY")
            if idx == -1:
                continue
            chunk = section[idx : idx + 400]
            match = re.search(rf"=\s+({_PL_AMOUNT_RE})\s+PLN", chunk)
            assert match is not None, f"Year {year}: total '= X PLN' line missing"
            shown = _pl_to_decimal(match.group(1))
            net = (r.papiery_wart_income + r.pochodne_income) - (r.papiery_wart_cost + r.pochodne_cost)
            podstawa = max(Decimal("0"), net).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            podatek_pap = (podstawa * TAX_RATE).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            expected = podatek_pap + r.dividends_tax_to_pay_pln.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            assert shown == expected, f"Year {year}: PODATEK DO ZAPŁATY shown {shown} != computed {expected}"
            verified += 1
        assert verified > 0, "Expected at least one year with PODATEK DO ZAPŁATY summary"

    def test_tax_is_19_percent_of_the_rounded_base(self, all_year_reports):
        import re

        from pit_exante.report import _pit38_section_d_positions

        verified = 0
        for year, text, _r in all_year_reports:
            section = self._instr_section(text)
            pos_d = _pit38_section_d_positions(year)
            base = re.search(rf"poz\.\s*{pos_d['podstawa']} \(Podstawa[^\n]*?(\d+) PLN", section)
            if base is None:
                continue
            podstawa = Decimal(base.group(1))
            podatek = self._extract_pln_after_position(section, pos_d["podatek_dochodu"])
            assert podatek == podstawa * Decimal("0.19"), f"Year {year}: {podatek} != {podstawa} × 19%"
            verified += 1
        assert verified > 0, "Expected at least one year with a taxable base"

    def test_section_l_pitzg_count_matches_breakdown(self, all_year_reports):
        """SEKCJA L (Liczba załączników PIT/ZG) is the number of countries with sales of securities."""
        import re

        from pit_exante.report import _papiery_country_breakdown, _pit38_pitzg_count_position

        for year, text, r in all_year_reports:
            section = self._instr_section(text)
            pos_pitzg = _pit38_pitzg_count_position(year)
            match = re.search(rf"poz\.\s*{pos_pitzg}[^\n]*?(\d+)\s*$", section, re.MULTILINE)
            assert match is not None, f"Year {year}: poz. {pos_pitzg} line not found"
            shown_count = int(match.group(1))
            expected_count = len(_papiery_country_breakdown(r))
            assert shown_count == expected_count, (
                f"Year {year}: poz. {pos_pitzg} PIT/ZG count {shown_count} != breakdown {expected_count}"
            )


class TestPitZgNumericalCorrectness:
    @staticmethod
    def _pitzg_section(text: str) -> str:
        idx = text.find("ZAŁĄCZNIKI PIT/ZG")
        assert idx != -1
        return text[idx:]

    @staticmethod
    def _country_block(section: str, country_full_name: str) -> str | None:
        """One country's block, from its heading to the next ▌ or the end."""
        idx = section.find(country_full_name)
        if idx == -1:
            return None
        end = section.find("▌", idx + 1)
        return section[idx:end] if end != -1 else section[idx:]

    def test_pitzg_poz_29_matches_country_breakdown(self, all_year_reports):
        """Each WYMAGANY PIT/ZG: poz. 29 (Dochód) is max(0, the country's net)."""
        import re

        from pit_exante.report import _country_full_name, _papiery_country_breakdown

        verified = 0
        for year, text, r in all_year_reports:
            breakdown = _papiery_country_breakdown(r)
            if not breakdown:
                continue
            section = self._pitzg_section(text)
            for country, (income, cost) in breakdown.items():
                net = income - cost
                expected = max(net, Decimal("0")).quantize(Decimal("0.01"))
                full_name = _country_full_name(country)
                block = self._country_block(section, full_name)
                assert block is not None, f"Year {year}: block for {full_name} missing"
                match = re.search(rf"poz\.\s*29[^\n]*?({_PL_AMOUNT_RE})\s*PLN", block)
                assert match is not None, f"Year {year}/{country}: poz. 29 missing"
                shown = _pl_to_decimal(match.group(1))
                assert shown == expected, f"Year {year}/{country}: poz. 29 shown {shown}, expected {expected}"
                verified += 1
        assert verified > 0, "Expected at least one country with PIT/ZG breakdown"

    def test_per_country_breakdown_plus_fees_equals_papiery_section_c(self, all_year_reports):
        """The per-country nets minus fees equal the securities net of section C: the breakdown
        leaves out fee events, which the securities cost includes."""
        from pit_exante.report import _papiery_country_breakdown

        for year, _, r in all_year_reports:
            breakdown = _papiery_country_breakdown(r)
            if not breakdown:
                continue
            sum_per_country = sum(
                (income - cost for income, cost in breakdown.values()),
                Decimal("0"),
            )
            fee_costs = sum(
                (e.cost_pln for e in r.papiery_wart_events if e.event_type == "fee"),
                Decimal("0"),
            )
            actual = sum_per_country - fee_costs
            expected = r.papiery_wart_income - r.papiery_wart_cost
            assert actual == expected, (
                f"Year {year}: Σ per country {sum_per_country} - fees {fee_costs} = "
                f"{actual}, expected {expected}"
            )


class TestQuantizeUsesHalfUp:
    """Every quantize() in report.py rounds half up, as calculator.py does; Python's default,
    HALF_EVEN, rounds .005 differently, and the displayed amounts would drift from the totals.
    """

    def test_python_default_quantize_is_half_even(self):
        # Python's default rounding differs from HALF_UP on these values.
        # 2.845 HALF_EVEN → 2.84; HALF_UP → 2.85.
        assert Decimal("2.845").quantize(Decimal("0.01")) == Decimal("2.84")
        from decimal import ROUND_HALF_UP

        assert Decimal("2.845").quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == Decimal("2.85")

    def test_report_py_source_has_no_quantize_without_explicit_rounding(self):
        import ast

        report_path = ROOT / "src" / "pit_exante" / "report.py"
        tree = ast.parse(report_path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Attribute) and func.attr == "quantize"):
                continue
            has_round_half_up = any(
                kw.arg == "rounding" and isinstance(kw.value, ast.Name) and kw.value.id == "ROUND_HALF_UP"
                for kw in node.keywords
            )
            if not has_round_half_up and len(node.args) >= 2:
                arg = node.args[1]
                if isinstance(arg, ast.Name) and arg.id == "ROUND_HALF_UP":
                    has_round_half_up = True
            assert has_round_half_up, f"report.py:{node.lineno}: quantize() without rounding=ROUND_HALF_UP"


class TestCsvOutput:
    """CSV output schema, row counts, sum reconciliation."""

    @pytest.fixture
    def csv_text(self, tmp_path, example_run):
        reports, _ = example_run
        csv_path = tmp_path / "test.csv"
        generate_csv(reports, csv_path)
        return csv_path.read_text(encoding="utf-8"), reports

    def test_header_present_with_expected_columns(self, csv_text):
        text, _ = csv_text
        reader = csv.reader(io.StringIO(text))
        header = next(reader)
        expected = [
            "Rok",
            "Data",
            "Typ",
            "Instrument",
            "Konto",
            "Przychód oryg.",
            "Koszt oryg.",
            "Waluta",
            "Kurs NBP",
            "Przychód PLN",
            "Koszt PLN",
            "Zysk/Strata PLN",
        ]
        assert header == expected, f"CSV header mismatch: {header}"

    def test_row_count_equals_sum_of_pit38_and_dividend_and_pit36_events(self, csv_text):
        text, reports = csv_text
        reader = csv.reader(io.StringIO(text))
        next(reader)  # skip header
        rows = list(reader)
        expected_count = sum(
            len(r.pit38_events) + len(r.dividend_events) + len(r.pit36_inne_zrodla_events) for r in reports
        )
        assert len(rows) == expected_count, f"CSV row count {len(rows)} != events {expected_count}"

    def test_pit38_income_sum_per_year_matches_year_report(self, csv_text):
        # A reimbursement is PIT-36 income (ADR-0009), so it is left out with the dividends.
        text, reports = csv_text
        reader = csv.reader(io.StringIO(text))
        next(reader)
        sums: dict[int, Decimal] = {}
        for row in reader:
            year = int(row[0])
            typ = row[2]
            if typ in ("dividend", "reimbursement"):
                continue
            sums[year] = sums.get(year, Decimal("0")) + Decimal(row[9])
        for r in reports:
            expected = r.pit38_income
            actual = sums.get(r.year, Decimal("0"))
            assert actual == expected, (
                f"Year {r.year}: CSV pit38 income sum {actual} != r.pit38_income {expected}"
            )

    def test_pit36_income_sum_per_year_matches_year_report(self, csv_text):
        text, reports = csv_text
        reader = csv.reader(io.StringIO(text))
        next(reader)
        sums: dict[int, Decimal] = {}
        for row in reader:
            year = int(row[0])
            typ = row[2]
            if typ != "reimbursement":
                continue
            sums[year] = sums.get(year, Decimal("0")) + Decimal(row[9])
        for r in reports:
            expected = r.pit36_inne_zrodla_income_pln
            actual = sums.get(r.year, Decimal("0"))
            assert actual == expected, (
                f"Year {r.year}: CSV pit36 income sum {actual} != r.pit36_inne_zrodla_income_pln {expected}"
            )

    def test_dividend_typ_marker_present(self, csv_text):
        text, _ = csv_text
        reader = csv.reader(io.StringIO(text))
        next(reader)
        types = {row[2] for row in reader}
        assert "dividend" in types, "CSV must mark dividend rows with Typ='dividend' for filtering"


class TestLossCarryforwardNote:
    """The note on losses from earlier years (art. 9 ust. 3 / ust. 6) in section D: a loss year adds
    to the pool for later years, a profit year lists the proposed deductions (50% a year), and a
    break-even year prints nothing.
    """

    @staticmethod
    def _make_report(year: int, profit_loss: Decimal) -> YearReport:
        """The smallest YearReport that renders sections C and D: one event and the totals."""
        from datetime import date as _date

        from pit_exante.models import InstrumentKind, TaxEvent, YearReport

        income = Decimal("1000")
        cost = income - profit_loss
        ev = TaxEvent(
            date=_date(year, 6, 15),
            symbol="TEST.NYSE",
            account_id="A",
            event_type="sell",
            income_original=Decimal("1000"),
            cost_original=cost,
            income_pln=income,
            cost_pln=cost,
            currency="USD",
            nbp_rate=Decimal("4.0"),
            details="test",
            kind=InstrumentKind.SECURITY,
        )
        return YearReport(
            year=year,
            pit38_income=income,
            pit38_cost=cost,
            pit38_profit_loss=profit_loss,
            pit38_events=[ev],
            papiery_wart_income=income,
            papiery_wart_cost=cost,
            papiery_wart_events=[ev],
        )

    def test_year_break_even_no_note(self):
        from pit_exante.report import _render_loss_carryforward_note

        r = self._make_report(2021, Decimal("0"))
        lines = _render_loss_carryforward_note(r, [r], Decimal("0"))
        assert lines == []

    def test_year_with_loss_renders_pool_for_future(self):
        from pit_exante.report import _render_loss_carryforward_note

        r = self._make_report(2024, Decimal("-4966.99"))
        lines = _render_loss_carryforward_note(r, [r], Decimal("-4966.99"))
        text = "\n".join(lines)
        assert "STRATY Z LAT UBIEGŁYCH" in text
        assert "stratą 4 966,99 PLN" in text
        assert "lat 2025–2029" in text
        assert "2 483,50 PLN/rok" in text
        # next year is 2025 (w18) — straty_lat poz. = 30
        assert "poz. 30 PIT-38 (2025)" in text

    def test_year_with_profit_no_prior_losses_renders_note_without_proposals(self):
        from pit_exante.report import _render_loss_carryforward_note

        r = self._make_report(2022, Decimal("5310.71"))
        lines = _render_loss_carryforward_note(r, [r], Decimal("5310.71"))
        text = "\n".join(lines)
        assert "STRATY Z LAT UBIEGŁYCH" in text
        assert "poz. 28" in text  # w17
        # 2022 → window 2017-2021 — no data
        assert "brak danych w kalkulatorze" in text
        assert "Brak strat w widzianym oknie" in text
        assert "Suma propozycji" not in text

    def test_year_with_profit_and_prior_losses_lists_proposals(self):
        from pit_exante.report import _render_loss_carryforward_note

        r2020 = self._make_report(2020, Decimal("-2334.22"))
        r2022 = self._make_report(2022, Decimal("6640.26"))
        lines = _render_loss_carryforward_note(r2022, [r2020, r2022], Decimal("6640.26"))
        text = "\n".join(lines)
        assert "2020: strata 2 334,22 PLN" in text
        assert "max 50% = 1 167,11 PLN" in text
        assert "Suma propozycji (50%/rok klasycznie): 1 167,11 PLN" in text
        assert "dochód za ten rok (6 640,26 PLN)" in text

    def test_proposals_capped_by_current_year_income_message(self):
        """When half the earlier loss exceeds this year's income, the note cites the cap:
        a loss of 1000 proposes 500, shown with "≤ dochód za ten rok (50,00 PLN)"."""
        from pit_exante.report import _render_loss_carryforward_note

        r_loss = self._make_report(2023, Decimal("-1000.00"))
        r_curr = self._make_report(2024, Decimal("50.00"))
        lines = _render_loss_carryforward_note(r_curr, [r_loss, r_curr], Decimal("50.00"))
        text = "\n".join(lines)
        assert "max 50% = 500,00 PLN" in text
        assert "Suma propozycji (50%/rok klasycznie): 500,00 PLN" in text
        # Cap message references the smaller current-year income
        assert "≤ dochód za ten rok (50,00 PLN)" in text
        assert "odliczenie nie może wytworzyć nowej straty" in text

    def test_section_d_prints_straty_lat_position_when_profit_w17(self):
        from pit_exante.report import _render_pit38_filling_instructions

        r = self._make_report(2024, Decimal("500"))
        lines = _render_pit38_filling_instructions(r, [r])
        text = "\n".join(lines)
        # w17 (2024) → straty_lat poz. = 28
        assert "poz. 28 (Straty z lat ubiegłych): puste — patrz uwaga ↓" in text

    def test_section_d_prints_straty_lat_position_when_profit_w18(self):
        from pit_exante.report import _render_pit38_filling_instructions

        r = self._make_report(2025, Decimal("500"))
        lines = _render_pit38_filling_instructions(r, [r])
        text = "\n".join(lines)
        # w18 (2025) → straty_lat poz. = 30
        assert "poz. 30 (Straty z lat ubiegłych): puste — patrz uwaga ↓" in text

    def test_section_d_no_straty_lat_row_when_loss(self):
        """Loss branch keeps current 'Podstawa 0 / pozostałe puste' — no
        separate straty_lat row (nothing to deduct from). Note still rendered."""
        from pit_exante.report import _render_pit38_filling_instructions

        r = self._make_report(2024, Decimal("-4966.99"))
        lines = _render_pit38_filling_instructions(r, [r])
        text = "\n".join(lines)
        assert "poz. 28 (Straty z lat ubiegłych)" not in text
        assert "STRATY Z LAT UBIEGŁYCH (art. 9 ust. 3 ustawy o PIT)" in text

    def test_w17_vs_w18_loss_branch_points_to_correct_next_year_pos(self):
        """Loss in 2024 (w17) → mentions 2025 next year, pointing to poz. 30 (w18).
        Loss in 2023 (w17) → next year 2024 (w17), poz. 28.
        """
        from pit_exante.report import _render_loss_carryforward_note

        r24 = self._make_report(2024, Decimal("-100"))
        lines24 = _render_loss_carryforward_note(r24, [r24], Decimal("-100"))
        assert "poz. 30 PIT-38 (2025)" in "\n".join(lines24)

        r23 = self._make_report(2023, Decimal("-100"))
        lines23 = _render_loss_carryforward_note(r23, [r23], Decimal("-100"))
        assert "poz. 28 PIT-38 (2024)" in "\n".join(lines23)


# ──────────────────────────────────────────────────────────────────────
# Broker fees vs the pre-filled PIT-38 poz. 21 (wariant 18)
# ──────────────────────────────────────────────────────────────────────


def _fee_note_block(text: str) -> str:
    """The 'ℹ Opłaty brokera' note: its first line plus the indented continuation."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("ℹ Opłaty brokera"))
    block = [lines[start]]
    for line in lines[start + 1 :]:
        if not line.startswith("  "):
            break
        block.append(line)
    return "\n".join(block)


def _fee_note_amount(text: str) -> Decimal:
    """The amount printed in the 'ℹ Opłaty brokera (X PLN)' header line."""
    import re

    header = _fee_note_block(text).splitlines()[0]
    match = re.search(rf"\(({_PL_AMOUNT_RE}) PLN\)", header)
    assert match, header
    return _pl_to_decimal(match.group(1))


def _drift_breakdown_block(text: str) -> str:
    """The 'Z czego składa się rozjazd' bullet list from the wariant-18 compare section."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if "Z czego składa się rozjazd" in line), None)
    assert start is not None, "drift breakdown missing from the wariant-18 compare section"
    block = []
    for line in lines[start:]:
        if not line.strip():
            break
        block.append(line)
    return "\n".join(block)


class TestBrokerFeesAreNotInThePrefill:
    """Broker does not treat custody fees as a cost, so they are absent from its
    PIT-8C and therefore from the KAS-prefilled poz. 21: the row-1 cost drift
    is the fees. The report once claimed they were included.
    """

    FEE = Decimal("12.34")

    def _report(self, year: int) -> object:
        from pit_exante.models import TaxEvent, YearReport

        sell = TaxEvent(
            date=date(year, 6, 1),
            symbol="GLOBEX.NASDAQ",
            account_id="ACC001",
            event_type="sell",
            income_original=Decimal("250"),
            cost_original=Decimal("120"),
            income_pln=Decimal("1000.00"),
            cost_pln=Decimal("487.66"),
            currency="USD",
            nbp_rate=Decimal("4.0"),
            details="sell",
            country="US",
        )
        fee = TaxEvent(
            date=date(year, 6, 12),
            symbol="FEE",
            account_id="ACC001",
            event_type="fee",
            income_original=Decimal("0"),
            cost_original=Decimal("3.085"),
            income_pln=Decimal("0"),
            cost_pln=self.FEE,
            currency="USD",
            nbp_rate=Decimal("4.0"),
            details="custody fee",
        )
        return YearReport(
            year=year,
            papiery_wart_income=Decimal("1000.00"),
            papiery_wart_cost=Decimal("487.66") + self.FEE,
            papiery_wart_events=[sell, fee],
        )

    def test_w17_note_says_the_fees_are_included(self):
        """The w17 note does say the fees are included; without that, the w18
        check below would also pass on a report that never mentions them."""
        note = _fee_note_block(generate_year_report(self._report(2024)))
        assert "wliczone w łączną poz. 23 PIT-38" in note
        assert "NIE są wliczone" not in note

    def test_w18_note_denies_inclusion_in_the_prefilled_position(self):
        note = _fee_note_block(generate_year_report(self._report(2025)))
        assert "NIE są wliczone we wstępnie" in note
        assert "poz. 21 PIT-38" in note
        # The false claim, in the exact shape it had before the fix.
        assert "wliczone we wstępnie wypełnioną poz. 21 PIT-38 (PIT-8C brokera, poz. 36)" not in note

    def test_w18_note_gives_the_reason_and_names_the_broker_form(self):
        note = _fee_note_block(generate_year_report(self._report(2025)))
        assert "broker nie uznaje opłat depozytowych" in note
        assert "PIT-8C (poz. 36) ich nie zawiera" in note

    def test_w18_note_keeps_the_country_attribution_sentence(self):
        note = _fee_note_block(generate_year_report(self._report(2025)))
        assert "atrybuowane do kraju w kalkulatorze (broker = Cypr formalnie)" in note

    def test_w18_compare_section_attributes_the_drift_to_the_fees(self):
        block = _drift_breakdown_block(generate_year_report(self._report(2025)))
        assert "opłaty depozytowe brokera" in block
        assert _pl_fmt(self.FEE) in block
        assert "OCZEKIWANY" in block

    def test_w18_compare_section_is_silent_without_fees(self):
        """No fees → no drift breakdown; the block is fee-driven, not boilerplate."""
        report = self._report(2025)
        report.papiery_wart_events = [e for e in report.papiery_wart_events if e.event_type != "fee"]
        report.papiery_wart_cost = Decimal("487.66")
        assert "Z czego składa się rozjazd" not in generate_year_report(report)

    def test_drift_amount_tracks_the_fee_events_not_a_literal(self):
        """Same code path, a different fee amount — the printed number follows."""
        report = self._report(2025)
        other = Decimal("99.99")
        for e in report.papiery_wart_events:
            if e.event_type == "fee":
                e.cost_pln = other
        report.papiery_wart_cost = Decimal("487.66") + other
        text = generate_year_report(report)
        assert _pl_fmt(other) in _drift_breakdown_block(text)
        assert _pl_fmt(self.FEE) not in _drift_breakdown_block(text)
        # Read the header amount rather than searching the whole note: the closing
        # reconciliation lines print unrelated sums that can contain "12,34" as a
        # substring of e.g. "512,34".
        assert _fee_note_amount(text) == other


class TestPitZgVsPit38Reconciliation:
    """Σ poz. 29 PIT/ZG vs PIT-38 may be stated as "exactly the fees" only where it holds:

    · in a profit year Σ PIT/ZG is LARGER than PIT-38 by the fees, because
      fees shrink PIT-38 and belong to no country;
    · a country that closed the year at a loss enters PIT/ZG as 0,00, and
      that zeroing can dwarf the fees.
    """

    FEE = Decimal("12.34")

    def _report(self, year: int, rows: list[tuple[str, str, str, str]]):
        """rows: (symbol, country, income_pln, cost_pln) — one sell each, plus one fee."""
        from pit_exante.models import TaxEvent, YearReport

        events = [
            TaxEvent(
                date=date(year, 6, 1),
                symbol=symbol,
                account_id="ACC001",
                event_type="sell",
                income_original=Decimal("1"),
                cost_original=Decimal("1"),
                income_pln=Decimal(income),
                cost_pln=Decimal(cost),
                currency="USD",
                nbp_rate=Decimal("4.0"),
                details="sell",
                country=country,
            )
            for symbol, country, income, cost in rows
        ]
        events.append(
            TaxEvent(
                date=date(year, 6, 12),
                symbol="FEE",
                account_id="ACC001",
                event_type="fee",
                income_original=Decimal("0"),
                cost_original=Decimal("3.085"),
                income_pln=Decimal("0"),
                cost_pln=self.FEE,
                currency="USD",
                nbp_rate=Decimal("4.0"),
                details="custody fee",
            )
        )
        return YearReport(
            year=year,
            papiery_wart_income=sum((e.income_pln for e in events), Decimal("0")),
            papiery_wart_cost=sum((e.cost_pln for e in events), Decimal("0")),
            papiery_wart_events=events,
        )

    # Every country profitable, year profitable → the exact relation holds.
    PROFIT_NO_ZEROING = [
        ("GLOBEX.NASDAQ", "US", "1000.00", "400.00"),
        ("MAPLE.TMX", "CA", "500.00", "200.00"),
    ]
    # US closed at a loss → enters PIT/ZG as 0,00; year overall a loss.
    LOSS_WITH_ZEROED_COUNTRY = [
        ("GLOBEX.NASDAQ", "US", "100.00", "900.00"),
        ("MAPLE.TMX", "CA", "500.00", "200.00"),
    ]
    # Year profitable but US still zeroed — isolates the zeroing from the year's sign.
    PROFIT_WITH_ZEROED_COUNTRY = [
        ("GLOBEX.NASDAQ", "US", "100.00", "200.00"),
        ("MAPLE.TMX", "CA", "900.00", "300.00"),
    ]

    _EXACT = "przewyższa dochód"

    def test_profit_without_zeroing_states_the_exact_relation(self):
        note = _fee_note_block(generate_year_report(self._report(2023, self.PROFIT_NO_ZEROING)))
        assert self._EXACT in note
        assert "nie uzgadnia się" not in note

    def test_the_stated_exact_relation_is_arithmetically_true(self):
        """Not just present — the two amounts it prints must differ by the fees."""
        import re

        note = _fee_note_block(generate_year_report(self._report(2023, self.PROFIT_NO_ZEROING)))
        tail = note[note.index(self._EXACT) - 60 :]
        amounts = [_pl_to_decimal(a) for a in re.findall(_PL_AMOUNT_RE, tail)]
        assert len(amounts) == 2, amounts
        sum_pitzg, dochod = amounts
        assert sum_pitzg - dochod == self.FEE

    def test_loss_with_zeroed_country_does_not_state_the_exact_relation(self):
        note = _fee_note_block(generate_year_report(self._report(2024, self.LOSS_WITH_ZEROED_COUNTRY)))
        assert self._EXACT not in note
        assert "nie uzgadnia się" in note

    def test_loss_with_zeroed_country_names_the_zeroing_as_the_bigger_cause(self):
        note = _fee_note_block(generate_year_report(self._report(2025, self.LOSS_WITH_ZEROED_COUNTRY)))
        assert "wykazane wyżej jako 0,00" in note
        assert "STANY ZJEDNOCZONE AMERYKI (US)" in note
        assert "KANADA" not in note

    def test_profit_with_zeroed_country_does_not_state_the_exact_relation(self):
        """Profitable year is not sufficient — one zeroed country already breaks it."""
        note = _fee_note_block(generate_year_report(self._report(2023, self.PROFIT_WITH_ZEROED_COUNTRY)))
        assert self._EXACT not in note
        assert "wykazane wyżej jako 0,00" in note

    def test_no_year_claims_pitzg_is_smaller_by_the_fees(self):
        """The claim before the fix, in the exact shape it had, across all four shapes."""
        for year, rows in (
            (2023, self.PROFIT_NO_ZEROING),
            (2024, self.LOSS_WITH_ZEROED_COUNTRY),
            (2025, self.LOSS_WITH_ZEROED_COUNTRY),
            (2025, self.PROFIT_WITH_ZEROED_COUNTRY),
        ):
            note = _fee_note_block(generate_year_report(self._report(year, rows)))
            assert "PIT/ZG < |poz." not in note, (year, note)


class TestPit38TaxDue:
    """Art. 63 § 1 Ordynacji: the base is rounded to whole złoty (50 gr and more up), 19% applies to that base."""

    @pytest.mark.parametrize(
        ("income", "base", "tax"),
        [
            (Decimal("1007.60"), Decimal("1008"), Decimal("192")),
            (Decimal("1007.49"), Decimal("1007"), Decimal("191")),
            (Decimal("100.50"), Decimal("101"), Decimal("19")),
            (Decimal("0"), Decimal("0"), Decimal("0")),
            (Decimal("-250.00"), Decimal("0"), Decimal("0")),
        ],
    )
    def test_base_then_tax(self, income, base, tax):
        from pit_exante.models import pit38_base, pit38_tax_due

        assert pit38_base(income) == base
        assert pit38_tax_due(income) == tax


@pytest.mark.parametrize(("year", "position"), [(2024, 47), (2025, 49)])
def test_dividend_difference_and_total_to_pay_are_printed_in_full_zloty(year, position):
    report = YearReport(
        year=year,
        dividends_income_pln=Decimal("405.20"),
        dividends_tax_paid_pln=Decimal("40.00"),
        dividends_tax_due_pln=Decimal("76.99"),
        dividends_tax_to_deduct_pln=Decimal("40.00"),
        dividends_tax_to_pay_pln=Decimal("36.99"),
    )
    text = generate_year_report(report)
    assert re.search(rf"poz\. {position} \(Różnica do zapłaty\):\s+37,00 PLN", text)
    assert re.search(r"PODATEK DO ZAPŁATY\n.*\n\s+=\s+37,00 PLN", text)
    assert "PEŁNYCH GROSZY" not in text


def test_a_dividend_only_country_cites_the_dividend_point_of_art_30a():
    from pit_exante.models import CountryDividend

    report = YearReport(
        year=2024,
        dividends_income_pln=Decimal("400.00"),
        dividends_by_country={"US": CountryDividend(country="US", income_pln=Decimal("400.00"))},
    )
    text = generate_year_report(report)
    assert "Powód: z tego kraju tylko dywidendy (art. 30a ust. 1 pkt 4)" in text


class TestSummaryLines:
    @pytest.mark.parametrize(("year", "row"), [(2023, "wiersz 2"), (2024, "wiersz 2"), (2025, "wiersz 1")])
    def test_income_total_names_the_row_of_its_year(self, all_year_reports, year, row):
        text = next(t for y, t, _ in all_year_reports if y == year)
        assert f"PRZYCHÓD ŁĄCZNIE ({row}):" in text
        assert "wiersz 1 + 3" not in text

    @pytest.mark.parametrize(
        "labels",
        [
            ("PRZYCHÓD ŁĄCZNIE", "KOSZTY ŁĄCZNIE", "DOCHÓD / STRATA", "PODATEK (19% od dochodu)"),
            (
                "DYWIDENDY BRUTTO",
                "PODATEK POBRANY U ŹRÓDŁA",
                "PODATEK POLSKI 19%",
                "PODATEK DO ODLICZENIA",
                "DO ZAPŁATY W POLSCE",
            ),
            ("     poz. 29 (Dochód art. 30b", "     poz. 30 (Podatek za granicą)"),
        ],
    )
    def test_amounts_of_a_block_end_in_one_column(self, all_year_reports, labels):
        for year, text, _ in all_year_reports:
            ends = {line.index(" PLN") for line in text.splitlines() if line.startswith(labels)}
            assert len(ends) <= 1, f"{year}: {labels[0]}… amounts end in columns {sorted(ends)}"


class TestDividendCountryNames:
    def test_every_treaty_country_has_a_name(self):
        from pit_exante.country import _COUNTRY_UPO_RATE, COUNTRY_FULL_NAME

        assert set(_COUNTRY_UPO_RATE) <= set(COUNTRY_FULL_NAME)

    @staticmethod
    def _irish_dividend_report() -> YearReport:
        from pit_exante.models import CountryDividend

        return YearReport(
            year=2024,
            dividends_income_pln=Decimal("400.00"),
            dividends_by_country={"IE": CountryDividend(country="IE", income_pln=Decimal("400.00"))},
        )

    def test_dividend_country_is_named(self):
        assert "Kraj: IRLANDIA (IE)\n" in generate_year_report(self._irish_dividend_report())

    def test_a_country_without_a_name_shows_its_code(self, monkeypatch):
        from pit_exante import country

        monkeypatch.delitem(country.COUNTRY_FULL_NAME, "IE")
        assert "Kraj: IE\n" in generate_year_report(self._irish_dividend_report())


class TestSourceHygiene:
    def test_source_spells_invisible_characters_as_escapes(self):
        for path in sorted((ROOT / "src" / "pit_exante").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            assert not [c for c in "\u00a0\u202f\u2009\u200b" if c in text], path.name

    def test_source_has_no_assert_statements(self):
        import ast

        for path in sorted((ROOT / "src" / "pit_exante").glob("*.py")):
            asserts = [n.lineno for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, ast.Assert)]
            assert not asserts, f"{path.name}:{asserts}: python -O drops assert; raise instead"

    def test_stops_are_raised_as_calculation_stopped(self):
        import ast
        import builtins

        generic = {
            name
            for name, value in vars(builtins).items()
            if isinstance(value, type)
            and issubclass(value, Exception)
            and not issubclass(value, (AssertionError, OSError))
        }

        def raised(node):
            target = node.func if isinstance(node, ast.Call) else node
            return getattr(target, "id", None) or getattr(target, "attr", None)

        for path in sorted((ROOT / "src" / "pit_exante").glob("*.py")):
            found = [
                n.lineno
                for n in ast.walk(ast.parse(path.read_text()))
                if (isinstance(n, ast.Raise) and n.exc is not None and raised(n.exc) in generic)
                or (
                    isinstance(n, ast.Return) and isinstance(n.value, ast.Call) and raised(n.value) in generic
                )
            ]
            assert not found, f"{path.name}:{found}: raise CalculationStopped for a stop"

    def test_every_exception_class_in_src_is_a_calculation_stopped(self):
        import importlib
        import inspect

        from pit_exante.models import CalculationStopped

        for path in sorted((ROOT / "src" / "pit_exante").glob("*.py")):
            module = importlib.import_module(f"pit_exante.{path.stem}")
            for name, cls in inspect.getmembers(module, inspect.isclass):
                if cls.__module__ == module.__name__ and issubclass(cls, BaseException):
                    assert issubclass(cls, CalculationStopped), f"{path.name}: {name}"
