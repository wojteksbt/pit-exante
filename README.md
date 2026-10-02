# PIT Exante

Kalkulator polskiego podatku PIT dla inwestorów korzystających z brokera [Exante](https://exante.eu). Generuje dane do formularza **PIT-38** (zyski kapitałowe z papierów wartościowych i CFD, dywidendy zagraniczne w sekcji G, załączniki PIT/ZG dla dochodów z art. 30b) oraz **PIT-36** (zwroty od brokera jako inne źródła) osobno dla każdego roku podatkowego.

## Co robi

- Pobiera całą historię transakcji z Exante (REST API) oraz metadane instrumentów
- Przelicza każdą transakcję na PLN po kursie NBP z ostatniego dnia roboczego poprzedzającego datę transakcji (art. 11a ust. 1-2 ustawy o PIT)
- Oblicza zyski/straty metodą **FIFO** osobno per instrument, z obsługą stock split, reverse split, corporate actions, rolloverów (swap overnight) i forexu
- Klasyfikuje instrumenty jako **papiery wartościowe** (akcje, ETF) vs **instrumenty pochodne** (CFD) na podstawie `symbolType` z API Exante
- Grupuje dywidendy po kraju źródła i rozlicza podatek pobrany u źródła (limit UPO) do PIT-38 sekcji G
- Generuje raport tekstowy per rok + zbiorczy CSV

## Dlaczego ten projekt, skoro Exante wystawia PIT-8C?

Raport Exante w formacie PIT-8C ma konkretne rozbieżności z polskimi przepisami. Ten program je adresuje:

1. **CFD.** Program pobiera wszystkie transakcje CFD z API Exante (`symbolType: "CFD"`), liczy FIFO oraz rollovery (swap overnight) i pokazuje je osobno. Za lata do 2024 papiery wartościowe i CFD trafiają razem do PIT-38 sekcji C, wiersz 2 „Inne przychody” (poz. 22-23). Od roku 2025 Exante ujmuje CFD netto w wierszu 3 PIT-8C, razem z akcjami w poz. 35/36, a urząd wstępnie wypełnia nimi PIT-38 wiersz 1 (poz. 20-21) — program drukuje własne wyliczenie do porównania z tym prefillem, wiersz 2 zostaje pusty.
2. **Dywidendy zagraniczne.** PIT-8C to formularz dla zysków kapitałowych (art. 30b), dywidend (art. 30a) w nim nie ma. Program pobiera z API transakcje DIVIDEND oraz TAX/US TAX (podatek u źródła), grupuje per kraj (USA, Kanada, itd.) i liczy podatek do dopłaty w Polsce z uwzględnieniem art. 30a ust. 9 (odliczenie do wysokości polskiego podatku) — do PIT-38 sekcji G. PIT/ZG dotyczy dochodów z art. 30b, nie dywidend.
3. **Forex (wymiana EUR/USD u brokera).** Ręczna konwersja walut nie jest zdarzeniem podatkowym dla osoby fizycznej (art. 24c dotyczy działalności gospodarczej), ale Exante raportuje ją jako TRADE. Program pomija te pozycje i zalicza wyłącznie prowizję jako koszt.
4. **Kurs NBP dla kosztu nabycia.** Exante przelicza koszt nabycia papieru po kursie NBP z dnia sprzedaży, nie z dnia zakupu. Ustawa (art. 11a ust. 2) wymaga kursu średniego NBP z ostatniego dnia roboczego poprzedzającego **dzień poniesienia kosztu** (czyli dzień zakupu), nie dzień powstania przychodu. Dla długo utrzymywanej pozycji różnica kursowa między tymi dwoma dniami przekłada się na istotną korektę w PIT-8C — zwykle zaniżone koszty. Program liczy każdy lot FIFO po kursie z D-1 przed datą jego zakupu i zachowuje ten kurs w kolejce aż do sprzedaży.

## Uwaga podatkowa

Ten program wspiera rozliczenie, ale **nie zastępuje doradztwa podatkowego**. Weryfikuj wyniki z księgową/doradcą.

## Wymagania

- Python w wersji minimalnej z `pyproject.toml` (klucz `requires-python`)
- Konto Exante z dostępem do API (wygeneruj w panelu: Account > API Access)
- VPN do Polski jeśli API blokuje Twój region

## Setup

```bash
git clone <this-repo>
cd pit-exante
cp .env.example .env
```

Uzupełnij `.env`:

```
EXANTE_API_KEY=...
EXANTE_SECRET=...
EXANTE_ACCOUNT=ABC1234           # Twoje główne konto
EXANTE_SUBACCOUNTS=ABC1234.001,ABC1234.002  # opcjonalnie, jeśli masz subkonta
```

Repo w katalogu synchronizowanym przez iCloud Drive: `.venv` jest dowiązaniem do `.venv.nosync`, którego iCloud nie synchronizuje (w synchronizowanym katalogu iCloud ukrywa pliki `.pth` i Python przestaje widzieć pakiet). Reset środowiska: `rm -rf .venv.nosync && uv sync`.

## Użycie

### 1. Pobierz dane

```bash
python download_transactions.py
```

Zapisuje `data/transactions.json` (wszystkie transakcje) i `data/symbols.json` (metadane instrumentów). Symbole delisted/przemianowane (404 z API) trafiają do `data/symbols_missing.json` — w takim przypadku dodaj ręcznie wpis do `config/symbol_overrides.json` z właściwym `symbolType`.

### 2. Wygeneruj rozliczenie

```bash
python -m pit_exante.cli
```

Opcjonalne flagi:
- `--year 2024` — tylko konkretny rok
- `--transactions data/transactions.json` — ścieżka do pliku (default jak wyżej)
- `--output output` — katalog docelowy (default `output/`)

### 3. Sprawdź wyniki

Raport per rok: `output/pit_YYYY.txt` (sformatowane sekcje PIT-38, załączniki PIT/ZG i PIT-36).
Zbiorczy CSV: `output/pit_all.csv`.

## Testy

```bash
pytest
```

Testy w `tests/` (poziom główny) to jednostkowe z mockami i fixturami; regresja na prawdziwych danych autora jest trzymana poza repozytorium.

## Architektura

```
src/pit_exante/
├── models.py          # Dataclasses: Transaction, FifoLot, TaxEvent, YearReport
├── parser.py          # JSON → Transaction (+derivacja waluty z exchange suffix)
├── classifier.py      # operationType → TaxCategory
├── nbp.py             # API NBP + cache
├── symbol_metadata.py # STOCK vs CFD per symbolType (+ manual overrides)
├── country.py         # derivacja kraju dywidendy z exchange + waluty
├── fifo.py            # Silnik FIFO z obsługą splitów i corporate actions
├── calculator.py      # Orkiestrator: parse → classify → FIFO → aggregate per year
├── report.py          # Tekstowy raport per rok + CSV
└── cli.py             # Entry point
```

## Obsługiwane scenariusze

| Typ operacji Exante | Interpretacja | Formularz PIT |
|---|---|---|
| TRADE (BUY/SELL) | Zdarzenie FIFO | PIT-38 (papiery lub pochodne wg symbolType) |
| COMMISSION | Koszt uzyskania przychodu | PIT-38 |
| DIVIDEND | Przychód | PIT-38 sekcja G (per kraj) |
| TAX / US TAX | Podatek u źródła | odliczenie w PIT-38 sekcja G (limit UPO) |
| STOCK SPLIT | Modyfikacja FIFO (quantity × ratio, price / ratio) | neutralne podatkowo |
| CORPORATE ACTION | Reverse split + fractional cash payment | FIFO + sprzedaż ułamka |
| ROLLOVER | Swap overnight (CFD) | koszt lub przychód (instrumenty pochodne) |
| SPECIAL FEE / EXCESS MARGIN FEE | Koszt uzyskania przychodu | PIT-38 |
| REIMBURSEMENT | Zwrot broker za błędne wykonanie zlecenia | **PIT-36 inne źródła (art. 20 ust. 1)** |
| AUTOCONVERSION | Pomijane (art. 24c nie dotyczy os. fizycznych) | — |
| FUNDING / WITHDRAWAL | Pomijane | — |
| SUBACCOUNT TRANSFER | Pomijane (transfer wewnętrzny) | — |

FIFO działa osobno per `(rachunek, instrument)` z normalizacją subkont do konta głównego (bo art. 24 ust. 10 ustawy o PIT dotyczy rachunku papierów wartościowych, nie subkonta brokerskiego).

## Znane ograniczenia

### Zakres geograficzny i walutowy

- **Wspierane giełdy:** NYSE, NASDAQ, ARCA, BATS (USA), TMX (Kanada), SOMX (Szwecja). Inwestycja na innej giełdzie (XETRA, LSE, SWX, EURONEXT, ASX itd.) → fail-fast `UnknownCountryError` z prośbą o dodanie giełdy do `_EXCHANGE_COUNTRY` i stawki UPO do `_COUNTRY_UPO_RATE` w `country.py` oraz nazwy kraju (PIT/ZG poz. 6) do `_COUNTRY_FULL_NAME` w `report.py`.
- **Wspierane waluty:** lista `BARE_CURRENCIES` w `models.py` i `_VALID_NBP_CURRENCIES` w `nbp.py` — obie trzeba rozszerzyć razem; inna waluta → fail-fast w `nbp.py`.

### Metodologia podatkowa

- **Limit z art. 30a ust. 9 (dywidendy) liczony per-UPO 15% × brutto** ("interpretacja B", zgodna z linią KIS i praktyką biur typu PitFx). Alternatywna interpretacja A (cap = 19% × brutto) jest poparta wyrokiem NSA II FSK 1171/22 (28.02.2023) i niektórzy doradcy ją stosują — w obecnej implementacji nie jest dostępna jako tryb.
- **Straty z lat ubiegłych (art. 9 ust. 3 / ust. 6 ustawy o PIT)** — Tool drukuje notę informacyjną w sekcji D PIT-38 z propozycją kwot na podstawie strat z lat widocznych w danych Exante (okno Y-5..Y-1). Tool NIE liczy automatycznie poz. 28/30 i NIE zna strat z innych brokerów / krypto / papierów PL ani historii ile straty już rozliczyłeś — to zostaje decyzją podatnika.
- **Autoconversion (EUR↔USD u brokera)** jest pomijana jako zdarzenie podatkowe — art. 24c dotyczy działalności gospodarczej. Komercyjne biura (np. PitFx) traktują ją jako zdarzenie kapitałowe. Skutek: nasz dochód kapitałowy może być nieco niższy/wyższy vs raport biura (rząd kilkudziesięciu PLN/rok dla typowej aktywności).
- **Rounding:** każda pozycja PLN kwantowana do 1 grosza (`ROUND_HALF_UP`) na poziomie zdarzenia. Tolerancja UPO cap: 0,1pp. Końcowe sumy w `pit_YYYY.txt` mogą różnić się od raportu biura o pojedyncze grosze.

### Niezaimplementowane scenariusze (fail-fast jeśli wystąpią)

- **Cross-year dividend refund** — zwrot podatku u źródła w innym roku niż wypłata dywidendy. Fail-fast. Wymaga decyzji A/B (przypisać do roku wypłaty czy roku otrzymania zwrotu) — odłożone do pierwszego rzeczywistego przypadku w danych.
- **REIMBURSEMENT-podobne operationType** (`ADJUSTMENT`, `CORRECTION`, `REBATE`, `COMPENSATION`) — obecnie cicho SKIP. Reguła ADR-0009 (REIMBURSEMENT → PIT-36 inne źródła) NIE rozciąga się automatycznie. Gdy pojawi się real-data event z innym typem, należy ocenić ekonomiczną zbieżność i albo dodać do `classifier.py` jako alias REIMBURSEMENT, albo wprowadzić odrębną regułę.
- **CFD wypłacający dywidendę** — fail-fast (manualna decyzja czy traktować jako derywat-z-przychodem-okresowym czy SECURITY).
- **Reverse split z konsekwencją FIFO** — obecna implementacja waży lots ilością (quantity); poprawne traktowanie wymagałoby ważenia kosztem PLN.

### Inne

- Program zakłada jedną walutę rozliczenia per instrument (derivowaną z exchange suffix lub `asset`). Egzotyczne instrumenty wielowalutowe nie są wspierane.
- Nieznane `symbolType` albo brak metadanych → `UnknownInstrumentError` / `UnknownTypeError`. Rozwiązanie: dodaj wpis do `config/symbol_overrides.json` i/lub rozszerz `EXANTE_TYPE_TO_KIND` w `symbol_metadata.py`.
- Testowane przypadki: akcje, ETF, CFD, wymiana EUR/USD, dywidendy USA/CA/SE. Opcje, futures, obligacje, dywidendy z innych krajów nie były weryfikowane.
- **Cache NBP (`data/nbp_cache.json`)** nie ma walidacji integralności ani obsługi retroaktywnych korekt tabel A. Jeśli NBP koryguje historyczny kurs (rzadkie) — usuń plik cache i uruchom ponownie. Cache jest persistowany na końcu udanego przebiegu kalkulatora.

## Licencja

MIT.
