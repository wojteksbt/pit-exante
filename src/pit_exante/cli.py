from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import nbp
from .calculator import calculate
from .models import UnknownInstrumentError, full_zloty
from .report import write_reports

# The types the calculator's stops are raised as. A bug raising one of them loses its traceback too,
# hence --traceback.
_STOPS = (ValueError, RuntimeError, UnknownInstrumentError, OSError)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="PIT Exante — Polish tax calculator for Exante broker transactions",
    )
    parser.add_argument(
        "--transactions",
        default="data/transactions.json",
        help="Path to transactions JSON file (default: data/transactions.json)",
    )
    parser.add_argument(
        "--symbols",
        help="Instrument metadata JSON (default: symbols.json next to the transactions file)",
    )
    parser.add_argument(
        "--overrides",
        help="Manual symbolType overrides JSON (default: symbol_overrides.json next to the transactions file)",
    )
    parser.add_argument(
        "--tax-years",
        help="Tax year chosen for tax corrections of another year, by uuid (default: tax_years.json next to the transactions file)",
    )
    parser.add_argument(
        "--nbp-cache",
        help="NBP rate cache, read and updated (default: nbp_cache.json next to the transactions file)",
    )
    parser.add_argument(
        "--output",
        default="output",
        help="Output directory for reports (default: output)",
    )
    parser.add_argument(
        "--year",
        type=int,
        help="Generate report for a specific year only",
    )
    parser.add_argument(
        "--traceback",
        action="store_true",
        help="When the calculator stops, show the Python traceback instead of the message alone",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _build_parser().parse_args(argv)

    transactions_path = Path(args.transactions)
    if not transactions_path.exists():
        print(f"Error: transactions file not found: {transactions_path}", file=sys.stderr)
        sys.exit(1)

    data_dir = transactions_path.parent
    nbp.use_cache(Path(args.nbp_cache) if args.nbp_cache else data_dir / "nbp_cache.json")

    print(f"Loading transactions from {transactions_path}...")
    try:
        reports, positions = calculate(
            transactions_path,
            symbols_path=Path(args.symbols) if args.symbols else None,
            overrides_path=Path(args.overrides) if args.overrides else None,
            tax_years_path=Path(args.tax_years) if args.tax_years else None,
        )
    except _STOPS as e:
        if args.traceback:
            raise
        print(f"\nStopped, no report written:\n{e}", file=sys.stderr)
        print("Run again with --traceback to see where in the code it stopped.", file=sys.stderr)
        sys.exit(1)

    all_reports = reports
    if args.year:
        reports = [r for r in reports if r.year == args.year]
        if not reports:
            print(f"No data for year {args.year}", file=sys.stderr)
            sys.exit(1)

    print(f"\nGenerated reports for {len(reports)} year(s):")
    for report in reports:
        print(f"\n  Year {report.year}:")
        print(f"    PIT-38 income:     {report.pit38_income:>12,.2f} PLN")
        print(f"    PIT-38 cost:       {report.pit38_cost:>12,.2f} PLN")
        print(f"    PIT-38 profit:     {report.pit38_profit_loss:>12,.2f} PLN")
        print(f"    PIT-38 tax (19%):  {report.pit38_tax:>12,.2f} PLN")
        print(f"    Dividends gross:   {report.dividends_income_pln:>12,.2f} PLN")
        print(f"    Div tax withheld:  {report.dividends_tax_paid_pln:>12,.2f} PLN")
        to_pay = report.dividends_tax_to_pay_pln
        print(f"    Div tax to pay:    {full_zloty(to_pay):>12,.2f} PLN (exactly {to_pay:,.2f})")
        for short in report.stock_short_sales:
            print(
                f"    WARNING: stock short sale {short.symbol} {short.quantity} on {short.date} (see report)"
            )

    written = write_reports(reports, args.output, all_reports=all_reports)
    print(f"\nWritten {len(written)} files to {args.output}/:")
    for p in written:
        print(f"  {p}")

    if positions:
        print(f"\nOpen positions ({len(positions)} instruments):")
        for (account_id, symbol), lots in sorted(positions.items()):
            total_qty = sum(lot.quantity for lot in lots)
            if total_qty > 0:
                print(f"  {symbol:<16} {account_id:<16} qty={total_qty}")
    shorts = all_reports[-1].open_short_positions if all_reports else {}
    if shorts:
        print(f"\nOpen short positions ({len(shorts)} instruments):")
        for (account_id, symbol), lots in sorted(shorts.items()):
            print(f"  {symbol:<16} {account_id:<16} qty=-{sum(lot.quantity for lot in lots)}")


if __name__ == "__main__":
    main()
