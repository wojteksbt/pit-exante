# ADR-0003: Year boundary — timestamp dla DIV/TAX, data wykonania dla SELL/BUY

**Status:** Accepted
**Date:** 2026-04-26

## Context

Każda transakcja Exante ma trzy pola dat:

- `timestamp` — moment zapisania w systemie (execution recording)
- `valueDate` — data rozliczenia gotówkowego (dla akcji USA T+1 od 28.05.2024, wcześniej T+2)
- COMMISSION `valueDate` — execution date (T+0)

Polski PIT wymaga przypisania transakcji do roku podatkowego i znalezienia
kursu NBP "z dnia poprzedzającego transakcję". Pytanie: która z trzech
dat jest "datą transakcji"?

Art. 11a ust. 1-2 ustawy o PIT mówi o "ostatnim dniu roboczym poprzedzającym
dzień uzyskania przychodu/poniesienia kosztu". Dla dywidend KIS interpretacje
są niejednoznaczne: niektóre mówią o dniu wypłaty (valueDate), inne o dniu
postawienia do dyspozycji (timestamp).

## Decision

Status quo (już zaimplementowane przed ADR):

- **DIVIDEND, TAX, US TAX** → `_timestamp_date(t)` (timestamp w strefie Europe/Warsaw, CET albo CEST)
- **TRADE (sell, buy)** → data wykonania zlecenia, czyli valueDate wiersza
  COMMISSION tego zlecenia (T+0); zlecenie bez prowizji → valueDate
  transakcji (data rozliczenia)
- **STOCK SPLIT, CORPORATE ACTION** → `_effective_date()` (valueDate jeśli set,
  inaczej timestamp)

Ta konwencja jest *świadomym wyborem* zgodnym z PitFx, nie default'em
inherytowanym z parsera.

## Considered alternatives

- **Wszystko valueDate** — najbardziej "literal" reading art. 11a
  (data otrzymania środków). Odrzucone: dywidenda z timestampem z
  końca grudnia i valueDate z początku stycznia została w rozliczeniu
  PitFx zaksięgowana w roku timestampu. Switching to valueDate
  spowodowałby niezgodność z PitFx.
- **Wszystko timestamp** — data zapisu dla wszystkiego. Dla TRADE daje
  zwykle ten sam dzień, ale to czas zapisu w systemie; dzień wykonania
  Exante podaje jawnie (valueDate wiersza prowizji) i ten został wybrany.
- **Per-transaction-type configuration** — pozwolić użytkownikowi
  konfigurować. Over-engineering.

## Empirical evidence

- **Rozliczenie PitFx** — dywidenda z timestampem z ostatnich dni
  grudnia i valueDate z początku stycznia, zaksięgowana w sekcji G za rok
  timestampu. Test empiryczny — przełączyliśmy do valueDate i nasz wynik
  rozjechał się z PitFx o tę dywidendę (przeszła do następnego roku).
- **Rozliczenia PitFx** — wszystkie inwoke timestamp dla DIV/TAX
  i dzień wykonania dla TRADE. Nasza implementacja matches wszystkie porównane lata.

## Consequences

- Komentarz w `calculator.py:_timestamp_date` referuje ten case jako
  empirical anchor
- Użytkownik z transakcjami stycznia/grudnia powinien mieć świadomość
  że timestamp/valueDate mogą rozjeżdżać się o dni i kalkulator
  preferuje timestamp dla dywidend
- Jeśli kiedyś PitFx zmieni konwencję (lub KIS wyda interpretację
  general'ną dla valueDate), ADR będzie superseded i komentarz w kodzie
  zaktualizowany

## Related

- ADR-0001: PitFx jako empirical reference (meta-policy uzasadniający tę decyzję)
