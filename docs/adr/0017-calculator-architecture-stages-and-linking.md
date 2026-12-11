# ADR-0017: Architektura kalkulatora — etapy, wiązanie podatku jako decyzja, kursy z zewnątrz

**Status:** Accepted
**Date:** 2026-12-11
**Supersedes:** ADR-0012

## Context

ADR-0012 opisał `calculator.py` jako jedną pętlę `match` w `calculate()`
(274 linie), cztery słowniki dywidend zmieniane w trakcie wiązania
wierszy podatku i `_handle_tax_withheld` (159 linii, kilkanaście wyjść),
a klasę na słowniki odrzucił „na ten moment”, bo zmiana groziła regresją.
Kursy NBP siedziały w zmiennych modułu `nbp`, a zatrzymania były zwykłymi
`ValueError`/`RuntimeError`. Ten kształt utrudniał każdą następną zmianę
przy nietypowym wierszu brokera i był pierwszym zarzutem każdego
przeglądu kodu.

## Decision

- **Etapy `calculate()`:** wczytanie wejść → indeksy zleceń, splitów
  i akcji korporacyjnych → jeden przebieg zdarzeń w kolejności pliku →
  strażnicy → agregacja. Słowniki dywidend i migawki pozycji na koniec
  roku rosną w trakcie przebiegu, bo wiersz podatku widzi tylko dywidendy
  zaksięgowane przed nim (wiersz zaksięgowany chwilę przed dywidendą jest
  wiązany po przebiegu).
- **Wiązanie wiersza podatku:** `DividendLedger` trzyma dywidendy, ich
  indeksy, powiązane wiersze podatku, wiersze odroczone i zwroty
  z wcześniejszych lat. `link()` czyta ledger i zwraca decyzję, niczego
  nie zmieniając; `book()` ją stosuje i jest jedynym miejscem, w którym
  wiersz podatku zmienia dywidendę. Każdy sposób wiązania (rodzic, czas
  zaksięgowania, papier z komentarza, data wypłaty, dywidenda z tego
  dnia, rok z komentarza) to osobna funkcja.
- **Kursy NBP z zewnątrz:** `calculate()` wymaga obiektu kursów
  (`NbpRates` w CLI, obiekt o stałym kursie w testach); `nbp.py` nie ma
  stanu modułu; CLI zapisuje cache po obliczeniu i po zatrzymaniu.
- **Zatrzymania:** `CalculationStopped` (ADR-0016).
- **Złożoność:** ruff C901, najwyżej 10 dla każdej funkcji w `src/`.
  Wymusza to dzielenie funkcji, zanim urośnie tak, jak `calculate()`.
- **Sprawdzanie typów:** mypy w CI na `src/`.

## Considered alternatives

- **Zostawić kształt z ADR-0012** — skala danych się nie zmieniła, ale
  każdy przegląd kodu kierował uwagę na `_handle_tax_withheld`, a każda
  zmiana wiązania wymagała śledzenia czterech słowników zmienianych
  w kilkunastu miejscach.
- **Zbudować słowniki dywidend przed przebiegiem zdarzeń** — wiersz
  zaksięgowany przed swoją dywidendą znalazłby ją przez rodzica albo
  czas, więc zmieniłyby się wyniki.

## Empirical evidence

Po każdym kroku przebudowy raporty autora, przykład z `examples/` i każdy
eksport, który budują testy, dały te same zdarzenia, kwoty, kursy
i komunikaty zatrzymań co przed nią; losowe porównania starego i nowego
kodu na setkach tysięcy syntetycznych eksportów nie znalazły różnicy.

## Consequences

- Nowy sposób wiązania wiersza podatku to nowa funkcja `_by_*` i nowa
  gałąź decyzji w `book()`, nie kolejna gałąź w jednej dużej funkcji.
- Nowa `TaxCategory` wymaga gałęzi w przebiegu zdarzeń; `assert_never`
  i mypy pilnują, żeby żadnej nie pominąć.
