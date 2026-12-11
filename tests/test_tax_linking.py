"""Linking a tax row to a dividend: `link` decides and changes nothing, `book` carries the decision out."""

from dataclasses import asdict
from decimal import Decimal

import pytest

from exports import StubRates, exante_row, write_export
from pit_exante import calculator
from pit_exante.calculator import DividendLedger, LinkContext, book, link
from pit_exante.models import CalculationStopped, DividendEvent, Transaction
from pit_exante.parser import parse_transactions

TS_2024_01_15 = 1705320000000
DAY_MS = 86_400_000
NEXT_YEAR_MS = 366 * DAY_MS

PAPER = "AAPL.NASDAQ"
JANUARY = f"10 shares ExD 2024-01-12 PD 2024-01-15 dividend {PAPER} 1.00 USD"
FEBRUARY = f"10 shares ExD 2024-02-12 PD 2024-02-15 dividend {PAPER} 1.00 USD"
MARCH = f"10 shares ExD 2024-03-12 PD 2024-03-15 dividend {PAPER} 1.00 USD"

CONTEXT = LinkContext(rates=StubRates(), country_of=lambda symbol, currency: "US", tax_years={})


def dividend(uuid: str, id: int, timestamp: int, comment: str = JANUARY) -> dict:
    return exante_row(uuid=uuid, id=id, timestamp=timestamp, symbolId=PAPER, sum="100.0", comment=comment)


def tax(uuid: str, id: int, timestamp: int, sum: str, **fields) -> dict:
    return exante_row(uuid=uuid, id=id, timestamp=timestamp, operationType="TAX", sum=sum, **fields)


def us_tax(uuid: str, id: int, timestamp: int, sum: str, comment: str) -> dict:
    return exante_row(uuid=uuid, id=id, timestamp=timestamp, operationType="US TAX", sum=sum, comment=comment)


WAYS = {
    "parent dividend": (
        [dividend("d1", 1, TS_2024_01_15), tax("t1", 2, TS_2024_01_15 + 1000, "-15.0", parentUuid="d1")],
        calculator._AttachAtRate,
    ),
    "parent tax row": (
        [
            dividend("d1", 1, TS_2024_01_15),
            tax("t1", 2, TS_2024_01_15 + 1000, "-15.0", parentUuid="d1"),
            tax("r1", 3, TS_2024_01_15 + DAY_MS, "5.0", parentUuid="t1"),
        ],
        calculator._AttachAtRate,
    ),
    "parent dividend of an earlier year, refund": (
        [
            dividend("d1", 1, TS_2024_01_15),
            tax("r1", 2, TS_2024_01_15 + NEXT_YEAR_MS, "5.0", parentUuid="d1"),
        ],
        calculator._LaterYearRefund,
    ),
    "parent dividend of an earlier year, withholding": (
        [
            dividend("d1", 1, TS_2024_01_15),
            tax("t1", 2, TS_2024_01_15 + NEXT_YEAR_MS, "-5.0", parentUuid="d1"),
        ],
        calculator._Stop,
    ),
    "booking time": (
        [dividend("d1", 1, TS_2024_01_15), tax("t1", 2, TS_2024_01_15 + 1000, "-15.0", symbolId=PAPER)],
        calculator._AttachSigned,
    ),
    "booking time, no dividend yet": (
        [dividend("d0", 1, TS_2024_01_15 - DAY_MS), tax("t1", 2, TS_2024_01_15, "-15.0", symbolId=PAPER)],
        calculator._Defer,
    ),
    "booking time of the paper the comment names": (
        [dividend("d1", 1, TS_2024_01_15), us_tax("t1", 2, TS_2024_01_15 + 90_000, "-15.0", JANUARY)],
        calculator._AttachSigned,
    ),
    "payment date from the comment": (
        [
            dividend("d1", 1, TS_2024_01_15),
            tax("t1", 2, TS_2024_01_15 + 1000, "-15.0", parentUuid="d1"),
            dividend("d2", 3, TS_2024_01_15 + 31 * DAY_MS, FEBRUARY),
            tax("t2", 4, TS_2024_01_15 + 31 * DAY_MS + 1000, "-15.0", parentUuid="d2"),
            us_tax("r1", 5, TS_2024_01_15 + 40 * DAY_MS, "5.0", JANUARY),
        ],
        calculator._AttachRefund,
    ),
    "dividend of the same day": (
        [
            dividend("d1", 1, TS_2024_01_15),
            tax("t1", 2, TS_2024_01_15 + 1000, "-15.0", parentUuid="d1"),
            us_tax("t2", 3, TS_2024_01_15 + 3_600_000, "-3.0", JANUARY),
        ],
        calculator._AttachWithholding,
    ),
    "year from the comment": (
        [
            dividend("d1", 1, TS_2024_01_15),
            tax("t1", 2, TS_2024_01_15 + 1000, "-15.0", parentUuid="d1"),
            us_tax(
                "r1",
                3,
                TS_2024_01_15 + NEXT_YEAR_MS,
                "3.0",
                f"TY2024 US TAX recalculation for {PAPER} Income code:06",
            ),
        ],
        calculator._LaterYearRefund,
    ),
    "correction of a country": (
        [
            dividend("d1", 1, TS_2024_01_15),
            us_tax(
                "c1",
                2,
                TS_2024_01_15 + DAY_MS,
                "-2.0",
                "TY2024 US TAX recalculation for MSFT.NASDAQ Income code:06",
            ),
        ],
        calculator._BookAsCorrection,
    ),
    "no comment": (
        [dividend("d1", 1, TS_2024_01_15), tax("t1", 2, TS_2024_01_15 + DAY_MS, "-5.0")],
        calculator._Stop,
    ),
}


