# ADR-0014: Kurs NBP zwrotu podatku u źródła — kurs zwracanego podatku

**Status:** Accepted
**Date:** 2026-12-11
**Related:** ADR-0006 (zwrot powiązany z dywidendą z poprzedniego roku), ADR-0013 (przeliczenie podatku za inny rok podatkowy)

## Context

Exante zwraca część podatku pobranego u źródła wierszem `TAX` albo
`US TAX` z dodatnią kwotą, zaksięgowanym często kilka dni po dywidendzie.
Kalkulator wiąże taki zwrot z dywidendą przez wiersz-rodzica (`parentUuid`
wskazujący dywidendę albo wiersz podatku), przez komentarz wskazujący
papier albo przez czas zaksięgowania. Zwrot powiązany przez rodzica był
przeliczany po kursie NBP z dnia zwrotu, a zwrot powiązany komentarzem —
po kursie z dnia dywidendy, więc ten sam zwrot dawał różne złotówki
zależnie od tego, jak broker go powiązał.

## Decision

Podatek zapłacony za granicą przelicza się po średnim kursie NBP
z ostatniego dnia roboczego przed dniem jego zapłaty (art. 11a ust. 3
ustawy o PIT), a zwrot zmniejsza tę zapłatę, więc zwrot przeliczany jest
po kursie zwracanego podatku:

- zwrot wskazujący dywidendę albo powiązany z nią komentarzem bierze kurs
  dywidendy, bo podatek u źródła jest pobierany przy jej wypłacie;
- zwrot wskazujący wiersz podatku bierze kurs tego wiersza;
- cofnięcie zwrotu bierze kurs cofanego zwrotu;
- dodatkowe pobranie podatku jest zapłatą w dniu zaksięgowania i bierze
  kurs sprzed tego dnia.

Przeliczenie podatku bez powiązanej dywidendy (ADR-0013) zostaje po kursie
z dnia zaksięgowania: to przybliżenie, bo z takiego wiersza nie da się
ustalić dnia pierwotnego pobrania.

Rok rozstrzyga art. 45 ust. 3a: zwrot otrzymany w kolejnym roku dolicza się
w zeznaniu za rok zwrotu kwotami poprzednio odliczonymi, czyli w złotych po
pierwotnym kursie; zeznania za rok dywidendy się nie koryguje. Korekta
podnosząca podatek nie jest zwrotem i art. 45 ust. 3a jej nie obejmuje.
Kalkulator odlicza podatek zapłacony za granicą tylko do limitu z UPO,
więc zwrot podatku pobranego ponad ten limit i nieodliczonego nie zmienia
podatku: raport roku zwrotu wymienia go w osobnej linii. Zwrot, który
sięga odliczonej części, zatrzymuje kalkulator, bo żadne źródło nie
wskazuje rubryki PIT-38 na doliczenie (ADR-0006, dopisek 2026-12-11).
Zwrot, którego komentarz wskazuje rok podatkowy albo datę wypłaty bez
pasującej dywidendy, porównuje się z nieodliczoną częścią po najwyższym
kursie dywidend papieru z tego roku; takiego zwrotu nie dopasowuje się po
czasie zaksięgowania do dywidendy z roku otrzymania. Gdy na rachunku są
wcześniejsze dywidendy papieru, ale żadnej z roku wskazanego w komentarzu,
zwrot zatrzymuje kalkulator.
Zwrot bez wcześniejszej dywidendy papieru na rachunku, w tym przeliczenie
bez wskazanego papieru, idzie drogą ADR-0013: trafia do roku z
`tax_years.json` jako ujemny podatek zapłacony za granicą, bez podziału na
część odliczoną i nieodliczoną.

## Considered alternatives

- **Kurs z dnia zwrotu** — dotychczasowe zachowanie ścieżki przez rodzica.
  Odrzucone: dodaje różnicę kursową między dniem pobrania a dniem zwrotu,
  której art. 11a ust. 3 nie przewiduje, i daje inny wynik niż ten sam
  zwrot powiązany komentarzem.

## Empirical evidence

- Interpretacja indywidualna KIS 0113-KDIPT2-3.4011.763.2023.1.IR
  (15.12.2023) o dywidendach zagranicznych w PIT-38: podatek zapłacony za
  granicą przelicza się na złote według art. 11a ust. 3, po kursie
  z ostatniego dnia roboczego poprzedzającego dzień zapłaty tego podatku.
- Wyrok NSA II FSK 2417/16 (18.09.2018): zwrotu podatku zapłaconego za
  granicą, otrzymanego w kolejnym roku, nie uwzględnia się w zeznaniu za rok
  zapłaty; podatnik dolicza go w zeznaniu za rok zwrotu (art. 45 ust. 3a).
- Interpretacja indywidualna KIS 0113-KDIPT2-3.4011.550.2026.2.SJ
  (9.09.2026) stosuje ten wyrok i art. 45 ust. 3a do zwrotu podatku od
  wynagrodzenia z Holandii; dywidend nie dotyczy, ale przepis jest ogólny.
- Interpretacja indywidualna KIS 0114-KDIP3-1.4011.797.2025.1.EC
  (19.11.2025) o dywidendach szwajcarskich: w roku dywidendy odlicza się
  podatek tylko do stawki z umowy, więc zwrot podatku pobranego ponad nią
  nie podlega doliczeniu.
- Interpretacja indywidualna Izby Skarbowej w Warszawie
  IPPB2/415-1047/08-6/MG (31.10.2008): zwrot podatku szwajcarskiego od
  dywidendy rozliczonej w PIT-36 dolicza się w PIT-36 za rok zwrotu.
- W danych autora jeden zwrot wskazuje wiersz podatku zaksięgowany innego
  dnia; zmiana kursu nie rusza podatku do zapłaty.

## Consequences

- Raport roku z takim zwrotem pokazuje inny podatek pobrany u źródła;
  podatek do odliczenia zmienia się tylko wtedy, gdy pobrany podatek jest
  poniżej limitu z UPO.
- `tests/test_calculator_failfast.py::TestRefundCrossYear` pokrywa zwrot
  z kolejnego roku bez wpływu na podatek i zatrzymanie na zwrocie
  odliczonej części.
- `tests/test_calculator_failfast.py::TestRefundRate` pokrywa zwrot
  wskazujący dywidendę, zwrot wskazujący wiersz podatku, cofnięcie zwrotu
  i dodatkowe pobranie z innego dnia przy zwrocie powiązanym komentarzem.
