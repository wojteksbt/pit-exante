# ADR-0016: Każde zatrzymanie to `CalculationStopped`

**Status:** Accepted
**Date:** 2026-12-11
**Supersedes:** ADR-0010, pierwszy akapit „Decision” (typy wyjątków); w ADR-0006 typ wyjątku (`raise ValueError`)

## Context

ADR-0010 zatrzymuje kalkulator wyjątkiem z czytelnym następnym krokiem, ale
jako typy podaje `ValueError` (albo podklasę), `KeyError` dla instrumentu bez
metadanych oraz `RuntimeError` i `HTTPError` dla kursu NBP. CLI pokazuje
zatrzymanie bez śladu stosu, więc musiało łapać te ogólne typy — a wtedy
błąd programu tego samego typu wyglądał jak zatrzymanie, a testy rozpoznawały
zatrzymanie po treści komunikatu.

## Decision

Każde zatrzymanie — dane, których kalkulator nie umie zaksięgować, plik,
którego nie da się odczytać, kurs NBP, którego nie da się ustalić — to
`CalculationStopped` (`models.py`) albo jego podklasa (`UnknownCountryError`,
`UnknownCurrencyError`, `UnknownInstrumentError`, `UnknownOperationTypeError`,
`UnknownTypeError`). CLI łapie tylko ją i błędy plików (`OSError`); każdy
inny wyjątek, także `ValueError`, pokazuje ślad stosu. Testy pilnują, że
`src/` nie rzuca wbudowanych wyjątków poza błędami plików
i `AssertionError` (niezmiennik), że każda klasa wyjątku w `src/`
dziedziczy po `CalculationStopped`, a testy zatrzymań sprawdzają tę klasę.

## Considered alternatives

- **Dziedziczenie po `ValueError`** — istniejące testy przechodziłyby bez
  zmian, ale zatrzymanie wciąż rzucone jako goły `ValueError` też by je
  przechodziło, a CLI pokazałoby je ze śladem stosu.
- **Podklasy „wymaga decyzji” i „niespójne dane”** — nic ich dziś nie
  odróżnia: CLI pokazuje każde zatrzymanie tak samo.

## Empirical evidence

Na danych autora, na przykładzie z `examples/` i na każdym eksporcie, który
budują testy, kalkulator daje po zmianie te same zdarzenia i te same
komunikaty zatrzymań co przed nią.

## Consequences

- `UnknownInstrumentError` przestaje być `KeyError`.
- Błąd programu rzucający `ValueError` albo `RuntimeError` pokazuje ślad
  stosu zamiast wyglądać jak zatrzymanie.