def _dividend_event(t: Transaction) -> DividendEvent:
    return DividendEvent(
        date=calculator._timestamp_date(t),
        symbol=t.symbol_id,
        account_id=t.account_id,
        gross_amount=t.sum,
        gross_amount_pln=t.sum * 4,
        tax_withheld=Decimal("0"),
        tax_withheld_pln=Decimal("0"),
        currency="USD",
        nbp_rate=Decimal("4.0"),
        comment=t.comment or "",
        country="US",
    )


def _ledger_and_last_row(tmp_path, rows: list[dict]) -> tuple[DividendLedger, Transaction]:
    """The ledger after every row but the last, booked the way calculate() books them, and the last row."""
    *before, last = parse_transactions(write_export(tmp_path, rows))
    ledger = DividendLedger()
    for t in before:
        if t.operation_type == "DIVIDEND":
            ledger.add_dividend(t, _dividend_event(t))
        else:
            book(t, link(t, ledger, CONTEXT), ledger, CONTEXT)
    return ledger, last


@pytest.mark.parametrize(("rows", "decision"), WAYS.values(), ids=WAYS.keys())
def test_link_decides_and_changes_nothing(tmp_path, rows, decision):
    ledger, row = _ledger_and_last_row(tmp_path, rows)
    before = asdict(ledger)

    assert isinstance(link(row, ledger, CONTEXT), decision)
    assert asdict(ledger) == before


@pytest.mark.parametrize("rows", [rows for rows, _ in WAYS.values()], ids=WAYS.keys())
def test_no_linking_function_changes_the_ledger(tmp_path, rows):
    ledger, row = _ledger_and_last_row(tmp_path, rows)
    booked, rate = calculator._timestamp_date(row), Decimal("4.0")
    earlier = calculator._earlier_dividends(row, PAPER, ledger)
    before = asdict(ledger)

    calculator._by_parent(row, booked, rate, ledger)
    calculator._by_booking_time(row, ledger, PAPER, max_delta_ms=120_000)
    calculator._by_comment(row, booked, rate, ledger, CONTEXT.country_of)
    calculator._by_paper(row, PAPER, booked, rate, ledger)
    calculator._by_payment_date(row, earlier)
    calculator._by_same_day(row, PAPER, booked, rate, ledger)
    calculator._by_stated_year(row, PAPER, booked.year - 1, booked, rate, earlier)

    assert asdict(ledger) == before


BOOKED = {name: rows for name, (rows, decision) in WAYS.items() if decision is not calculator._Stop}


@pytest.mark.parametrize("rows", BOOKED.values(), ids=BOOKED.keys())
def test_book_changes_the_ledger(tmp_path, rows):
    ledger, row = _ledger_and_last_row(tmp_path, rows)
    before = asdict(ledger)

    book(row, link(row, ledger, CONTEXT), ledger, CONTEXT)

    assert asdict(ledger) != before


def test_book_adds_the_tax_of_a_parent_row_to_its_dividend(tmp_path):
    ledger, row = _ledger_and_last_row(tmp_path, WAYS["parent dividend"][0])

    book(row, link(row, ledger, CONTEXT), ledger, CONTEXT)

    div = ledger.by_uuid["d1"]
    assert (div.tax_withheld, div.tax_withheld_pln) == (Decimal("15.0"), Decimal("60.00"))
    assert ledger.tax_rows["t1"] == (div, Decimal("4.0"), False)


