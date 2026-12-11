"""The guards of ADR-0010: rows the calculator cannot book with certainty stop it."""

import json
from datetime import UTC, date
from decimal import Decimal

import pytest

from exports import StubRates, exante_row, write_export
from pit_exante import calculator
from pit_exante.models import CalculationStopped, UnknownCurrencyError
from pit_exante.report import generate_year_report

TS_2024_01_15 = 1705320000000  # 2024-01-15 12:00 UTC
TS_2025_02_03 = 1738580400000  # 2025-02-03 11:00 UTC


class TestOverRefund:
    def test_refund_of_a_later_year_above_its_dividends_tax_raises(self, tmp_path, stable_nbp_rate):
        txns = [
            exante_row(uuid="div1", id=1, symbolId="AAPL.NASDAQ", sum="100.0"),
            exante_row(
                uuid="tax1", id=2, symbolId="AAPL.NASDAQ", operationType="TAX", sum="-20.0", parentUuid="div1"
            ),
            exante_row(
                uuid="div2", id=3, timestamp=TS_2024_01_15 + 3_600_000, symbolId="MSFT.NASDAQ", sum="100.0"
            ),
            exante_row(
                uuid="tax2",
                id=4,
                timestamp=TS_2024_01_15 + 3_600_000,
                symbolId="MSFT.NASDAQ",
                operationType="TAX",
                sum="-50.0",
                parentUuid="div2",
            ),
            exante_row(
                uuid="refund1",
                id=5,
                timestamp=TS_2025_02_03,
                valueDate="2025-02-03",
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="25.0",
                parentUuid="tax1",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK", "MSFT.NASDAQ": "STOCK"})
        with pytest.raises(CalculationStopped, match="Over-refund detected.*refund1"):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_refund_exceeding_original_wht_raises(self, tmp_path, stable_nbp_rate):
        # AAPL.NASDAQ dividend 100 USD with WHT 15. Then standalone US TAX refund
        # of 20 USD (positive sum, refund) — exceeds the 15 WHT → over-refund.
        txns = [
            exante_row(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                symbolId="AAPL.NASDAQ",
                operationType="DIVIDEND",
                sum="100.0",
                asset="AAPL.NASDAQ",
            ),
            exante_row(
                uuid="tax1",
                id=2,
                timestamp=TS_2024_01_15 + 1000,
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="-15.0",
                asset="USD",
                parentUuid="div1",
            ),
            # Booked days after the dividend, so it links through its comment rather than by booking time.
            exante_row(
                uuid="refund1",
                id=3,
                timestamp=TS_2024_01_15 + 3 * 24 * 3600 * 1000,  # 3 days later
                valueDate="2024-01-18",
                symbolId=None,
                operationType="US TAX",
                sum="20.0",
                asset="USD",
                comment="2 shares ExD 2024-01-15 PD 2024-01-15 dividend AAPL.NASDAQ 100.00 USD",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(
            CalculationStopped, match="Over-refund detected.*Compare the rows with the broker's statement"
        ):
            calculator.calculate(path, rates=stable_nbp_rate)

    @pytest.mark.parametrize(
        "refund",
        [
            {
                "operationType": "TAX",
                "symbolId": "AAPL.NASDAQ",
                "sum": "40.0",
                "timestamp": TS_2024_01_15 + 2000,
            },
            {
                "operationType": "US TAX",
                "sum": "20.0",
                "parentUuid": "div1",
                "timestamp": TS_2024_01_15 + 2000,
            },
        ],
        ids=["matched_by_time", "linked_by_parent"],
    )
    def test_refund_of_a_dividend_exceeding_its_withholding_raises(self, tmp_path, stable_nbp_rate, refund):
        txns = [
            exante_row(
                uuid="div1", id=1, symbolId="AAPL.NASDAQ", operationType="DIVIDEND", sum="100.0", asset="USD"
            ),
            exante_row(
                uuid="tax1",
                id=2,
                timestamp=TS_2024_01_15 + 1000,
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="-15.0",
                asset="USD",
                parentUuid="div1",
            ),
            exante_row(uuid="refund1", id=3, asset="USD", **refund),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(
            CalculationStopped, match="Over-refund detected: .*AAPL.NASDAQ dividend of 2024-01-15"
        ):
            calculator.calculate(path, rates=stable_nbp_rate)


class TestPlnDividendUnknownCountry:
    def test_pln_dividend_unknown_exchange_raises(self, tmp_path, stable_nbp_rate):
        # PLN dividend with unrecognized exchange → derive_country returns "??"
        # → fail-fast (we don't know which UPO rate applies for an unknown source).
        # asset="PLN" makes parser._derive_currency return PLN; symbolId points to
        # an unknown exchange (.WSE not in _EXCHANGE_COUNTRY).
        txns = [
            exante_row(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                symbolId="MYSTERY.WSE",
                operationType="DIVIDEND",
                sum="50.0",
                asset="PLN",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"MYSTERY.WSE": "STOCK"})
        with pytest.raises(CalculationStopped, match="Unknown country for PLN dividend"):
            calculator.calculate(path, rates=stable_nbp_rate)


class TestUnknownCountry:
    def test_eur_dividend_unknown_exchange_raises(self, tmp_path, stable_nbp_rate):
        from pit_exante.country import UnknownCountryError

        txns = [
            exante_row(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                symbolId="SAP.XETRA",
                operationType="DIVIDEND",
                sum="100.0",
                asset="EUR",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"SAP.XETRA": "STOCK"})
        with pytest.raises(UnknownCountryError, match="_EXCHANGE_COUNTRY"):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_message_names_every_table_to_extend(self):
        from pit_exante.country import UnknownCountryError

        msg = str(UnknownCountryError("x"))
        for table in ("_EXCHANGE_COUNTRY", "_COUNTRY_UPO_RATE", "COUNTRY_FULL_NAME"):
            assert table in msg

    def test_sale_unknown_exchange_stops_before_any_file_is_written(self, tmp_path, monkeypatch, capsys):
        from pit_exante import cli, nbp

        monkeypatch.setattr(nbp.NbpApi, "fetch", lambda self, currency, d: Decimal("4.0"))

        ts_2023 = TS_2024_01_15 - 365 * 86_400_000
        ts_sell = TS_2024_01_15 + 86_400_000
        txns = [
            exante_row(
                uuid="d23",
                id=1,
                timestamp=ts_2023,
                valueDate="2023-01-15",
                symbolId="AAPL.NASDAQ",
                operationType="DIVIDEND",
                sum="10",
                asset="USD",
            ),
            exante_row(
                uuid="b",
                id=2,
                operationType="TRADE",
                symbolId="SAP.XETRA",
                sum="10",
                asset="SAP.XETRA",
                transactionPrice="100",
                orderId="o1",
            ),
            exante_row(
                uuid="bc",
                id=3,
                operationType="TRADE",
                symbolId="SAP.XETRA",
                sum="-1000",
                asset="EUR",
                orderId="o1",
            ),
            exante_row(
                uuid="s",
                id=4,
                operationType="TRADE",
                symbolId="SAP.XETRA",
                sum="-10",
                asset="SAP.XETRA",
                transactionPrice="50",
                timestamp=ts_sell,
                valueDate="2024-01-16",
                orderId="o2",
            ),
            exante_row(
                uuid="sc",
                id=5,
                operationType="TRADE",
                symbolId="SAP.XETRA",
                sum="500",
                asset="EUR",
                timestamp=ts_sell,
                valueDate="2024-01-16",
                orderId="o2",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"SAP.XETRA": "STOCK", "AAPL.NASDAQ": "STOCK"})
        out = tmp_path / "out"
        out.mkdir()
        for name in ("pit_2023.txt", "pit_2024.txt", "pit_all.csv"):
            (out / name).write_text("STALE")

        with pytest.raises(SystemExit) as stop:
            cli.main(["--transactions", str(path), "--output", str(out)])

        assert stop.value.code == 1
        assert "Unknown country for security sale SAP.XETRA" in capsys.readouterr().err
        assert {f.name: f.read_text() for f in out.iterdir()} == {
            "pit_2023.txt": "STALE",
            "pit_2024.txt": "STALE",
            "pit_all.csv": "STALE",
        }

    def test_tax_refund_for_unknown_exchange_without_dividend_raises(self, tmp_path, stable_nbp_rate):
        from pit_exante.country import UnknownCountryError

        txns = [
            exante_row(
                uuid="t1",
                id=1,
                operationType="US TAX",
                sum="5.0",
                asset="EUR",
                comment="10 shares ExD 2024-01-10 PD 2024-01-15 dividend SAP.XETRA 50.00 EUR",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"SAP.XETRA": "STOCK"})
        with pytest.raises(UnknownCountryError, match="SAP.XETRA"):
            calculator.calculate(path, rates=stable_nbp_rate)


class TestRefundCrossYear:
    def test_refund_in_later_year_raises(self, tmp_path, stable_nbp_rate):
        # Dividend in 2024, standalone US TAX refund in 2025 → cross-year.
        txns = [
            exante_row(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                valueDate="2024-01-15",
                symbolId="AAPL.NASDAQ",
                operationType="DIVIDEND",
                sum="100.0",
                asset="AAPL.NASDAQ",
            ),
            exante_row(
                uuid="tax1",
                id=2,
                timestamp=TS_2024_01_15 + 1000,
                valueDate="2024-01-15",
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="-15.0",
                asset="USD",
                parentUuid="div1",
            ),
            # Smaller than the withheld tax, so only the cross-year guard can fire
            exante_row(
                uuid="refund1",
                id=3,
                timestamp=TS_2025_02_03,
                valueDate="2025-02-03",
                symbolId=None,
                operationType="US TAX",
                sum="5.0",
                asset="USD",
                comment="2 shares ExD 2024-01-15 PD 2024-01-15 dividend AAPL.NASDAQ 100.00 USD",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(CalculationStopped, match="Refund cross-year detected"):
            calculator.calculate(path, rates=stable_nbp_rate)

    @pytest.mark.parametrize("parent", ["div1", "tax1"])
    def test_refund_linked_by_parent_in_later_year_raises(self, tmp_path, stable_nbp_rate, parent):
        txns = [
            exante_row(uuid="div1", id=1, symbolId="AAPL.NASDAQ", operationType="DIVIDEND", sum="100.0"),
            exante_row(
                uuid="tax1", id=2, symbolId="AAPL.NASDAQ", operationType="TAX", sum="-15.0", parentUuid="div1"
            ),
            exante_row(
                uuid="refund1",
                id=3,
                timestamp=TS_2025_02_03,
                valueDate="2025-02-03",
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="5.0",
                parentUuid=parent,
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(CalculationStopped, match="Refund cross-year detected.*art. 45 ust. 3a"):
            calculator.calculate(path, rates=stable_nbp_rate)

    @pytest.mark.parametrize("parent", ["div1", "refund1"])
    def test_additional_withholding_linked_by_parent_in_later_year_raises(
        self, tmp_path, stable_nbp_rate, parent
    ):
        txns = [
            exante_row(uuid="div1", id=1, symbolId="AAPL.NASDAQ", operationType="DIVIDEND", sum="100.0"),
            exante_row(
                uuid="tax1", id=2, symbolId="AAPL.NASDAQ", operationType="TAX", sum="-15.0", parentUuid="div1"
            ),
            exante_row(
                uuid="refund1",
                id=3,
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="5.0",
                parentUuid="div1",
            ),
            exante_row(
                uuid="tax2",
                id=4,
                timestamp=TS_2025_02_03,
                valueDate="2025-02-03",
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="-2.0",
                parentUuid=parent,
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(CalculationStopped, match="tax2.*an earlier year"):
            calculator.calculate(path, rates=stable_nbp_rate)

    @staticmethod
    def _dividend(uuid, id, ts, paid):
        return [
            exante_row(
                uuid=uuid,
                id=id,
                timestamp=ts,
                valueDate=paid,
                symbolId="AAPL.NASDAQ",
                operationType="DIVIDEND",
                sum="50.0",
                comment=f"2 shares ExD {paid} PD {paid} dividend AAPL.NASDAQ 50.00 USD",
            ),
            exante_row(
                uuid=f"{uuid}-tax",
                id=id + 1,
                timestamp=ts + 1000,
                valueDate=paid,
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="-7.5",
                parentUuid=uuid,
            ),
        ]

    def _refund_by_comment(self, comment, ts=TS_2025_02_03):
        return exante_row(
            uuid="refund1", id=9, timestamp=ts, operationType="US TAX", sum="2.0", comment=comment
        )

    @pytest.mark.parametrize(
        "comment",
        [
            "TY2024 H2 US TAX recalculation for AAPL.NASDAQ Income code:06",
            "Tax recalculation for 2 shares ExD 2024-01-15 PD 2024-01-15 dividend AAPL.NASDAQ 50.00 USD",
        ],
    )
    def test_refund_naming_an_earlier_year_by_comment_raises_after_a_dividend_of_its_own_year(
        self, tmp_path, stable_nbp_rate, comment
    ):
        txns = [
            *self._dividend("div1", 1, TS_2024_01_15, "2024-01-15"),
            *self._dividend("div2", 3, TS_2025_02_03 - 10 * DAY_MS, "2025-01-24"),
            self._refund_by_comment(comment),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(CalculationStopped, match="Refund cross-year detected.*art. 45 ust. 3a"):
            calculator.calculate(path, rates=stable_nbp_rate)

    @staticmethod
    def _later_refund_rows(withheld, refund, link="parent", other=()):
        paid = "2 shares ExD 2024-01-15 PD 2024-01-15 dividend AAPL.NASDAQ 100.00 USD"
        refund_row = {
            "parent": {"parentUuid": "tax1", "symbolId": "AAPL.NASDAQ", "operationType": "TAX"},
            "comment": {"operationType": "US TAX", "comment": f"Tax recalculation for {paid}"},
        }[link]
        return [
            exante_row(
                uuid="div1", id=1, symbolId="AAPL.NASDAQ", operationType="DIVIDEND", sum="100.0", comment=paid
            ),
            exante_row(
                uuid="tax1",
                id=2,
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum=f"-{withheld}",
                parentUuid="div1",
            ),
            *other,
            exante_row(
                uuid="refund1",
                id=9,
                timestamp=TS_2025_02_03,
                valueDate="2025-02-03",
                sum=refund,
                **refund_row,
            ),
        ]

    def _later_refund(self, tmp_path, withheld, refund, link="parent", other=()):
        txns = self._later_refund_rows(withheld, refund, link, other)
        overrides = {"AAPL.NASDAQ": "STOCK", "MSFT.NASDAQ": "STOCK"}
        return calculator.calculate(
            write_export(tmp_path, txns, symbol_overrides=overrides), rates=StubRates()
        )

    @pytest.mark.parametrize("link", ["parent", "comment"])
    def test_refund_of_tax_above_the_treaty_limit_changes_no_tax_and_is_listed(
        self, tmp_path, stable_nbp_rate, link
    ):
        reports, _ = self._later_refund(tmp_path, withheld="30.0", refund="15.0", link=link)
        by_year = {r.year: r for r in reports}
        assert (by_year[2024].dividends_tax_paid_pln, by_year[2024].dividends_tax_to_deduct_pln) == (
            Decimal("120.00"),
            Decimal("60.00"),
        )
        assert (by_year[2025].dividend_events, by_year[2025].dividends_tax_to_pay_pln) == ([], Decimal("0"))
        text = generate_year_report(by_year[2025], all_reports=reports)
        assert "2025-02-03  AAPL.NASDAQ     15.0 USD: zwrot podatku pobranego w 2024 ponad limit UPO" in text
        assert "KIS 0114-KDIP3-1.4011.797.2025.1.EC" in text

    def test_year_with_only_such_a_refund_needs_no_pit38(self, tmp_path, stable_nbp_rate):
        reports, _ = self._later_refund(tmp_path, withheld="30.0", refund="15.0")
        text = generate_year_report({r.year: r for r in reports}[2025], all_reports=reports)
        assert "PIT-38 z tego tytułu nie jest potrzebny" in text
        assert "pierwsze złożenie" not in text

    @pytest.mark.parametrize(("withheld", "refund"), [("30.0", "20.0"), ("15.0", "5.0")])
    def test_refund_reaching_the_deducted_part_stops_with_the_ways_to_report_it(
        self, tmp_path, stable_nbp_rate, withheld, refund
    ):
        with pytest.raises(
            CalculationStopped, match="art. 45 ust. 3a.*IPPB2/415-1047/08-6/MG.*poz. 48.*interpretation"
        ):
            self._later_refund(tmp_path, withheld=withheld, refund=refund)

    def test_refund_of_an_excess_another_dividend_let_the_country_deduct_stops(
        self, tmp_path, stable_nbp_rate
    ):
        untaxed = exante_row(
            uuid="div2", id=3, timestamp=TS_2024_01_15 + 3_600_000, symbolId="MSFT.NASDAQ", sum="100.0"
        )
        with pytest.raises(CalculationStopped, match="art. 45 ust. 3a.*IPPB2/415-1047/08-6/MG"):
            self._later_refund(tmp_path, withheld="30.0", refund="15.0", other=[untaxed])

    def test_refund_naming_an_earlier_payment_date_of_no_dividend_raises(self, tmp_path, stable_nbp_rate):
        txns = [
            *self._dividend("div1", 1, TS_2024_01_15, "2024-01-15"),
            *self._dividend("div2", 3, TS_2025_02_03 - 10 * DAY_MS, "2025-01-24"),
            self._refund_by_comment(
                "Tax recalculation for 2 shares ExD 2024-06-10 PD 2024-06-10 dividend AAPL.NASDAQ 50.00 USD"
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(CalculationStopped, match="Refund cross-year detected.*dividends of 2024"):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_refund_naming_a_tax_year_without_a_dividend_of_its_paper_on_the_account_raises(
        self, tmp_path, stable_nbp_rate
    ):
        txns = [
            *self._dividend("div1", 1, TS_2024_01_15, "2024-01-15"),
            self._refund_by_comment("TY2023 US TAX recalculation for AAPL.NASDAQ Income code:06"),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        (path.parent / "tax_years.json").write_text(json.dumps({"refund1": 2025}))
        with pytest.raises(CalculationStopped, match="Refund cross-year detected.*dividends of 2023"):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_refund_naming_a_payment_date_of_a_year_without_a_report_raises(self, tmp_path, stable_nbp_rate):
        txns = [
            *self._dividend("div1", 1, TS_2024_01_15, "2024-01-15"),
            self._refund_by_comment(
                "Tax recalculation for 2 shares ExD 2023-05-05 PD 2023-05-05 dividend AAPL.NASDAQ 50.00 USD"
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(CalculationStopped, match="Refund cross-year detected.*dividends of 2023"):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_rollback_of_a_refund_of_an_earlier_year_raises(self, tmp_path, stable_nbp_rate):
        txns = [
            *self._later_refund_rows(withheld="30.0", refund="15.0"),
            *self._dividend("div2", 20, TS_2025_02_03 + 10 * DAY_MS, "2025-02-13"),
            exante_row(
                uuid="rollback1",
                id=30,
                timestamp=TS_2025_02_03 + 10 * DAY_MS + 5000,
                valueDate="2025-02-13",
                operationType="US TAX",
                sum="-15.0",
                parentUuid="refund1",
                comment="Tax recalculation for 2 shares ExD 2025-02-13 PD 2025-02-13 dividend AAPL.NASDAQ 50.00 USD",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(CalculationStopped, match="rollback1.*an earlier year"):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_refund_naming_an_earlier_tax_year_is_not_matched_by_time_to_this_years_dividend(
        self, tmp_path, stable_nbp_rate
    ):
        txns = [
            *self._later_refund_rows(withheld="30.0", refund="1.0")[:2],
            *self._dividend("div2", 20, TS_2025_02_03, "2025-02-03"),
            self._refund_by_comment(
                "TY2024 H2 US TAX recalculation for AAPL.NASDAQ Income code:06", ts=TS_2025_02_03 + 30_000
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        reports, _ = calculator.calculate(path, rates=stable_nbp_rate)
        year = {r.year: r for r in reports}[2025]
        assert ([e.tax_withheld for e in year.dividend_events], len(year.undeducted_tax_refunds)) == (
            [Decimal("7.5")],
            1,
        )

    def test_withholding_naming_an_earlier_tax_year_on_a_dividend_day_raises(self, tmp_path, stable_nbp_rate):
        txns = [
            *self._dividend("div1", 1, TS_2024_01_15, "2024-01-15"),
            *self._dividend("div2", 3, TS_2025_02_03, "2025-02-03"),
            exante_row(
                uuid="tax9",
                id=9,
                timestamp=TS_2025_02_03 + 3_600_000,
                valueDate="2025-02-03",
                operationType="US TAX",
                sum="-2.0",
                comment="TY2024 US TAX recalculation for AAPL.NASDAQ Income code:06",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(CalculationStopped, match="tax9.*AAPL.NASDAQ dividends of 2024, an earlier year"):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_refund_of_a_tiny_amount_naming_a_year_without_dividends_raises(self, tmp_path, stable_nbp_rate):
        txns = [
            *self._dividend("div1", 1, TS_2024_01_15, "2024-01-15"),
            exante_row(
                uuid="refund1",
                id=9,
                timestamp=TS_2025_02_03,
                operationType="US TAX",
                sum="0.001",
                comment="Tax recalculation for 2 shares ExD 2023-05-05 PD 2023-05-05 dividend AAPL.NASDAQ 50.00 USD",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(
            CalculationStopped, match="Refund cross-year detected.*no AAPL.NASDAQ dividends of 2023"
        ):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_withholding_naming_an_earlier_tax_year_next_to_a_dividend_raises(
        self, tmp_path, stable_nbp_rate
    ):
        txns = [
            *self._dividend("div1", 1, TS_2024_01_15, "2024-01-15"),
            *self._dividend("div2", 3, TS_2025_02_03, "2025-02-03"),
            exante_row(
                uuid="tax9",
                id=9,
                timestamp=TS_2025_02_03 + 30_000,
                valueDate="2025-02-03",
                operationType="US TAX",
                sum="-2.0",
                comment="TY2024 US TAX recalculation for AAPL.NASDAQ Income code:06",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(CalculationStopped, match="tax9.*AAPL.NASDAQ dividends of 2024, an earlier year"):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_tax_row_with_a_symbol_naming_an_earlier_tax_year_is_not_matched_by_time(
        self, tmp_path, stable_nbp_rate
    ):
        txns = [
            *self._later_refund_rows(withheld="30.0", refund="1.0")[:2],
            *self._dividend("div2", 20, TS_2025_02_03, "2025-02-03"),
            exante_row(
                uuid="refund1",
                id=30,
                timestamp=TS_2025_02_03 + 30_000,
                valueDate="2025-02-03",
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="2.0",
                comment="TY2024 H2 US TAX recalculation for AAPL.NASDAQ Income code:06",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        reports, _ = calculator.calculate(path, rates=stable_nbp_rate)
        year = {r.year: r for r in reports}[2025]
        assert ([e.tax_withheld for e in year.dividend_events], len(year.undeducted_tax_refunds)) == (
            [Decimal("7.5")],
            1,
        )

    def test_refund_naming_a_tax_year_goes_to_that_years_dividends(self, tmp_path, stable_nbp_rate):
        txns = [
            exante_row(
                uuid="div0", id=1, timestamp=TS_2024_01_15 - 365 * DAY_MS, symbolId="AAPL.NASDAQ", sum="100.0"
            ),
            exante_row(
                uuid="tax0",
                id=2,
                timestamp=TS_2024_01_15 - 365 * DAY_MS,
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="-30.0",
                parentUuid="div0",
            ),
            *self._dividend("div1", 3, TS_2024_01_15, "2024-01-15"),
            self._refund_by_comment("TY2023 US TAX recalculation for AAPL.NASDAQ Income code:06"),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        reports, _ = calculator.calculate(path, rates=stable_nbp_rate)
        [refund] = {r.year: r for r in reports}[2025].undeducted_tax_refunds
        assert (refund.symbol, refund.dividend_year) == ("AAPL.NASDAQ", 2023)

    def test_refund_naming_a_payment_date_goes_to_that_dividend(self, tmp_path, stable_nbp_rate):
        txns = [
            *self._dividend("div1", 1, TS_2025_02_03 - 24 * DAY_MS, "2025-01-10"),
            *self._dividend("div2", 3, TS_2025_02_03 - 10 * DAY_MS, "2025-01-24"),
            self._refund_by_comment(
                "Tax recalculation for 2 shares ExD 2025-01-10 PD 2025-01-10 dividend AAPL.NASDAQ 50.00 USD"
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        reports, _ = calculator.calculate(path, rates=stable_nbp_rate)
        assert [div.tax_withheld for div in reports[0].dividend_events] == [Decimal("5.5"), Decimal("7.5")]


class TestCfdDividendRaises:
    def test_dividend_on_cfd_raises(self, tmp_path, stable_nbp_rate):
        # Dividend on a symbol classified as CFD → DERIVATIVE → fail-fast.
        # No anomaly at parsing stage — the fail-fast happens in post-loop
        # kind classification.
        txns = [
            exante_row(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                symbolId="FAKE.CFD",
                operationType="DIVIDEND",
                sum="10.0",
                asset="USD",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"FAKE.CFD": "CFD"})
        with pytest.raises(CalculationStopped, match="CFD/derivative dividend not supported"):
            calculator.calculate(path, rates=stable_nbp_rate)


class TestUnknownInstrumentRaises:
    def test_dividend_on_unknown_symbol_raises(self, tmp_path, stable_nbp_rate):
        # Dividend on a symbol with no metadata and no overrides → fail-fast
        # in the post-loop classification.
        txns = [
            exante_row(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                symbolId="UNKNOWN.SYM",
                operationType="DIVIDEND",
                sum="10.0",
                asset="USD",
            ),
        ]
        # No symbol_overrides written → empty dict
        path = write_export(tmp_path, txns, symbol_overrides={})
        with pytest.raises(
            CalculationStopped, match=r"Unknown instrument .*\(Symbol 'UNKNOWN.SYM' not in metadata"
        ):
            calculator.calculate(path, rates=stable_nbp_rate)


class TestUnknownSymbolTypeRaises:
    """symbolType not in EXANTE_TYPE_TO_KIND (e.g. WARRANT, RIGHT, ETN) must
    bubble up as UnknownTypeError through `calculate()`, not silently default.
    Mirrors test_dividend_on_unknown_symbol_raises but exercises the post-loop
    classification path on a symbol with metadata-but-unknown-type.
    """

    def test_dividend_on_unknown_symbolType_raises(self, tmp_path, stable_nbp_rate):
        from pit_exante.models import UnknownTypeError

        txns = [
            exante_row(
                uuid="div1",
                id=1,
                timestamp=TS_2024_01_15,
                symbolId="WAR.NYSE",
                operationType="DIVIDEND",
                sum="10.0",
                asset="WAR.NYSE",
            ),
        ]
        # Override declares WARRANT type — not in EXANTE_TYPE_TO_KIND.
        path = write_export(tmp_path, txns, symbol_overrides={"WAR.NYSE": "WARRANT"})
        with pytest.raises(UnknownTypeError):
            calculator.calculate(path, rates=stable_nbp_rate)


class TestTimezoneYearBoundary:
    """Timestamps near year boundary must be attributed using Polish
    timezone (CET = UTC+1), not UTC. A timestamp at 2024-12-31 23:30 UTC is
    2025-01-01 00:30 CET → must land in year 2025.
    """

    def test_late_dec_utc_lands_in_january_pl(self):
        from datetime import date, datetime
        from decimal import Decimal as D

        from pit_exante.calculator import _timestamp_date
        from pit_exante.models import Transaction

        ts_ms = int(datetime(2024, 12, 31, 23, 30, tzinfo=UTC).timestamp() * 1000)
        t = Transaction(
            uuid="t",
            timestamp=ts_ms,
            value_date=None,
            account_id="A",
            symbol_id=None,
            operation_type="DIVIDEND",
            sum=D("0"),
            transaction_price=None,
            asset="USD",
            currency="USD",
            order_id=None,
            parent_uuid=None,
            comment=None,
            id=1,
        )
        assert _timestamp_date(t) == date(2025, 1, 1)

    def test_early_jan_utc_stays_in_january_pl(self):
        from datetime import date, datetime
        from decimal import Decimal as D

        from pit_exante.calculator import _timestamp_date
        from pit_exante.models import Transaction

        ts_ms = int(datetime(2025, 1, 1, 0, 30, tzinfo=UTC).timestamp() * 1000)
        t = Transaction(
            uuid="t",
            timestamp=ts_ms,
            value_date=None,
            account_id="A",
            symbol_id=None,
            operation_type="DIVIDEND",
            sum=D("0"),
            transaction_price=None,
            asset="USD",
            currency="USD",
            order_id=None,
            parent_uuid=None,
            comment=None,
            id=2,
        )
        # 1:30 CET on Jan 1 → still Jan 1, year 2025.
        assert _timestamp_date(t) == date(2025, 1, 1)

    def test_dec_31_local_morning_stays_dec(self):
        from datetime import date, datetime
        from decimal import Decimal as D

        from pit_exante.calculator import _timestamp_date
        from pit_exante.models import Transaction

        # 2024-12-31 12:00 UTC → 13:00 CET → Dec 31, 2024.
        ts_ms = int(datetime(2024, 12, 31, 12, 0, tzinfo=UTC).timestamp() * 1000)
        t = Transaction(
            uuid="t",
            timestamp=ts_ms,
            value_date=None,
            account_id="A",
            symbol_id=None,
            operation_type="DIVIDEND",
            sum=D("0"),
            transaction_price=None,
            asset="USD",
            currency="USD",
            order_id=None,
            parent_uuid=None,
            comment=None,
            id=3,
        )
        assert _timestamp_date(t) == date(2024, 12, 31)


class TestReverseSplitOrchestration:
    """End-to-end CORPORATE ACTION processing: the removal, addition and cash
    legs of one corporate action are paired; the reverse split is applied to
    FIFO and the cash for the fraction is booked as a SECURITY sale.
    """

    def test_reverse_split_with_fractional_cash(self, tmp_path, stable_nbp_rate):
        # 1-for-2 reverse split: 101 shares → 50 shares, and 0.5 share paid in cash.
        txns = [
            exante_row(
                uuid="buy1",
                id=1,
                timestamp=TS_2024_01_15,
                valueDate="2024-01-15",
                symbolId="SPLIT.NYSE",
                operationType="TRADE",
                sum="101.0",
                transactionPrice="10.00",
                asset="SPLIT.NYSE",
                orderId="o1",
            ),
            exante_row(
                uuid="buy1c",
                id=2,
                timestamp=TS_2024_01_15,
                valueDate="2024-01-15",
                symbolId="SPLIT.NYSE",
                operationType="TRADE",
                sum="-1010.0",
                transactionPrice=None,
                asset="USD",
                orderId="o1",
            ),
            exante_row(
                uuid="ca-remove",
                id=3,
                timestamp=TS_2024_01_15 + 100 * 24 * 3600 * 1000,
                valueDate="2024-04-25",
                symbolId="SPLIT.NYSE",
                operationType="CORPORATE ACTION",
                sum="-101.0",
                asset="SPLIT.NYSE",
                parentUuid="ca-parent",
            ),
            # The addition leg is recognised by its transactionPrice.
            exante_row(
                uuid="ca-add",
                id=4,
                timestamp=TS_2024_01_15 + 100 * 24 * 3600 * 1000,
                valueDate="2024-04-25",
                symbolId="SPLIT.NYSE",
                operationType="CORPORATE ACTION",
                sum="50.0",
                transactionPrice="20.00",
                asset="SPLIT.NYSE",
                parentUuid="ca-parent",
            ),
            exante_row(
                uuid="ca-cash",
                id=5,
                timestamp=TS_2024_01_15 + 100 * 24 * 3600 * 1000,
                valueDate="2024-04-25",
                symbolId="SPLIT.NYSE",
                operationType="CORPORATE ACTION",
                sum="11.0",
                asset="USD",
                parentUuid="ca-parent",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"SPLIT.NYSE": "STOCK"})
        reports, positions = calculator.calculate(path, rates=stable_nbp_rate)
        r2024 = next(r for r in reports if r.year == 2024)
        [fractional] = [e for e in r2024.pit38_events if e.event_type == "fractional_cash"]

        from pit_exante.models import InstrumentKind

        assert fractional.kind == InstrumentKind.SECURITY
        assert fractional.income_pln == Decimal("44.00")
        assert fractional.cost_pln == Decimal("0")
        assert sum(lot.quantity for lot in positions[("TEST0001", "SPLIT.NYSE")]) == Decimal("50")

    def test_cash_leg_of_a_ticker_that_starts_like_its_currency_is_cash(self, tmp_path, stable_nbp_rate):
        day = TS_2024_01_15 + 100 * 24 * 3600 * 1000
        txns = [
            exante_row(
                uuid="b",
                id=1,
                symbolId="U.NYSE",
                operationType="TRADE",
                sum="101.0",
                transactionPrice="10.00",
                asset="U.NYSE",
                orderId="o1",
            ),
            exante_row(
                uuid="bc",
                id=2,
                symbolId="U.NYSE",
                operationType="TRADE",
                sum="-1010.0",
                asset="USD",
                orderId="o1",
            ),
            exante_row(
                uuid="out",
                id=3,
                timestamp=day,
                valueDate="2024-04-24",
                symbolId="U.NYSE",
                operationType="CORPORATE ACTION",
                sum="-101.0",
                asset="U.NYSE",
            ),
            exante_row(
                uuid="in",
                id=4,
                timestamp=day,
                valueDate="2024-04-24",
                symbolId="U.NYSE",
                operationType="CORPORATE ACTION",
                sum="50.0",
                asset="U.NYSE",
                transactionPrice="20.00",
            ),
            exante_row(
                uuid="cash",
                id=5,
                timestamp=day,
                valueDate="2024-04-24",
                symbolId="U.NYSE",
                operationType="CORPORATE ACTION",
                sum="11.0",
                asset="USD",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"U.NYSE": "STOCK"})
        reports, positions = calculator.calculate(path, rates=stable_nbp_rate)
        [fractional] = [e for r in reports for e in r.pit38_events if e.event_type == "fractional_cash"]
        assert fractional.income_pln == Decimal("44.00")
        assert sum(lot.quantity for lot in positions[("TEST0001", "U.NYSE")]) == Decimal("50")


class TestRowsTheCalculatorCannotPlaceStop:
    def _bought(self, symbol):
        return [
            exante_row(
                uuid="b1",
                id=1,
                symbolId=symbol,
                operationType="TRADE",
                sum="10.0",
                transactionPrice="20.00",
                asset=symbol,
                orderId="o1",
            ),
            exante_row(
                uuid="b1c",
                id=2,
                symbolId=symbol,
                operationType="TRADE",
                sum="-200.0",
                asset="USD",
                orderId="o1",
            ),
        ]

    def _corporate_action(self, uuid, id, symbol, asset, amount, price=None):
        return exante_row(
            uuid=uuid,
            id=id,
            timestamp=TS_2025_02_03,
            valueDate="2025-02-03",
            symbolId=symbol,
            operationType="CORPORATE ACTION",
            sum=amount,
            asset=asset,
            transactionPrice=price,
            parentUuid="ca",
        )

    @pytest.mark.parametrize(
        ("fields", "missing"),
        [
            ({"comment": None}, "no comment"),
            ({"symbolId": None, "comment": "Stock split 2 for 1"}, "no symbolId"),
        ],
    )
    def test_stock_split_without_its_symbol_or_ratio_stops(self, tmp_path, stable_nbp_rate, fields, missing):
        split = exante_row(
            uuid="split1",
            id=3,
            timestamp=TS_2025_02_03,
            valueDate="2025-02-03",
            symbolId="SPLIT.NYSE",
            operationType="STOCK SPLIT",
            sum="10.0",
            asset="SPLIT.NYSE",
            comment="Stock split 2 for 1",
        )
        split.update(fields)
        path = write_export(
            tmp_path, self._bought("SPLIT.NYSE") + [split], symbol_overrides={"SPLIT.NYSE": "STOCK"}
        )
        with pytest.raises(
            CalculationStopped, match=f"STOCK SPLIT .*split1.* has {missing}.*broker's statement"
        ):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_corporate_action_without_a_symbol_stops(self, tmp_path, stable_nbp_rate):
        txns = self._bought("REV.NYSE") + [self._corporate_action("ca-x", 3, None, "REV.NYSE", "-10.0")]
        path = write_export(tmp_path, txns, symbol_overrides={"REV.NYSE": "STOCK"})
        with pytest.raises(
            CalculationStopped, match="CORPORATE ACTION .*ca-x.* has no symbolId.*broker's statement"
        ):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_priced_trade_without_a_symbol_stops(self, tmp_path, stable_nbp_rate):
        txns = self._bought("REV.NYSE")
        txns[0]["symbolId"] = None
        path = write_export(tmp_path, txns, symbol_overrides={"REV.NYSE": "STOCK"})
        with pytest.raises(CalculationStopped, match="TRADE .*b1.* has no symbolId.*broker's statement"):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_cash_takeover_without_new_shares_stops(self, tmp_path, stable_nbp_rate):
        txns = self._bought("TAKE.NYSE") + [
            self._corporate_action("ca-out", 3, "TAKE.NYSE", "TAKE.NYSE", "-10.0"),
            self._corporate_action("ca-cash", 4, "TAKE.NYSE", "USD", "250.0"),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"TAKE.NYSE": "STOCK"})
        with pytest.raises(CalculationStopped, match="TAKE.NYSE .* is not a reverse split"):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_new_shares_without_removed_ones_stop(self, tmp_path, stable_nbp_rate):
        txns = self._bought("SPIN.NYSE") + [
            self._corporate_action("ca-in", 3, "SPIN.NYSE", "SPIN.NYSE", "3.0", price="5.00"),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"SPIN.NYSE": "STOCK"})
        with pytest.raises(CalculationStopped, match="is not a reverse split"):
            calculator.calculate(path, rates=stable_nbp_rate)

    @pytest.mark.parametrize(
        ("bought", "removed", "message"),
        [
            (False, "-10.0", "removes 10.0 shares, but 0 are on record"),
            (True, "-4.0", "removes 4.0 shares, but 10.0 are on record"),
        ],
    )
    def test_reverse_split_removing_other_than_the_shares_on_record_stops(
        self, tmp_path, stable_nbp_rate, bought, removed, message
    ):
        txns = (self._bought("REV.NYSE") if bought else []) + [
            self._corporate_action("ca-out", 3, "REV.NYSE", "REV.NYSE", removed),
            self._corporate_action("ca-in", 4, "REV.NYSE", "REV.NYSE", "2.0", price="40.00"),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"REV.NYSE": "STOCK"})
        with pytest.raises(
            CalculationStopped, match=f"REV.NYSE .*{message}.*Check REV.NYSE in the broker's statement"
        ):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_tax_row_with_unknown_parent_and_no_comment_stops(self, tmp_path, stable_nbp_rate):
        txns = [
            exante_row(
                uuid="tax1", operationType="TAX", sum="-3.0", asset="USD", parentUuid="no-such-dividend"
            )
        ]
        path = write_export(tmp_path, txns)
        with pytest.raises(
            CalculationStopped,
            match="tax1.*links to no dividend \\(its parent no-such-dividend is no dividend.*take the row out",
        ):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_additional_us_withholding_without_a_dividend_that_day_stops(self, tmp_path, stable_nbp_rate):
        txns = [
            exante_row(
                uuid="div1", id=1, symbolId="AAPL.NASDAQ", operationType="DIVIDEND", sum="100.0", asset="USD"
            ),
            exante_row(
                uuid="ustax1",
                id=2,
                timestamp=TS_2024_01_15 + 10 * 24 * 3600 * 1000,
                valueDate="2024-01-25",
                operationType="US TAX",
                sum="-5.0",
                asset="USD",
                comment="2 shares ExD 2024-01-15 PD 2024-01-15 dividend AAPL.NASDAQ 100.00 USD",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(
            CalculationStopped, match="AAPL.NASDAQ on 2024-01-25 .*matches no dividend.*take the row out"
        ):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_tax_row_of_a_paper_with_no_dividend_within_a_minute_stops(self, tmp_path, stable_nbp_rate):
        txns = [
            exante_row(
                uuid="div1", id=1, symbolId="AAPL.NASDAQ", operationType="DIVIDEND", sum="100.0", asset="USD"
            ),
            exante_row(
                uuid="tax3",
                id=2,
                timestamp=TS_2024_01_15 + 24 * 3600 * 1000,
                valueDate="2024-01-16",
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="-15.0",
                asset="USD",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(
            CalculationStopped, match="tax3.*matches no dividend of AAPL.NASDAQ.*take the row out"
        ):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_tax_row_without_a_settlement_currency_stops(self, tmp_path, monkeypatch):
        def rate_needing_a_currency(currency, transaction_date):
            assert currency is not None, "a rate asked without a currency"
            return Decimal("4.0")

        rates = StubRates(by=rate_needing_a_currency)
        txns = [exante_row(uuid="tax2", operationType="TAX", sum="-1.0", symbolId="ODD.XYZ", asset="ODD.XYZ")]
        path = write_export(tmp_path, txns)
        with pytest.raises(UnknownCurrencyError, match="ODD.XYZ"):
            calculator.calculate(path, rates=rates)


class TestTaxRowMatchedToADividendByTime:
    def test_a_refund_lowers_the_tax_withheld(self, tmp_path, stable_nbp_rate):
        txns = [
            exante_row(
                uuid="div1", id=1, symbolId="AAPL.NASDAQ", operationType="DIVIDEND", sum="100.0", asset="USD"
            ),
            exante_row(
                uuid="tax1",
                id=2,
                timestamp=TS_2024_01_15 + 1000,
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="-15.0",
                asset="USD",
                parentUuid="div1",
            ),
            exante_row(
                uuid="refund1",
                id=3,
                timestamp=TS_2024_01_15 + 2000,
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="5.0",
                asset="USD",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        reports, _ = calculator.calculate(path, rates=stable_nbp_rate)
        [div] = reports[0].dividend_events
        assert (div.tax_withheld, div.tax_withheld_pln) == (Decimal("10.0"), Decimal("40.00"))


class TestRefundRate:
    @pytest.mark.parametrize("parent", ["div1", "tax1"])
    def test_a_later_refund_takes_the_rate_of_the_tax_it_returns(self, tmp_path, monkeypatch, parent):
        rates = StubRates(
            by=lambda currency, d: Decimal("4.0") if d == date(2024, 1, 15) else Decimal("4.5"),
        )
        txns = [
            exante_row(uuid="div1", id=1, symbolId="AAPL.NASDAQ", operationType="DIVIDEND", sum="100.0"),
            exante_row(
                uuid="tax1", id=2, symbolId="AAPL.NASDAQ", operationType="TAX", sum="-15.0", parentUuid="div1"
            ),
            exante_row(
                uuid="refund1",
                id=3,
                timestamp=TS_2024_03_07,
                valueDate="2024-03-07",
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="5.0",
                parentUuid=parent,
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        reports, _ = calculator.calculate(path, rates=rates)
        [div] = reports[0].dividend_events
        assert (div.tax_withheld, div.tax_withheld_pln) == (Decimal("10.0"), Decimal("40.00"))

    def test_a_rollback_of_a_refund_takes_the_rate_of_the_refund(self, tmp_path, monkeypatch):
        rates = StubRates(
            by=lambda currency, d: Decimal("4.0") if d == date(2024, 1, 15) else Decimal("4.5"),
        )
        later = {"timestamp": TS_2024_03_07, "valueDate": "2024-03-07", "symbolId": "AAPL.NASDAQ"}
        txns = [
            exante_row(uuid="div1", id=1, symbolId="AAPL.NASDAQ", operationType="DIVIDEND", sum="100.0"),
            exante_row(
                uuid="tax1", id=2, symbolId="AAPL.NASDAQ", operationType="TAX", sum="-15.0", parentUuid="div1"
            ),
            exante_row(uuid="refund1", id=3, operationType="TAX", sum="5.0", parentUuid="div1", **later),
            exante_row(
                uuid="rollback1", id=4, operationType="TAX", sum="-5.0", parentUuid="refund1", **later
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        reports, _ = calculator.calculate(path, rates=rates)
        [div] = reports[0].dividend_events
        assert (div.tax_withheld, div.tax_withheld_pln) == (Decimal("15.0"), Decimal("60.00"))

    def test_a_refund_by_comment_keeps_an_additional_withholding_at_its_own_rate(self, tmp_path, monkeypatch):
        rates = StubRates(
            by=lambda currency, d: Decimal("4.0") if d == date(2024, 1, 15) else Decimal("4.5"),
        )
        txns = [
            exante_row(uuid="div1", id=1, symbolId="AAPL.NASDAQ", operationType="DIVIDEND", sum="100.0"),
            exante_row(
                uuid="tax1", id=2, symbolId="AAPL.NASDAQ", operationType="TAX", sum="-15.0", parentUuid="div1"
            ),
            exante_row(
                uuid="tax2",
                id=3,
                timestamp=TS_2024_03_07,
                valueDate="2024-03-07",
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="-3.0",
                parentUuid="div1",
            ),
            exante_row(
                uuid="refund1",
                id=4,
                timestamp=TS_2024_03_07 + 10 * DAY_MS,
                valueDate="2024-03-17",
                operationType="US TAX",
                sum="2.0",
                comment="TY2024 US TAX recalculation for AAPL.NASDAQ Income code:06",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        reports, _ = calculator.calculate(path, rates=rates)
        [div] = reports[0].dividend_events
        assert (div.tax_withheld, div.tax_withheld_pln) == (Decimal("16.0"), Decimal("65.50"))

    def test_a_refund_of_a_tax_row_matched_by_time_takes_the_rate_of_that_row(self, tmp_path, monkeypatch):
        rates = StubRates(
            by=lambda currency, d: Decimal("4.0") if d == date(2024, 1, 15) else Decimal("4.5"),
        )
        txns = [
            exante_row(uuid="div1", id=1, symbolId="AAPL.NASDAQ", operationType="DIVIDEND", sum="100.0"),
            exante_row(
                uuid="tax1",
                id=2,
                timestamp=TS_2024_01_15 + 1000,
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="-15.0",
            ),
            exante_row(
                uuid="refund1",
                id=3,
                timestamp=TS_2024_03_07,
                valueDate="2024-03-07",
                symbolId="AAPL.NASDAQ",
                operationType="TAX",
                sum="5.0",
                parentUuid="tax1",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        reports, _ = calculator.calculate(path, rates=rates)
        [div] = reports[0].dividend_events
        assert (div.tax_withheld, div.tax_withheld_pln) == (Decimal("10.0"), Decimal("40.00"))

    def test_a_rollback_of_a_refund_of_a_tax_row_takes_the_rate_of_the_refund(self, tmp_path, monkeypatch):
        rates = StubRates(
            by=lambda currency, d: Decimal("4.0") if d == date(2024, 1, 15) else Decimal("4.5"),
        )
        later = {"timestamp": TS_2024_03_07, "valueDate": "2024-03-07", "symbolId": "AAPL.NASDAQ"}
        txns = [
            exante_row(uuid="div1", id=1, symbolId="AAPL.NASDAQ", operationType="DIVIDEND", sum="100.0"),
            exante_row(
                uuid="tax1", id=2, symbolId="AAPL.NASDAQ", operationType="TAX", sum="-15.0", parentUuid="div1"
            ),
            exante_row(uuid="refund1", id=3, operationType="TAX", sum="5.0", parentUuid="tax1", **later),
            exante_row(
                uuid="rollback1", id=4, operationType="TAX", sum="-5.0", parentUuid="refund1", **later
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        reports, _ = calculator.calculate(path, rates=rates)
        [div] = reports[0].dividend_events
        assert (div.tax_withheld, div.tax_withheld_pln) == (Decimal("15.0"), Decimal("60.00"))


class TestTaxCorrectionWithoutADividend:
    def test_refund_naming_an_earlier_payment_date_of_a_paper_without_dividends_needs_a_year(
        self, tmp_path, stable_nbp_rate
    ):
        txns = [
            exante_row(
                uuid="refund1",
                timestamp=TS_2025_02_03,
                operationType="US TAX",
                sum="2.0",
                comment="Tax recalculation for 2 shares ExD 2024-01-15 PD 2024-01-15 dividend AAPL.NASDAQ 50.00 USD",
            )
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(CalculationStopped, match="refund1.*corrects tax year 2024"):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_correction_for_a_paper_without_dividends_goes_to_that_papers_country(
        self, tmp_path, stable_nbp_rate
    ):
        txns = [
            exante_row(
                uuid="tax-ca",
                operationType="TAX",
                sum="-3.0",
                asset="CAD",
                comment="10 shares ExD 2024-01-10 PD 2024-01-15 dividend MAPLE.TMX 5.00 CAD",
            )
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"MAPLE.TMX": "STOCK"})
        reports, _ = calculator.calculate(path, rates=stable_nbp_rate)
        assert [(e.symbol, e.country) for e in reports[0].dividend_events] == [("MAPLE.TMX", "CA")]

    def test_refund_of_another_tax_year_with_dividends_only_in_another_account_stops(
        self, tmp_path, stable_nbp_rate
    ):
        txns = [
            exante_row(
                uuid="div1", id=1, symbolId="AAPL.NASDAQ", operationType="DIVIDEND", sum="100.0", asset="USD"
            ),
            exante_row(
                uuid="refund-ty",
                id=2,
                timestamp=TS_2024_03_07,
                valueDate="2024-03-07",
                accountId="TEST0002.001",
                operationType="US TAX",
                sum="1.0",
                asset="USD",
                comment="TY2023 US TAX recalculation for AAPL.NASDAQ",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"AAPL.NASDAQ": "STOCK"})
        with pytest.raises(CalculationStopped, match="refund-ty.*corrects tax year 2023"):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_us_tax_refund_goes_to_the_us_whichever_path_books_it(self, tmp_path, stable_nbp_rate):
        txns = [
            exante_row(
                uuid="div1", id=1, symbolId="MAPLE.TMX", operationType="DIVIDEND", sum="10.0", asset="CAD"
            ),
            exante_row(
                uuid="refund-us",
                id=2,
                timestamp=TS_2024_03_07,
                valueDate="2024-03-07",
                accountId="TEST0002.001",
                operationType="US TAX",
                sum="1.0",
                asset="CAD",
                comment="TY2024 US TAX recalculation for MAPLE.TMX",
            ),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"MAPLE.TMX": "STOCK"})
        reports, _ = calculator.calculate(path, rates=stable_nbp_rate)
        refunds = [(e.symbol, e.country) for r in reports for e in r.dividend_events if e.gross_amount == 0]
        assert refunds == [("US_TAX_RECALC", "US")]

    def test_correction_naming_no_paper_stops_unless_it_is_us_tax(self, tmp_path, stable_nbp_rate):
        txns = [
            exante_row(
                uuid="tax-x",
                operationType="TAX",
                sum="-3.0",
                asset="EUR",
                comment="Withholding tax adjustment",
            )
        ]
        path = write_export(tmp_path, txns)
        with pytest.raises(CalculationStopped, match="tax-x.*names no paper.*take the row out"):
            calculator.calculate(path, rates=stable_nbp_rate)


DAY_MS = 24 * 3600 * 1000


def _ca(uuid, id, ts, value_date, asset, amount, price=None):
    return exante_row(
        uuid=uuid,
        id=id,
        timestamp=ts,
        valueDate=value_date,
        symbolId="SPLIT.NYSE",
        operationType="CORPORATE ACTION",
        sum=amount,
        asset=asset,
        transactionPrice=price,
    )


class TestCorporateActionPairing:
    def _bought(self, shares):
        return [
            exante_row(
                uuid="b",
                id=1,
                symbolId="SPLIT.NYSE",
                operationType="TRADE",
                sum=shares,
                transactionPrice="10.00",
                asset="SPLIT.NYSE",
                orderId="o1",
            ),
            exante_row(
                uuid="bc",
                id=2,
                symbolId="SPLIT.NYSE",
                operationType="TRADE",
                sum="-1010.0",
                asset="USD",
                orderId="o1",
            ),
        ]

    def test_two_reverse_splits_of_one_stock_each_pay_their_fraction(self, tmp_path, stable_nbp_rate):
        first = TS_2024_01_15 + 100 * DAY_MS
        second = TS_2025_02_03 + 10 * DAY_MS
        txns = self._bought("101.0") + [
            _ca("r1-out", 3, first, "2024-04-24", "SPLIT.NYSE", "-101.0"),
            _ca("r1-in", 4, first, "2024-04-24", "SPLIT.NYSE", "50.0", price="20.00"),
            _ca("r1-cash", 5, first + DAY_MS, "2024-04-25", "USD", "11.0"),
            _ca("r2-out", 6, second, "2025-02-13", "SPLIT.NYSE", "-50.0"),
            _ca("r2-in", 7, second, "2025-02-13", "SPLIT.NYSE", "16.0", price="60.00"),
            _ca("r2-cash", 8, second + DAY_MS, "2025-02-14", "USD", "13.0"),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"SPLIT.NYSE": "STOCK"})
        reports, positions = calculator.calculate(path, rates=stable_nbp_rate)

        cash_by_year = {
            r.year: [e.income_pln for e in r.pit38_events if e.event_type == "fractional_cash"]
            for r in reports
        }
        assert cash_by_year[2024] == [Decimal("44.00")]
        assert cash_by_year[2025] == [Decimal("52.00")]
        assert sum(lot.quantity for lot in positions[("TEST0001", "SPLIT.NYSE")]) == Decimal("16")

    def test_cash_between_two_share_events_of_one_week_stops(self, tmp_path, stable_nbp_rate):
        start = TS_2024_01_15 + 100 * DAY_MS
        txns = self._bought("101.0") + [
            _ca("a-out", 3, start, "2024-04-24", "SPLIT.NYSE", "-101.0"),
            _ca("a-in", 4, start, "2024-04-24", "SPLIT.NYSE", "50.0", price="20.00"),
            _ca("b-out", 5, start + 2 * DAY_MS, "2024-04-26", "SPLIT.NYSE", "-50.0"),
            _ca("b-in", 6, start + 2 * DAY_MS, "2024-04-26", "SPLIT.NYSE", "25.0", price="40.00"),
            _ca("cash", 7, start + 3 * DAY_MS, "2024-04-27", "USD", "11.0"),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"SPLIT.NYSE": "STOCK"})
        with pytest.raises(CalculationStopped, match="cannot be paired.*_corporate_action_events"):
            calculator.calculate(path, rates=stable_nbp_rate)

    def test_two_removals_of_shares_on_one_day_stop(self, tmp_path, stable_nbp_rate):
        day = TS_2024_01_15 + 100 * DAY_MS
        txns = self._bought("101.0") + [
            _ca("x-out", 3, day, "2024-04-24", "SPLIT.NYSE", "-51.0"),
            _ca("y-out", 4, day, "2024-04-24", "SPLIT.NYSE", "-50.0"),
            _ca("x-in", 5, day, "2024-04-24", "SPLIT.NYSE", "50.0", price="20.00"),
        ]
        path = write_export(tmp_path, txns, symbol_overrides={"SPLIT.NYSE": "STOCK"})
        with pytest.raises(CalculationStopped, match="more than one removal.*_corporate_action_events"):
            calculator.calculate(path, rates=stable_nbp_rate)


TS_2024_03_07 = 1709812800000  # 2024-03-07 12:00 UTC


class TestRecalculationOfAnotherTaxYear:
    def _run(self, tmp_path, comment="TY2023 US TAX recalculation", tax_years=None):
        txns = [
            exante_row(
                uuid="recalc",
                timestamp=TS_2024_03_07,
                valueDate="2024-03-07",
                operationType="US TAX",
                sum="2.50",
                asset="USD",
                comment=comment,
            )
        ]
        path = write_export(tmp_path, txns)
        if tax_years is not None:
            (path.parent / "tax_years.json").write_text(json.dumps(tax_years))
        reports, _ = calculator.calculate(path, rates=StubRates())
        return {r.year: [(e.date, e.tax_withheld) for e in r.dividend_events] for r in reports}

    def test_without_a_recorded_year_it_stops(self, tmp_path, stable_nbp_rate):
        with pytest.raises(CalculationStopped, match="corrects tax year 2023"):
            self._run(tmp_path)

    def test_recorded_booking_year_keeps_it_where_it_was_booked(self, tmp_path, stable_nbp_rate):
        events = self._run(tmp_path, tax_years={"recalc": 2024})
        assert events == {2024: [(date(2024, 3, 7), Decimal("-2.50"))]}

    def test_recorded_corrected_year_moves_it_to_that_year(self, tmp_path, stable_nbp_rate):
        events = self._run(tmp_path, tax_years={"recalc": 2023})
        assert events == {2023: [(date(2023, 12, 31), Decimal("-2.50"))]}

    def test_a_year_that_is_neither_stops(self, tmp_path, stable_nbp_rate):
        with pytest.raises(CalculationStopped, match="corrects tax year 2023"):
            self._run(tmp_path, tax_years={"recalc": 2022})

    def test_recalculation_of_the_booking_year_needs_no_decision(self, tmp_path, stable_nbp_rate):
        events = self._run(tmp_path, comment="TY2024 US TAX recalculation")
        assert events == {2024: [(date(2024, 3, 7), Decimal("-2.50"))]}


def test_a_split_applies_to_every_main_account_that_holds_the_paper(tmp_path, stable_nbp_rate):
    day = 86_400_000

    def bought(account, n):
        return [
            exante_row(
                uuid=f"buy-{account}",
                id=n,
                accountId=account,
                symbolId="SPLIT.NYSE",
                operationType="TRADE",
                sum="100",
                transactionPrice="100",
                asset="SPLIT.NYSE",
                orderId=f"o-{account}",
            ),
            exante_row(
                uuid=f"cash-{account}",
                id=n + 1,
                accountId=account,
                symbolId="SPLIT.NYSE",
                operationType="TRADE",
                sum="-10000",
                asset="USD",
                orderId=f"o-{account}",
            ),
        ]

    def split(account, n):
        return exante_row(
            uuid=f"split-{account}",
            id=n,
            accountId=account,
            timestamp=TS_2025_02_03,
            valueDate="2025-02-03",
            symbolId="SPLIT.NYSE",
            operationType="STOCK SPLIT",
            sum="300",
            asset="SPLIT.NYSE",
            comment="Stock split 4 for 1",
        )

    sale = [
        exante_row(
            uuid="sell",
            id=20,
            accountId="BBB2222.001",
            timestamp=TS_2025_02_03 + day,
            valueDate="2025-02-04",
            symbolId="SPLIT.NYSE",
            operationType="TRADE",
            sum="-100",
            transactionPrice="30",
            asset="SPLIT.NYSE",
            orderId="o-sell",
        ),
        exante_row(
            uuid="sell-cash",
            id=21,
            accountId="BBB2222.001",
            timestamp=TS_2025_02_03 + day,
            valueDate="2025-02-04",
            symbolId="SPLIT.NYSE",
            operationType="TRADE",
            sum="3000",
            asset="USD",
            orderId="o-sell",
        ),
    ]
    rows = (
        bought("AAA1111.001", 1)
        + bought("BBB2222.001", 3)
        + [split("AAA1111.001", 10), split("BBB2222.001", 11)]
        + sale
    )
    path = write_export(tmp_path, rows, symbol_overrides={"SPLIT.NYSE": "STOCK"})

    reports, _ = calculator.calculate(path, rates=stable_nbp_rate)

    [sale_event] = [r for r in reports if r.year == 2025][0].papiery_wart_events
    assert (sale_event.income_original, sale_event.cost_original) == (Decimal("3000"), Decimal("2500"))


def test_a_split_without_a_value_date_is_applied_once(tmp_path, stable_nbp_rate):
    rows = [
        exante_row(
            uuid="buy",
            id=1,
            symbolId="SPLIT.NYSE",
            operationType="TRADE",
            sum="10",
            transactionPrice="100",
            asset="SPLIT.NYSE",
            orderId="o1",
        ),
        exante_row(
            uuid="cash",
            id=2,
            symbolId="SPLIT.NYSE",
            operationType="TRADE",
            sum="-1000",
            asset="USD",
            orderId="o1",
        ),
    ] + [
        exante_row(
            uuid=f"split-{n}",
            id=10 + n,
            accountId=f"TEST0001.00{n}",
            timestamp=TS_2025_02_03,
            valueDate=None,
            symbolId="SPLIT.NYSE",
            operationType="STOCK SPLIT",
            sum="5",
            asset="SPLIT.NYSE",
            comment="Stock split 2 for 1",
        )
        for n in (1, 2)
    ]
    path = write_export(tmp_path, rows, symbol_overrides={"SPLIT.NYSE": "STOCK"})

    _, positions = calculator.calculate(path, rates=stable_nbp_rate)

    assert sum(lot.quantity for lot in positions[("TEST0001", "SPLIT.NYSE")]) == Decimal("20")
