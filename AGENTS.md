# AGENTS.md

Setup, tests and the pre-commit hook: `README.md`. Decision records and how they change: `docs/adr/README.md`.

## Real data stays out of the repository

The broker data, the reports produced from it and the tests built on it live in the git-ignored directories `data/`, `output/` and `prywatne/`. Nothing from them goes into a tracked file or a commit message: no amount in any format, date, quantity, ticker, ISIN, transaction ID, broker comment or NBP rate of a real transaction day.

- A test that reproduces a case found in the real data goes to `prywatne/tests/`; the public test for the same fix uses invented values.
- In `tests/`, `examples/` and `docs/`, amounts, transaction dates and broker comments are invented, and tickers are invented or well-known ones such as `AAPL.NASDAQ`.

## Commit messages

In English; say what changed and why. No trailers, no names of the tools or AI setup used to make the change, no work-item or card codes, no dates of reviews or audits, and no "the owner decided" — give the reason itself.