def test_refund_goes_to_the_dividend_its_payment_date_names_not_the_latest(tmp_path):
    ledger, row = _ledger_and_last_row(tmp_path, WAYS["payment date from the comment"][0])
    january, february = ledger.by_uuid["d1"], ledger.by_uuid["d2"]

    decision = link(row, ledger, CONTEXT)
    book(row, decision, ledger, CONTEXT)

    assert decision == calculator._AttachRefund(january)
    assert (january.tax_withheld, february.tax_withheld) == (Decimal("10.0"), Decimal("15.0"))


def test_book_defers_a_row_booked_before_its_dividend(tmp_path):
    ledger, row = _ledger_and_last_row(tmp_path, WAYS["booking time, no dividend yet"][0])

    book(row, link(row, ledger, CONTEXT), ledger, CONTEXT)

    assert ledger.deferred == [row]
    assert row.uuid not in ledger.tax_rows


def test_book_raises_the_stop_link_decided(tmp_path):
    ledger, row = _ledger_and_last_row(tmp_path, WAYS["no comment"][0])
    decision = link(row, ledger, CONTEXT)

    with pytest.raises(CalculationStopped, match="links to no dividend and has no comment naming one"):
        book(row, decision, ledger, CONTEXT)


def test_calculate_links_every_tax_row_without_changing_the_ledger(tmp_path, monkeypatch):
    linked = []

    def checked_link(t, ledger, context):
        before = asdict(ledger)
        decision = link(t, ledger, context)
        assert asdict(ledger) == before
        linked.append(t.uuid)
        return decision

    monkeypatch.setattr(calculator, "link", checked_link)
    rows = WAYS["payment date from the comment"][0] + [
        dividend("d3", 6, TS_2024_01_15 + 60 * DAY_MS, MARCH),
        tax("t3", 7, TS_2024_01_15 + 60 * DAY_MS + 500, "-15.0", symbolId=PAPER),
        us_tax("t4", 8, TS_2024_01_15 + 60 * DAY_MS + 3_600_000, "-1.0", MARCH),
    ]
    path = write_export(tmp_path, rows, symbol_overrides={PAPER: "STOCK"})

    (report,) = calculator.calculate(path, rates=StubRates())[0]

    assert linked == ["t1", "t2", "r1", "t3", "t4"]
    assert [d.tax_withheld for d in report.dividend_events] == [
        Decimal("10.0"),
        Decimal("15.0"),
        Decimal("16.0"),
    ]


def test_row_booked_just_before_its_dividend_is_booked_on_it_after_the_pass(tmp_path, stable_nbp_rate):
    rows = [
        tax("t1", 1, TS_2024_01_15 - 1000, "-15.0", symbolId=PAPER),
        dividend("d1", 2, TS_2024_01_15),
    ]
    path = write_export(tmp_path, rows, symbol_overrides={PAPER: "STOCK"})

    (report,) = calculator.calculate(path, rates=stable_nbp_rate)[0]

    (div,) = report.dividend_events
    assert (div.tax_withheld, div.tax_withheld_pln) == (Decimal("15.0"), Decimal("60.00"))


def test_a_row_whose_parent_is_a_same_day_withholding_goes_to_that_dividend(tmp_path):
    day = 86_400_000
    comment = "10 shares ExD 2024-01-12 PD 2024-01-15 dividend AAPL.NASDAQ 100.00 USD"
    rows = [
        exante_row(uuid="div1", id=1, symbolId="AAPL.NASDAQ", sum="100.0"),
        exante_row(
            uuid="extra",
            id=2,
            timestamp=TS_2024_01_15 + day // 4,
            operationType="US TAX",
            sum="-15.0",
            comment=comment,
        ),
        exante_row(
            uuid="div2",
            id=3,
            timestamp=TS_2024_01_15 + 90 * day,
            valueDate="2024-04-14",
            symbolId="AAPL.NASDAQ",
            sum="100.0",
        ),
        exante_row(
            uuid="tax2",
            id=4,
            timestamp=TS_2024_01_15 + 90 * day,
            valueDate="2024-04-14",
            symbolId="AAPL.NASDAQ",
            operationType="TAX",
            sum="-15.0",
            parentUuid="div2",
        ),
        exante_row(
            uuid="refund",
            id=5,
            timestamp=TS_2024_01_15 + 100 * day,
            valueDate="2024-04-24",
            operationType="US TAX",
            sum="15.0",
            parentUuid="extra",
            comment=comment,
        ),
    ]
    path = write_export(tmp_path, rows, symbol_overrides={"AAPL.NASDAQ": "STOCK"})

    (report,) = calculator.calculate(path, rates=StubRates())[0]

    withheld = {d.date.isoformat(): d.tax_withheld for d in report.dividend_events}
    assert withheld == {"2024-01-15": Decimal("0.0"), "2024-04-14": Decimal("15.0")}
