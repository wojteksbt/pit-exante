# ADR-0010: Fail-fast — pełna lista strażników i wyjątek dla krótkiej sprzedaży

**Status:** Accepted
**Date:** 2026-12-10
**Supersedes:** ADR-0002

## Context

Kalkulator pit-exante to single-user tool uruchamiany ~raz/rok przed
złożeniem PIT. Gdy w danych pojawia się anomalia — np. refund WHT większy
niż oryginalny WHT, dywidenda na CFD, dywidenda PLN z nierozpoznanej
giełdy — istnieją trzy możliwe reakcje:

1. Cicho pominąć (continue) — tradycyjne dla parserów
2. Logger.warning — kontynuować z ostrzeżeniem w stderr
3. raise ValueError — zatrzymać kalkulator do podjęcia decyzji

Pre-2026-04 kod używał miks (1) i (2). Konsekwencja: kalkulator producował
"prawie poprawny" PIT w przypadku anomalii, a użytkownik składał błędny PIT
nie zauważając warning'u.

ADR-0002 wprowadził zatrzymanie dla pięciu anomalii. W grudniu 2026 wyszły
na jaw kolejne ścieżki, które po cichu zmieniały wynik: nieznana waluta stawała się
USD, nieznany typ operacji był pomijany, CFD rozpoznawano progiem kwotowym
zamiast typem instrumentu, kraj bez stawki UPO dostawał 19% (ADR-0011),
corporate action inna niż reverse split i podatek u źródła bez dywidendy
znikały, sprzedaż akcji bez pozycji nie była nigdzie widoczna, korekta
podatku bez dywidendy zawsze trafiała do USA, reverse split akcji, których
nie było na rachunku, tworzył partię o koszcie 0, a opcje, futures
i obligacje przechodziły bez reguły. Ten ADR zastępuje ADR-0002 pełną listą
strażników.

## Decision

**Wszystkie anomalie podatkowe → wyjątek (`ValueError` lub jego podklasa;
instrument bez metadanych daje `UnknownInstrumentError`, podklasę
`KeyError`; kurs NBP, którego nie da się ustalić — `RuntimeError` albo
`HTTPError`) z czytelnym hintem, co sprawdzić.**

| Anomalia | Test |
|---|---|
| Zwrot podatku u źródła większy niż pobrany podatek | `TestOverRefund` |
| Zwrot dotyczący dywidendy z wcześniejszego roku (także wskazanego komentarzem), który sięga odliczonej części podatku albo nie ma na rachunku dywidendy wskazanego roku (ADR-0006); dodatkowe pobranie albo cofnięcie zwrotu powiązane z dywidendą z wcześniejszego roku | `TestRefundCrossYear` |
| Dywidenda, sprzedaż albo korekta podatku bez dywidendy papieru z nieznanego kraju; kraj bez stawki UPO | `TestUnknownCountry`, `TestCountryFromIsin` |
| Dywidenda na CFD/derywacie | `TestCfdDividendRaises` |
| Instrument bez metadanych i bez override'u, nieznany `symbolType`, w tym opcje, futures i obligacje | `TestUnknownInstrumentRaises`, `TestUnknownSymbolTypeRaises`, `test_types_without_a_rule_of_their_own_raise` |
| Wiersz instrumentu, którego waluty nie da się ustalić | `TestUnknownCurrency` |
| Waluta spoza kursów NBP obsługiwanych przez kalkulator, także w REIMBURSEMENT | `test_invalid_currency_raises`, `test_reimbursement_unsupported_currency_fails_fast` |
| Kurs NBP, którego nie da się ustalić: dzień sprzed archiwum NBP (2002), brak kursu w 7 dniach przed transakcją, odpowiedź NBP z inną datą albo walutą niż w zapytaniu, błąd API po ponownych próbach albo błąd 4xx inny niż 404 | `test_pre_archive_date_raises`, `test_max_fallback_exceeded_raises`, `test_effective_date_mismatch_raises`, `test_currency_code_mismatch_raises`, `test_5xx_exhausts_retries_raises`, `test_4xx_does_not_retry` |
| Sprzedaż większa niż posiadana pozycja długa; odkup większy niż pozycja krótka | `test_sell_more_than_owned_raises`, `test_short_underflow_raises` |
| Komentarz splitu bez czytelnego stosunku akcji | `test_parse_split_invalid_raises` |
| Nieznany `operationType` | `test_unknown_type_raises` |
| Corporate action inna niż reverse split (przejęcie za gotówkę, spin-off, fuzja); reverse split, który usuwa inną liczbę akcji niż jest na rachunku | `TestRowsTheCalculatorCannotPlaceStop` |
| Podatek u źródła, którego nie da się powiązać z dywidendą (bez rodzica i bez komentarza, dodatkowy podatek bez dywidendy z tego dnia, wiersz `TAX` papieru bez jego dywidendy w ciągu minuty); wiersz podatku bez waluty | `TestRowsTheCalculatorCannotPlaceStop` |
| Korekta podatku bez dywidendy, która nie jest `US TAX` i nie wskazuje papieru, więc nie wiadomo, który kraj pobrał podatek | `TestTaxCorrectionWithoutADividend` |
| Wiersze corporate action, których nie da się sparować w jedno zdarzenie | `TestCorporateActionPairing` |
| Przeliczenie podatku za inny rok podatkowy bez zapisanego roku (ADR-0013) | `TestRecalculationOfAnotherTaxYear` |

