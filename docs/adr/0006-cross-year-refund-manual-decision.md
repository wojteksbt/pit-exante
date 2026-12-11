# ADR-0006: Cross-year refund wymaga manual decision

**Status:** Accepted; typ wyjątku (`raise ValueError`) zastąpiony przez ADR-0016
**Date:** 2026-04-26

## Context

US TAX recalculation może być wystawiony przez brokera w roku N+1 dla
dywidendy otrzymanej w roku N (np. refund WHT z marca 2024 dotyczy
dywidendy z grudnia 2023). Rok rozstrzyga art. 45 ust. 3a ustawy o PIT:
podatnik, który otrzymał zwrot kwot wcześniej odliczonych od podatku,
dolicza je w zeznaniu za rok otrzymania zwrotu. Zeznania za rok dywidendy
się nie koryguje (NSA II FSK 2417/16, ADR-0014).

Dwa sposoby ujęcia zwrotu w kalkulatorze:

- **(A) Korekta PIT roku N** — zmniejsz `tax_paid` w PIT-N, korekta
  + ewentualny czynny żal jeśli PIT-N już złożony. Sprzeczne z art. 45
  ust. 3a i wyrokiem NSA.
- **(B) Negatywny WHT w roku N+1** — zaksięguj jako negatywny WHT
  w PIT-(N+1) bez ruszania PIT-N. Właściwy rok, ale nie kwota: ujemny WHT
  liczy się po kursie i z limitem UPO roku N+1, a przepis każe doliczyć
  kwotę odliczoną w roku N.

## Decision

**Kalkulator nie dolicza zwrotu automatycznie — `raise ValueError`
z regułą z art. 45 ust. 3a i wskazówką, co zrobić ręcznie.**
Zaimplementowane w `calculator.py` na każdej ścieżce, która wiąże zwrot
z dywidendą.

Do czasu implementacji użytkownik usuwa zwrot z `data/transactions.json`
(zeznanie za rok N zostaje bez zmian) i dolicza odliczoną część zwrotu
w zeznaniu za rok N+1 ręcznie, w razie wątpliwości z doradcą podatkowym.

## Considered alternatives

- **Default = (A)** — automatic korekta poprzedniego roku. Odrzucone:
  sprzeczne z art. 45 ust. 3a; do tego użytkownik mógł już złożyć PIT-N.
- **Default = (B)** — automatic negative WHT w bieżącym roku.
  Odrzucone: kwota według kursu i limitu UPO roku N+1 zamiast kwoty
  odliczonej w roku N.
- **Per-period parsing z komentarza Exante** — gdy w comment jest
  "for tax period 2024-Q4", automatycznie księguj do roku z period.
  Odrzucone: rok z okresu to rok dywidendy, a art. 45 ust. 3a każe ująć
  zwrot w roku jego otrzymania.

## Empirical evidence

- **W danych autora nie ma zwrotu powiązanego z dywidendą z poprzedniego
  roku** — guard jest forward-defensive. Jest za to przeliczenie podatku
  za poprzedni rok bez powiązanej dywidendy, zaksięgowane w kolejnym roku;
  ten guard go nie obejmuje
- **Rozliczenia PitFx** — żaden case cross-year refund w porównanych
  latach
- Kiedy pojawi się pierwszy refund cross-year, format komentarza będzie
  zbadany i ADR potencjalnie superseded

## Consequences

- ADR-0002 (fail-fast policy) konkretizowany dla tego case'u
- Test `tests/test_calculator_failfast.py::TestRefundCrossYear` covers
  scenariusz
- Gdy pojawi się rzeczywisty refund cross-year, użytkownik musi usunąć
  go z `transactions.json` i doliczyć ręcznie w zeznaniu za rok zwrotu,
  dopóki kalkulator nie liczy doliczenia (także względem limitu UPO
  w poz. 46 PIT-38, od 2025 poz. 48)
- Doliczenie zwrotu w roku jego otrzymania można zautomatyzować w future
  ADR (i superseduje 0006)

## Dopisek 2026-12-11

Zatrzymanie jest zawężone do zwrotu, który sięga odliczonej części
podatku. Kalkulator odlicza podatek zapłacony za granicą tylko do limitu
z UPO (ADR-0011), więc zwrot podatku pobranego ponad ten limit nie zwraca
niczego, co odliczono, i art. 45 ust. 3a nie każe go doliczać (KIS
0114-KDIP3-1.4011.797.2025.1.EC). Zwrot, który razem z innymi zwrotami za
ten sam rok i kraj mieści się w nieodliczonej części podatku tego kraju
w roku dywidendy, nie zmienia podatku; raport roku zwrotu wymienia go
w osobnej linii. Zwrot, który ją przekracza, zatrzymuje kalkulator
z regułą art. 45 ust. 3a. Żadne źródło nie wskazuje rubryki PIT-38 na to
doliczenie; komunikat podaje sposoby spotykane dotąd: PIT-36 za rok zwrotu
(Izba Skarbowa w Warszawie, IPPB2/415-1047/08-6/MG, przy dywidendzie
rozliczonej w PIT-36), pomniejszenie podatku zapłaconego za granicą
w części G PIT-38 za rok zwrotu (poz. 46, od 2025 poz. 48; przez analogię
do KIS 0113-KDIPT2-3.4011.550.2026.2.SJ) albo interpretację indywidualną.
