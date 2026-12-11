# ADR-0013: Korekta podatku za inny rok podatkowy — rok wybierany jawnie

**Status:** Accepted
**Date:** 2026-12-10
**Related:** ADR-0006 (zwrot powiązany z dywidendą z poprzedniego roku), ADR-0010 (fail-fast)

## Context

Exante księguje przeliczenia podatku u źródła także bez powiązanej
dywidendy, z komentarzem w rodzaju „TY2023 US TAX recalculation”. Taki
wiersz trafiał jako przeliczenie całego roku
(`US_TAX_RECALC`) do roku zaksięgowania, bez żadnego sygnału, także wtedy,
gdy komentarz wskazuje wcześniejszy rok podatkowy. Strażnik z ADR-0006
obejmuje tylko zwrot powiązany z konkretną dywidendą, więc tej ścieżki nie
widział. Dla zwrotu rok rozstrzyga art. 45 ust. 3a: rok otrzymania, bez
korekty zeznania za rok, którego podatek dotyczy (ADR-0006, ADR-0014). Dla
dodatkowego pobrania przepis roku nie wskazuje.

## Decision

Gdy komentarz przeliczenia wskazuje rok podatkowy (`TYrrrr`) albo datę
wypłaty (`PD rrrr-mm-dd`) z roku innego niż rok zaksięgowania, kalkulator
zatrzymuje się, dopóki `tax_years.json` obok pliku transakcji (albo
`--tax-years`) nie poda roku dla `uuid` tego wiersza:

- rok z komentarza — zdarzenie trafia do tego roku z datą 31.12 i kursem
  NBP z dnia zaksięgowania; zeznanie za ten rok wymaga korekty;
- rok zaksięgowania — zdarzenie zostaje tam, gdzie je zaksięgowano.

Inny rok też zatrzymuje kalkulator. Przeliczenie roku zaksięgowania nie
wymaga decyzji.

## Considered alternatives

- **Zawsze rok zaksięgowania (B)** — dotychczasowe zachowanie. Odrzucone:
  dla zwrotu zgodne z art. 45 ust. 3a, ale dla dodatkowego pobrania
  przepis roku nie wskazuje, a kalkulator nie odróżniał tych przypadków
  i decydował po cichu.
- **Zawsze rok z komentarza (A)** — wymusza korektę złożonego zeznania
  nawet przy kwotach rzędu groszy, a dla zwrotu jest sprzeczne z art. 45
  ust. 3a. Odrzucone.
- **Próg kwotowy** — A poniżej progu, B powyżej. Odrzucone: przepisy nie
  przewidują progu.

## Empirical evidence

- W danych autora jest jedno takie przeliczenie: zwrot kilku centów za
  poprzedni rok, zaksięgowany w kolejnym. Złożone zeznania ujmują go w roku
  zaksięgowania, tak jak rozliczenie PitFx; przypisanie do roku podatkowego
  zmieniłoby podatek do zapłaty o grosze. Zapisany rok to rok zaksięgowania.

## Consequences

- Kolejne przeliczenie za inny rok zatrzyma kalkulator z komunikatem, który
  podaje oba lata i plik do uzupełnienia.
- `tests/test_calculator_failfast.py::TestRecalculationOfAnotherTaxYear`
  pokrywa zatrzymanie i oba wybory.