Korekta podatku bez dywidendy, która wskazuje papier znanego kraju albo
jest wierszem `US TAX` bez wskazanego papieru, nie zatrzymuje: trafia
z zerowym przychodem do kraju papieru (wiersz `US TAX` — do USA), w roku
według ADR-0013.

Jeden wyjątek od zatrzymania: **sprzedaż akcji bez otwartej pozycji**.
Broker ją wykonuje (ADR-0009 opisuje taki przypadek), a podatek powstaje
dopiero przy odkupie, więc kalkulator otwiera pozycję krótką i liczy dalej,
ale raport roku wymienia tę sprzedaż osobno i pokazuje krótkie pozycje
otwarte na 31.12. Zatrzymanie uniemożliwiłoby rozliczenie roku, w którym
taka sprzedaż naprawdę się zdarzyła.

Komunikat wyjątku podaje, czego dotyczy (uuid, symbol albo data) i dlaczego
to problem; większość wskazuje też następny krok (wpis w
`symbol_overrides.json` albo `tax_years.json`, konsultacja z doradcą,
sprawdzenie danych Exante).

## Considered alternatives

- **logger.warning + continue** — wcześniejsze zachowanie dla dywidendy
  na CFD i nieznanego instrumentu. Odrzucone: warningi w stderr są
  niewidoczne dla użytkownika składającego PIT przez UI.
- **Manual verification raport** — kalkulator generuje listę "issues to
  review" zamiast zatrzymywać się. Odrzucone: dodatkowy etap procesu,
  i tak wymaga zatrzymania, mniej przejrzysty.
- **Per-anomaly konfiguracja (allow/warn/error)** — feature flag.
  Odrzucone: over-engineering dla single-user tool, default=error i
  tak byłby właściwy.

## Empirical evidence

- Na danych autora przeliczenie podatku za inny rok (ADR-0013) zatrzymało
  kalkulator do czasu wpisu w `tax_years.json`. Z tym wpisem i z
  `symbol_overrides.json` żaden strażnik się nie uruchamia — pozostałe są
  na przyszłość.
  Krótka sprzedaż akcji w tych danych występuje i teraz jest widoczna w raporcie.
- Zasada: narzędzie dla jednej osoby, uruchamiane raz w roku — cichy błąd
  oznacza błędny PIT.

## Consequences

- Gdy w przyszłości pojawi się anomalia, kalkulator zatrzyma się i wymusi
  decyzję — zamiast cicho generować zły PIT
- Niektóre strażniki (nieznany kraj, dywidenda na CFD) wymagają od
  użytkownika modyfikacji `symbol_overrides.json` lub `country.py`, zanim
  kalkulator zacznie znowu działać — to feature, nie bug
- ADR-0006 opisuje zwrot dotyczący poprzedniego roku: rok według art. 45
  ust. 3a i ręczne doliczenie, dopóki kalkulator go nie liczy
- Zdarzenie podobne do REIMBURSEMENT (ADR-0009), ale z innym
  `operationType`, zatrzymuje kalkulator jako nieznany typ operacji
