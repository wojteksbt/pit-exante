# ADR-0015: Pełne odliczenie podatku u źródła tylko, gdy każda dywidenda mieści się w stawce UPO

**Status:** Accepted
**Date:** 2026-12-11
**Supersedes:** ADR-0011, punkt „Tolerance 0.1pp”

## Context

ADR-0011 odlicza cały podatek pobrany u źródła z kraju bez limitu UPO
w PLN, gdy efektywna stawka podatku, liczona osobno w każdej walucie,
nie przekracza stawki UPO o więcej niż 0,1 pp. Limit w PLN przycinałby
wtedy tylko zaokrąglenia i różnice kursów NBP między dywidendą a jej
późniejszymi wierszami podatku.

Stawka liczona dla sumy waluty uśrednia jednak dywidendy: podatek pobrany
ponad stawkę UPO od jednej dywidendy chowa się za niższym podatkiem od
innej. Gdy obie mają różne kursy NBP, odliczenie w PLN przekracza limit
kraju (stawka UPO × dochód brutto w PLN) o więcej niż zaokrąglenie: dwie
dywidendy po 100 USD z podatkiem 10 i 20 USD, po kursach 3,0 i 5,0, dają
odliczenie 130 zł przy limicie 120 zł.

## Decision

Cały podatek kraju jest odliczany bez limitu w PLN tylko wtedy, gdy:

- podatek od każdej dywidendy nie przekracza stawki UPO o więcej niż
  0,1 pp albo przekracza ją o mniej niż cent (broker zaokrągla podatek
  od małych dywidend w górę do centa),
- a stawka dla sumy każdej waluty, łącznie z korektami podatku bez
  dywidendy, mieści się w stawce UPO + 0,1 pp, jak w ADR-0011.

W pozostałych przypadkach kraj dostaje limit ADR-0011: sumę stawki UPO ×
dochód brutto w PLN jego dywidend.

## Considered alternatives

- **Średnia w walucie (ADR-0011)** — zostawia przypadek opisany wyżej.
- **Limit w PLN zawsze** — także w latach, w których każda dywidenda jest
  pobrana po stawce UPO, przycinałby odliczenie o zaokrąglenia i różnice
  kursów NBP między dywidendą a jej późniejszymi wierszami podatku, czyli
  o to, czego tolerancja ADR-0011 miała nie przycinać.
- **Bez wyjątku dla zaokrąglenia do centa** — mała dywidenda (np. 0,13 USD
  z podatkiem 0,02 USD, czyli 15,4%) wyłączałaby pełne odliczenie dla
  całego kraju z powodu jednego centa.

## Empirical evidence

Na danych autora każda dywidenda ponad stawką UPO + 0,1 pp mieści się
w zaokrągleniu do centa, więc żaden rok nie zmienia wyniku.

## Consequences

- `country.is_below_upo_threshold` sprawdza każdą dywidendę i sumę każdej
  waluty.
- Kraj z dywidendą pobraną ponad stawkę UPO trafia do limitu w PLN także
  wtedy, gdy inna dywidenda w tej samej walucie była pobrana poniżej.
