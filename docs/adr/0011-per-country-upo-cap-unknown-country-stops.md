# ADR-0011: Per-country UPO cap z tolerance 0.1pp; kraj bez wpisu zatrzymuje kalkulator

**Status:** Accepted; punkt „Tolerance 0.1pp” zastąpiony przez ADR-0015
**Date:** 2026-12-10
**Supersedes:** ADR-0004

## Context

Art. 30a ust. 9 ustawy o PIT pozwala odliczyć od polskiego podatku
zagraniczny WHT, ale "do wysokości podatku obliczonego od tych przychodów".
Implementacja tego "do wysokości" wymaga trzech decyzji:

1. **Granularność cap** — per-event (każda dywidenda osobno), per-country
   (suma podatku pobranego w USA limitowana do 15% sumy dochodów z USA), czy
   aggregate (suma WHT limitowana do 15% sumy wszystkich zagranicznych
   dywidend)?
2. **Tolerancja stawki** — gdy efektywna stawka WHT (oryg.) wynosi
   15.001% przez quantize (np. 100.00 USD div, WHT 15.001 USD), czy
   to jest "WHT pobrany na poziomie UPO" czy "WHT > UPO, cap apply'uje"?
3. **Stawki UPO dla nieznanych krajów** — fallback?

Dla (1) i (2) ustawa milczy. Osobna kwestia to sam limit: UPO 15% czy
krajowe 19% — patrz alternatywy.

ADR-0004 dawał krajowi bez stawki UPO domyślne 19%. W grudniu 2026 brak
wpisu zaczął zatrzymywać kalkulator; ten ADR zastępuje ADR-0004 i dopisuje
alternatywę limitu 19%.

## Decision

- **Per-country cap** — `dividends_by_country` w `YearReport` agreguje
  dywidendy per ISO country code, cap apply'owany per-country.
  Zaimplementowane w `calculator._aggregate_by_year`.
- **Tolerance 0.1pp** — gdy efektywna stawka WHT, liczona w każdej walucie
  osobno, ≤ UPO + 0.1 percentage points, traktujemy jako "WHT pobrany na
  poziomie UPO" i odliczamy pełen WHT. Powyżej tej tolerancji kraj dostaje
  limit: suma iloczynów stawki UPO i dochodu brutto w PLN jego dywidend,
  każdy zaokrąglony do grosza.
- **Kraj bez wpisu w `_COUNTRY_UPO_RATE` → `UnknownCountryError`** (ADR-0010).
  Kraj bez umowy dostaje wpis jawnie (stawka 19%), żeby brak wpisu nie
  oznaczał po cichu „brak umowy”.

Per-country UPO rates (`country._COUNTRY_UPO_RATE`):
- US: 15% (UPO PL-USA art. 11, Dz.U. 1976 nr 31 poz. 178)
- CA: 15% (UPO PL-Kanada art. 10, Dz.U. 2013 poz. 1371)
- SE: 15% (UPO PL-Szwecja art. 10)
- IE: 15% (UPO PL-Irlandia art. 10)
- DE: 15% (UPO PL-Niemcy art. 10)

## Considered alternatives

- **Per-event cap** — każda dywidenda osobno. Odrzucone: niezgodne z
  PitFx convention; groszowe różnice kursów między dywidendami dawałyby
  sztuczne nadwyżki ponad limit.
- **Limit 19% zamiast stawki UPO** — art. 30a ust. 9 pozwala odliczyć
  podatek zapłacony za granicą do wysokości podatku obliczonego stawką 19%;
  NSA w wyroku II FSK 1171/22 (28.02.2023) czyta ten przepis bez
  odwołania do umowy. Przy podatku pobranym powyżej stawki UPO (np. 25% w
  Kanadzie) daje to wyższe odliczenie. Odrzucone na razie: kalkulator
  trzyma się linii KIS i praktyki PitFx (limit = stawka UPO); README
  wymienia tę różnicę w znanych ograniczeniach.
- **Aggregate cap** — suma WHT limitowana do 15% × suma wszystkich
  dochodów. Odrzucone: zbyt liberalny, nie matches PitFx.
- **Tolerance 0.0pp** — strict 15% boundary. Odrzucone: quantize artifacts
  generują false positive cap apply (tax_to_deduct PLN różny od WHT
  o 1-2 grosze).
- **Tolerance 0.3pp (PitFx prawdopodobnie używa tego)** — Odrzucone:
  po zaokrągleniu do pełnych złotych różnica zerowa we wszystkich porównanych latach danych
  autora, więc 0.1pp też jest correct dla bieżących danych. 0.1pp daje
  mniejszy margines błędu dla future cases.

## Empirical evidence

- **Rozliczenia PitFx** — per-country breakdown w sekcjach G
- **Porównanie z PitFx na danych autora:** w jednym roku różnica 1 grosza
  w kwocie do odliczenia (zaokrąglenie), w pozostałych żadnej; zero po
  zaokrągleniu do pełnych złotych.

## Consequences

- Implementacja cap w `_aggregate_by_year` (calculator.py)
- Per-country `CountryDividend` dataclass w `models.py` z `tax_paid_pln`,
  `tax_due_pln`, `tax_to_deduct_pln`
- Report `dividends_by_country` w PIT-38 sekcji G — per-country breakdown
- Papier z nowego kraju (kraj z ISIN albo z giełdy) zatrzyma kalkulator,
  dopóki `_COUNTRY_UPO_RATE` i `COUNTRY_FULL_NAME` w `country.py` nie
  dostaną wpisu dla tego kraju.
