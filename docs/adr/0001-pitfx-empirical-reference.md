# ADR-0001: PitFx jako empirical reference

**Status:** Accepted
**Date:** 2026-04-26

## Context

Polskie regulacje PIT dla zagranicznych dywidend i transakcji kapitałowych
(art. 30a, art. 30b, art. 11a) są często niejednoznaczne. Konkretne pytania
gdzie ustawa milczy lub interpretacje są rozbieżne:

- Czy DIV/TAX rozliczamy po dacie timestamp (execution) czy valueDate (payment)?
- Jaki kurs NBP użyć dla refundu cross-date — z dnia refundu czy z dnia
  oryginalnej dywidendy?
- Czy cap WHT z UPO (art. 30a ust. 9) liczyć per-event, per-country,
  czy aggregate?
- Jak rozliczać fractional cash z reverse splitu — koszt 0 czy proporcjonalny?

Dla każdego z tych pytań egzegeza ustawy daje 2-3 sensownych interpretacji.
Bez empirycznego punktu odniesienia, kalkulator drift'uje wraz z
interpretacjami i każdy reviewer dostaje inne wyniki.

## Decision

**PitFx (firma rozliczająca Exante) jest empirycznym referencyjnym punktem**
dla niejednoznacznych konwencji rozliczeniowych. Gdy interpretacja ustawy i
PitFx convention się rozjeżdżają, default = PitFx (chyba że PitFx ewidentnie
narusza ustawę — wtedy ADR z uzasadnieniem).

Roczne rozliczenia PitFx służą jako
"oracle" — porównujemy nasze sumy z ich sumami; różnica > 1 grosz
po ceil do PLN = bug do zbadania.

## Considered alternatives

- **Pure egzegeza ustawy** — wybierana interpretacja literalna art. X.
  Odrzucone: każda interpretacja jest defensible, więc nie ma jednego
  "literalnego" wyniku, a każda ma inne sumy.
- **NSA + KIS jako reference** — wyroki sądowe jako ground truth.
  Problem: dla większości punktów nie ma wyroków bezpośrednio na temat;
  KIS interpretacje są często sprzeczne między sobą.
- **Inna firma rozliczeniowa** — np. inny biegły lub bot. Odrzucone:
  PitFx policzył te same lata na tych samych danych, więc sumy da się
  porównać 1:1.

## Empirical evidence

Rozliczenia PitFx za cztery lata (PDF-y autora, poza repozytorium), w tym:

- zyski kapitałowe per zdarzenie, z reverse splitem z wypłatą ułamka
  akcji, i dywidendy z podziałem na kraje;
- dywidenda zaksięgowana pod koniec grudnia, wypłacona w styczniu,
  rozliczona w PIT za rok zaksięgowania (ADR-0003).

Największa różnica: 1 grosz w kwocie podatku do odliczenia w jednym roku
(zaokrąglenie), po zaokrągleniu do pełnych złotych zero.

## Consequences

- Pojedyncze ADR-y (0003, 0004, 0005) odwołują się do PitFx PDFs jako
  empirical anchor zamiast do ustawy.
- Gdy w przyszłości pojawi się PitFx PDF dla nowego roku z rozbieżnością
  > 1 PLN, traktujemy to jako bug do zbadania w kalkulatorze (nie jako
  PitFx error).
