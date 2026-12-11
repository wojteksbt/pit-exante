"""A broker REIMBURSEMENT is "other sources" income on PIT-36 (art. 20), never PIT-38, whatever the amount (ADR-0009)."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from pit_exante import calculator
from pit_exante.calculator import calculate
from pit_exante.models import InstrumentKind
from pit_exante.report import generate_csv, generate_year_report

TS_2025_04_08 = 1744113600000  # 2025-04-08 12:00 UTC
TS_2026_03_24 = 1774353600000  # 2026-03-24 12:00 UTC


@pytest.fixture
def stable_nbp_rate(monkeypatch):
    """Deterministic NBP for tests: 4.0 PLN/USD."""

    def fake_get_rate(currency, transaction_date):
        return Decimal("1") if currency == "PLN" else Decimal("4.0")

    monkeypatch.setattr(calculator, "get_rate", fake_get_rate)


def _txn(**overrides):
    base = {
        "uuid": "test-uuid",
        "id": 1,
        "timestamp": TS_2026_03_24,
        "valueDate": "2026-03-24",
        "accountId": "TEST1234.001",
        "symbolId": None,
        "operationType": "REIMBURSEMENT",
        "sum": "25.00",
        "transactionPrice": None,
        "asset": "USD",
        "orderId": None,
        "parentUuid": None,
        "comment": None,
    }
    base.update(overrides)
    return base


def _write_run(tmp_path: Path, transactions: list[dict]) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = data_dir / "transactions.json"
    path.write_text(json.dumps(transactions))
    return path


class TestReimbursementClassification:
    def test_reimbursement_routes_to_other_sources(self, tmp_path, stable_nbp_rate):
        txn_path = _write_run(tmp_path, [_txn()])
        reports, _ = calculate(txn_path)

        assert len(reports) == 1
        report = reports[0]
        assert report.year == 2026

        assert len(report.pit36_inne_zrodla_events) == 1
        assert report.pit36_inne_zrodla_events[0].kind == InstrumentKind.OTHER_SOURCES
        assert report.pit36_inne_zrodla_events[0].event_type == "reimbursement"
        assert report.pit36_inne_zrodla_income_pln == Decimal("100.00")

        assert report.papiery_wart_events == []
        assert report.pochodne_events == []
        assert report.pit38_events == []
        assert report.pit38_income == Decimal("0")
        assert report.pit38_cost == Decimal("0")
        assert report.pit38_tax == Decimal("0")

    def test_reimbursement_amount_pln_uses_nbp_d_minus_1(self, tmp_path, monkeypatch):
        """The rate is looked up for the day the money arrived (valueDate); get_rate steps back to D-1."""
        captured_dates = []

        def capturing_rate(currency, transaction_date):
            captured_dates.append((currency, transaction_date))
            return Decimal("4.0")

        monkeypatch.setattr(calculator, "get_rate", capturing_rate)

        txn_path = _write_run(tmp_path, [_txn()])
        calculate(txn_path)

        assert ("USD", __import__("datetime").date(2026, 3, 24)) in captured_dates

    def test_reimbursement_unsupported_currency_fails_fast(self, tmp_path, stable_nbp_rate, monkeypatch):
        """A cash row always has a currency from BARE_CURRENCIES, so only a parser regression could
        deliver GBP; the patch simulates one to check the calculator's own guard."""
        from pit_exante import parser

        monkeypatch.setattr(parser, "_derive_currency", lambda *a, **kw: "GBP")
        txn_path = _write_run(tmp_path, [_txn(uuid="bad-cur")])
        with pytest.raises(ValueError, match="REIMBURSEMENT in unsupported currency"):
            calculate(txn_path)

    def test_reimbursement_negative_sum_handled_as_absolute(self, tmp_path, stable_nbp_rate):
        txn_path = _write_run(tmp_path, [_txn(sum="-25.00", uuid="neg-reimb")])
        reports, _ = calculate(txn_path)
        # Booked as income of its absolute value: the calculator does not reinterpret
        # the sign, and reversing a refund needs a manual decision.
        assert len(reports) == 1
        assert reports[0].pit36_inne_zrodla_income_pln == Decimal("100.00")


class TestCrossYearReimbursement:
    def test_cross_year_reimbursement_independent_of_2025_pit38(self, tmp_path, stable_nbp_rate):
        # A REIMBURSEMENT in 2026 without the trades behind it: the short-sale cycle
        # is not what this test checks.
        txns = [
            _txn(
                uuid="reimb-2026",
                id=100,
                timestamp=TS_2026_03_24,
                valueDate="2026-03-24",
                operationType="REIMBURSEMENT",
                sum="25.00",
                asset="USD",
            )
        ]
        txn_path = _write_run(tmp_path, txns)
        reports, _ = calculate(txn_path)

        years = {r.year: r for r in reports}
        assert 2026 in years
        assert years[2026].pit36_inne_zrodla_income_pln == Decimal("100.00")
        assert years[2026].papiery_wart_income == Decimal("0")
        assert years[2026].pochodne_income == Decimal("0")


class TestReimbursementReporting:
    def test_pit36_inne_zrodla_section_renders(self, tmp_path, stable_nbp_rate):
        txn_path = _write_run(tmp_path, [_txn()])
        reports, _ = calculate(txn_path)
        text = generate_year_report(reports[0], all_reports=reports)

        assert "Inne źródła (art. 20 ust. 1)" in text
        assert "PIT-36 sekcja D" in text
        assert "100,00" in text
        assert "kwota wolna" in text.lower()
        assert "podatek od innych źródeł = 0 PLN" in text
        assert "docs/adr/0009" in text

    @pytest.mark.parametrize(
        ("when", "day", "amount"),
        [(1_609_502_400_000, "2021-01-01", "100.0"), (1_705_320_000_000, "2024-01-15", "10000.0")],
        ids=["2021", "above-30000"],
    )
    def test_pit36_note_promises_no_tax_only_when_the_allowance_covers_it(
        self, tmp_path, stable_nbp_rate, when, day, amount
    ):
        txn_path = _write_run(tmp_path, [_txn(timestamp=when, valueDate=day, sum=amount)])
        reports, _ = calculate(txn_path)
        text = generate_year_report(reports[0], all_reports=reports)
        assert "= 0 PLN (pełne pokrycie kwotą wolną)" not in text

    def test_pit36_csv_contains_reimbursement_row(self, tmp_path, stable_nbp_rate):
        txn_path = _write_run(tmp_path, [_txn()])
        reports, _ = calculate(txn_path)
        csv_path = tmp_path / "out.csv"
        generate_csv(reports, csv_path)
        content = csv_path.read_text()
        assert "reimbursement" in content
        assert "100.00" in content

    def test_pit38_section_does_not_contain_reimbursement(self, tmp_path, stable_nbp_rate):
        txn_path = _write_run(tmp_path, [_txn()])
        reports, _ = calculate(txn_path)
        text = generate_year_report(reports[0], all_reports=reports)
        pit38_block = text.split("SUMA PIT-38")[0]
        assert "reimbursement" not in pit38_block.lower()
