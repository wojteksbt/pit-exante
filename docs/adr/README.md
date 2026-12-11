# Architecture Decision Records

Lightweight ADRs for non-obvious decisions in pit-exante. Each ADR captures:
*why* a decision was made, *what* alternatives were considered, and what
empirical evidence supports it.

The Polish PIT regulations are often ambiguous (art. 30a, art. 11a etc.
have multiple defensible interpretations). When code makes a judgement call
that diverges from a literal reading of the law — or, conversely, that
follows the law over an obvious-but-wrong heuristic — we write an ADR.

## Format

```markdown
# ADR-NNNN: <title>

**Status:** Accepted | Superseded by ADR-NNNN
**Date:** YYYY-MM-DD

## Context
<the problem, the relevant Polish PIT articles, why a default isn't obvious>

## Decision
<what we chose>

## Considered alternatives
<what else we looked at, why we didn't pick it>

## Empirical evidence
<PitFx PDFs, NSA judgments, KIS interpretations, real-world data>

## Consequences
<what this means for code, for users, for future tax years>
```

ADRs are append-only. To change a decision, write a new ADR that supersedes
the old one (mark the old one's Status as `Superseded by ADR-NNNN`).
Factual corrections — a wrong citation, date or reference — are made in
place.

## Index

- [ADR-0001 — PitFx jako empirical reference](0001-pitfx-empirical-reference.md)
- [ADR-0002 — Fail-fast > silent warning dla anomalii podatkowych](0002-fail-fast-tax-anomalies.md)
- [ADR-0003 — Year boundary: timestamp dla DIV/TAX](0003-year-boundary-timestamp.md)
- [ADR-0004 — Per-country UPO cap z tolerance 0.1pp](0004-per-country-upo-cap.md)
- [ADR-0005 — Cost=0 dla fractional cash z reverse split](0005-fractional-cash-cost-zero.md)
- [ADR-0006 — Cross-year refund wymaga manual decision](0006-cross-year-refund-manual-decision.md)
- [ADR-0007 — NBP API jako autorytet (drop kalendarz świąt)](0007-nbp-api-authority.md)
- [ADR-0008 — Architektura calculator.py (match/case + indeksy + helpers)](0008-calculator-architecture.md)
- [ADR-0009 — REIMBURSEMENT → PIT-36 inne źródła (art. 20)](0009-reimbursement-other-sources.md)
- [ADR-0010 — Fail-fast: pełna lista strażników, wyjątek dla krótkiej sprzedaży](0010-fail-fast-full-guard-list.md) (zastępuje ADR-0002)
- [ADR-0011 — Per-country UPO cap; kraj bez wpisu zatrzymuje kalkulator](0011-per-country-upo-cap-unknown-country-stops.md) (zastępuje ADR-0004)
- [ADR-0012 — Architektura calculator.py po grudniowych zmianach](0012-calculator-architecture-december.md) (zastępuje ADR-0008)
- [ADR-0013 — Korekta podatku za inny rok podatkowy: rok wybierany jawnie](0013-recalculation-of-another-tax-year.md)
- [ADR-0014 — Kurs NBP zwrotu podatku u źródła: kurs zwracanego podatku](0014-refund-rate-of-the-tax-returned.md)
- [ADR-0015 — Pełne odliczenie podatku u źródła tylko, gdy każda dywidenda mieści się w stawce UPO](0015-treaty-rate-checked-per-dividend.md) (zastępuje punkt o tolerancji z ADR-0011)
- [ADR-0016 — Każde zatrzymanie to `CalculationStopped`](0016-one-exception-for-every-stop.md) (zastępuje typy wyjątków z ADR-0010 i ADR-0006)
- [ADR-0017 — Architektura kalkulatora: etapy, wiązanie podatku jako decyzja, kursy z zewnątrz](0017-calculator-architecture-stages-and-linking.md) (zastępuje ADR-0012)
