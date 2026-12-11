# PIT Exante

[![CI](https://github.com/wojteksbt/pit-exante/actions/workflows/ci.yml/badge.svg)](https://github.com/wojteksbt/pit-exante/actions/workflows/ci.yml)

**A Polish capital-gains tax calculator for [Exante](https://exante.eu) broker accounts.** It downloads the full transaction history from the Exante API, converts every trade, dividend and fee to PLN at the central-bank (NBP) rate the law prescribes, matches lots FIFO, and writes per-year filing instructions for the PIT-38 return, its PIT/ZG attachments and PIT-36. The broker issues its own tax form (PIT-8C), but it does not give everything the return needs: foreign dividends are outside its scope, CFDs appear in it only from 2025, currency conversions come through the API as trades although they are not taxable, and the cost of a long-held position is converted at the NBP rate of the sale day instead of the purchase day — details below in Polish.

```bash
uv sync
uv run pit-exante --transactions examples/transactions.json --output /tmp/pit-example
uv run pytest
```

The second line runs on a synthetic account in [`examples/`](examples/) — fictional instruments, real NBP rates, cached next to the data, so no broker account and no API calls — and writes the same reports as the committed sample, e.g. [`examples/output/pit_2025.txt`](examples/output/pit_2025.txt).

Money is `Decimal`, rounded half-up per event; each FIFO lot keeps the rate of its own purchase day; and the calculator stops on anything it cannot classify with certainty — an unknown country, currency, operation type or instrument — instead of guessing ([ADR-0010](docs/adr/0010-fail-fast-full-guard-list.md)). Legal judgment calls are recorded, with the readings that were rejected, in [`docs/adr/`](docs/adr/).

The reports, the ADRs and the rest of this README are in Polish. Terms that also appear in code:

| Polish | English |
|---|---|
| papiery wartościowe (`papiery_wart_*`) | securities |
| instrumenty pochodne (`pochodne_*`) | derivatives (here: CFDs) |
| przychód / koszt / dochód / strata | income / cost / profit / loss |
| dywidendy, podatek u źródła | dividends, withholding tax |
| inne źródła (`pit36_inne_zrodla_*`) | "other sources" income, filed on PIT-36 |
| UPO | double-taxation treaty |
| poz. | numbered field of a tax form |

## How it was built

The author wrote it with Claude Code, Anthropic's coding agent, as a pair programmer. The working rules: a bug fix comes with a test that reproduces the bug; a legal judgment call gets an ADR with the alternatives that were rejected; the yearly totals were checked against an independent tax-filing service's statements for four tax years ([ADR-0001](docs/adr/0001-pitfx-empirical-reference.md)); and before each filing the code runs against the author's own transaction history as a private regression suite, kept outside this repository.

## Co robi

Polski kalkulator podatku dla inwestorów korzystających z brokera Exante: dane do **PIT-38** (zyski kapitałowe z papierów wartościowych i CFD, dywidendy zagraniczne w sekcji G, załączniki PIT/ZG dla dochodów z art. 30b) oraz **PIT-36** (zwroty od brokera jako inne źródła), osobno dla każdego roku podatkowego.

- Pobiera całą historię transakcji z Exante (REST API) oraz metadane instrumentów
- Przelicza każdą transakcję na PLN po kursie NBP z ostatniego dnia roboczego poprzedzającego datę transakcji (art. 11a ust. 1-3 ustawy o PIT); zwrot podatku u źródła — po kursie zwracanego podatku (ADR-0014)
- Oblicza zyski/straty metodą **FIFO** osobno per instrument, z obsługą stock split, reverse split, corporate actions, rolloverów (swap overnight) i forexu
- Klasyfikuje instrumenty jako **papiery wartościowe** (akcje, ETF) vs **instrumenty pochodne** (CFD) na podstawie `symbolType` z API Exante
- Grupuje dywidendy po kraju źródła i rozlicza podatek pobrany u źródła (limit UPO) do PIT-38 sekcji G
- Generuje raport tekstowy per rok + zbiorczy CSV

## Dlaczego ten projekt, skoro Exante wystawia PIT-8C?

Raport Exante w formacie PIT-8C nie daje wszystkiego, czego wymaga zeznanie, a w jednym punkcie (kurs NBP dla kosztu) liczy inaczej, niż każe ustawa. Ten program to uzupełnia:

1. **CFD.** Program pobiera wszystkie transakcje CFD z API Exante (`symbolType: "CFD"`), liczy FIFO oraz rollovery (swap overnight) i pokazuje je osobno. Za lata do 2024 papiery wartościowe i CFD trafiają razem do PIT-38 sekcji C, wiersz 2 „Inne przychody” (poz. 22-23). Od roku 2025 Exante ujmuje CFD netto w wierszu 3 PIT-8C, razem z akcjami w poz. 35/36, a urząd wstępnie wypełnia nimi PIT-38 wiersz 1 (poz. 20-21) — program drukuje własne wyliczenie do porównania z tym prefillem, wiersz 2 zostaje pusty.
2. **Dywidendy zagraniczne.** PIT-8C to formularz dla zysków kapitałowych (art. 30b), dywidend (art. 30a) w nim nie ma. Program pobiera z API transakcje DIVIDEND oraz TAX/US TAX (podatek u źródła), grupuje per kraj (USA, Kanada, itd.) i liczy podatek do dopłaty w Polsce z uwzględnieniem art. 30a ust. 9 (odliczenie do wysokości polskiego podatku) — do PIT-38 sekcji G. PIT/ZG dotyczy dochodów z art. 30b, nie dywidend.
3. **Forex (wymiana EUR/USD u brokera).** Ręczna konwersja walut nie jest zdarzeniem podatkowym dla osoby fizycznej (art. 24c dotyczy działalności gospodarczej), ale Exante raportuje ją jako TRADE. Program pomija te pozycje i zalicza wyłącznie prowizję jako koszt.
4. **Kurs NBP dla kosztu nabycia.** Exante przelicza koszt nabycia papieru po kursie NBP z dnia sprzedaży, nie z dnia zakupu. Ustawa (art. 11a ust. 2) wymaga kursu średniego NBP z ostatniego dnia roboczego poprzedzającego **dzień poniesienia kosztu** (czyli dzień zakupu), nie dzień powstania przychodu. Dla długo utrzymywanej pozycji różnica kursowa między tymi dwoma dniami przekłada się na istotną korektę w PIT-8C — zwykle zaniżone koszty. Program liczy każdy lot FIFO po kursie z D-1 przed datą jego zakupu i zachowuje ten kurs w kolejce aż do sprzedaży.

## Uwaga podatkowa

Ten program wspiera rozliczenie, ale **nie zastępuje doradztwa podatkowego**. Weryfikuj wyniki z księgową/doradcą.

## Wymagania

- [uv](https://docs.astral.sh/uv/) (instaluje Pythona w wersji z `requires-python` i zależności z `uv.lock`)
- Konto Exante z dostępem do API (wygeneruj w panelu: Account > API Access)

## Setup

```bash
git clone https://github.com/wojteksbt/pit-exante.git
cd pit-exante
uv sync
cp .env.example .env
```

Uzupełnij `.env`:

```
EXANTE_API_KEY=...
EXANTE_SECRET=...
EXANTE_ACCOUNT=ABC1234           # Twoje główne konto
EXANTE_SUBACCOUNTS=ABC1234.001,ABC1234.002  # opcjonalnie, jeśli masz subkonta
```

## Użycie

### 1. Pobierz dane

```bash
uv run pit-exante-download
```

Zapisuje `data/transactions.json` (wszystkie transakcje) i `data/symbols.json` (metadane instrumentów). Symbole delisted/przemianowane (404 z API) trafiają do `data/symbols_missing.json` — w takim przypadku dodaj ręcznie wpis do `data/symbol_overrides.json` z właściwym `symbolType` (wzór: `examples/symbol_overrides.json`).

### 2. Wygeneruj rozliczenie

```bash
uv run pit-exante
```

Opcjonalne flagi:
- `--year 2024` — tylko konkretny rok
- `--transactions data/transactions.json` — ścieżka do pliku (default jak wyżej)
- `--output output` — katalog docelowy (default `output/`)
- `--symbols`, `--overrides`, `--nbp-cache` — metadane, ręczne `symbolType` i cache kursów NBP; domyślnie `symbols.json`, `symbol_overrides.json` i `nbp_cache.json` obok pliku transakcji
- `--tax-years` — rok wybrany dla korekty podatku za inny rok podatkowy (ADR-0013); domyślnie `tax_years.json` obok pliku transakcji
- `--traceback` — przy zatrzymaniu kalkulatora ślad stosu Pythona zamiast samego komunikatu z następnym krokiem

### 3. Sprawdź wyniki

Raport per rok: `output/pit_YYYY.txt` (sformatowane sekcje PIT-38, załączniki PIT/ZG i PIT-36, pozycje otwarte na 31.12.).
Zbiorczy CSV: `output/pit_all.csv`.

## Testy

```bash
uv run pytest
```

Testy działają offline: logika na małych zestawach budowanych w teście, a raport na syntetycznym koncie z `examples/` (`examples/generate.py` buduje dane, `tests/test_examples.py` pilnuje, żeby `examples/output` odpowiadał kodowi).

Przed rozliczeniem autor uruchamia dodatkowo regresję na zamrożonej kopii własnych transakcji — trzymaną poza repozytorium, bo zawiera prawdziwe kwoty.

Hook pre-commit `tools/privacy_guard.py` odrzuca pliki i treści commitów z kwotami albo wzorcami z prywatnej, nieśledzonej listy (w każdym zapisie kwoty: `12345.67`, `12 345,67`…) oraz linki do sesji Claude. Instalacja: `pre-commit install`.

## Architektura

```
src/pit_exante/
├── download.py        # Pobranie transakcji i metadanych z API Exante
├── models.py          # Dataclasses: Transaction, FifoLot, TaxEvent, YearReport
├── parser.py          # JSON → Transaction (+derivacja waluty z exchange suffix)
├── classifier.py      # operationType → TaxCategory
├── nbp.py             # API NBP + cache
├── symbol_metadata.py # STOCK vs CFD per symbolType (+ manual overrides)
├── country.py         # kraj emitenta: giełda krajowa albo prefiks ISIN; stawki UPO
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
| BALANCE WRITE-OFF | Pomijane (umorzenie groszowych resztek) | — |
| inny typ | **zatrzymanie** z prośbą o decyzję (`UnknownOperationTypeError`) | — |

Sprzedaż akcji bez posiadanych papierów (pozycja krótka) nie zatrzymuje kalkulatora — broker ją wykonuje, a podatek powstaje w dniu odkupu — ale raport roku wymienia ją osobno i pokazuje krótkie pozycje otwarte na 31.12.

FIFO działa osobno per `(rachunek, instrument)` z normalizacją subkont do konta głównego (bo art. 24 ust. 10 ustawy o PIT dotyczy rachunku papierów wartościowych, nie subkonta brokerskiego).

## Znane ograniczenia

### Zakres geograficzny i walutowy

- **Kraj papieru:** giełdy NYSE, NASDAQ, ARCA, BATS, AMEX (USA), TMX (Kanada), SOMX (Szwecja) wyznaczają kraj wprost; papier z innej giełdy (XETRA, LSE…) bierze kraj z prefiksu ISIN w metadanych Exante, bo na takich giełdach notowane są np. irlandzkie fundusze. Kraj spoza `_COUNTRY_UPO_RATE` w `country.py` → `UnknownCountryError`.
- **Spółka zagraniczna na giełdzie amerykańskiej** (np. kanadyjski emitent na NYSE) jest liczona jako USA — wyjątek to dywidenda w CAD, liczona jako Kanada.
- **Wspierane waluty:** lista `BARE_CURRENCIES` w `models.py` i `_VALID_NBP_CURRENCIES` w `nbp.py` — obie trzeba rozszerzyć razem; inna waluta → fail-fast w `nbp.py`. Waluta, której nie da się ustalić z transakcji ani z giełdy → `UnknownCurrencyError`.

### Metodologia podatkowa

- **Limit z art. 30a ust. 9 (dywidendy) liczony per-UPO 15% × brutto** ("interpretacja B", zgodna z linią KIS i praktyką biur typu PitFx). Alternatywna interpretacja A (cap = 19% × brutto) jest poparta wyrokiem NSA II FSK 1171/22 (28.02.2023) i niektórzy doradcy ją stosują — w obecnej implementacji nie jest dostępna jako tryb.
- **Straty z lat ubiegłych (art. 9 ust. 3 / ust. 6 ustawy o PIT)** — program drukuje notę informacyjną w sekcji D PIT-38 z propozycją kwot na podstawie strat z lat widocznych w danych Exante (okno Y-5..Y-1). Program NIE liczy automatycznie poz. 28/30 i NIE zna strat z innych brokerów ani z papierów notowanych w Polsce, ani historii, ile straty już rozliczyłeś — to zostaje decyzją podatnika.
- **Autoconversion (EUR↔USD u brokera)** jest pomijana jako zdarzenie podatkowe — art. 24c dotyczy działalności gospodarczej. Komercyjne biura (np. PitFx) traktują ją jako zdarzenie kapitałowe. Skutek: nasz dochód kapitałowy może być nieco niższy/wyższy vs raport biura (rząd kilkudziesięciu PLN/rok dla typowej aktywności).
- **Rounding:** każda pozycja PLN kwantowana do 1 grosza (`ROUND_HALF_UP`) na poziomie zdarzenia. Podatek u źródła kraju odliczany bez limitu UPO w PLN tylko, gdy każda dywidenda jest pobrana najwyżej po stawce UPO (+0,1 pp albo zaokrąglenie brokera do centa) — ADR-0015. Końcowe sumy w `pit_YYYY.txt` mogą różnić się od raportu biura o pojedyncze grosze.

### Scenariusze obsłużone częściowo albo wcale (każdy punkt mówi, czy zatrzymuje kalkulator)

- **Podatek u źródła zaksięgowany w innym roku niż dywidenda** (ADR-0006, ADR-0013):
  - zwrot podatku pobranego ponad limit UPO, a więc nieodliczonego w poz. 46 PIT-38 (od 2025 poz. 48), **nie zatrzymuje** — raport roku zwrotu wymienia go jako informację (KIS 0114-KDIP3-1.4011.797.2025.1.EC);
  - zwrot sięgający odliczonej części zatrzymuje: art. 45 ust. 3a ustawy o PIT każe ją doliczyć w zeznaniu za rok otrzymania zwrotu, bez korekty zeznania za rok dywidendy (NSA II FSK 2417/16), ale żadne źródło nie wskazuje na to rubryki PIT-38; komunikat podaje sposoby spotykane dotąd;
  - dodatkowe pobranie albo cofnięcie zwrotu powiązane z dywidendą z wcześniejszego roku albo z komentarzem wskazującym wcześniejszy rok zatrzymuje, bo ustawa nie wskazuje dla niego roku; wiersz `TAX` z symbolem papieru, bez wiersza-rodzica, zaksięgowany w ciągu minuty od dywidendy trafia jednak do niej jak zwykłe pobranie, bez względu na rok w komentarzu;
  - przeliczenie, którego komentarz wskazuje inny rok podatkowy albo datę wypłaty z innego roku (np. „TY2023 … recalculation” zaksięgowane w 2024), dla papieru bez dywidendy w pliku, dla wiersza `US TAX` bez wskazanego papieru albo jako zwrot dla papieru bez wcześniejszej dywidendy na rachunku, zatrzymuje, dopóki wybrany rok nie trafi do `tax_years.json` — dla zwrotu właściwy jest rok otrzymania, dla dodatkowego pobrania ustawa roku nie wskazuje;
  - zwrot, którego komentarz wskazuje wcześniejszy rok podatkowy albo dywidendę zaksięgowaną we wcześniejszym roku, nie jest dopasowywany po czasie do dywidendy z roku zaksięgowania: z wcześniejszą dywidendą papieru na rachunku idzie drogą dwóch pierwszych punktów (a bez dywidendy wskazanego roku zatrzymuje), bez niej — drogą `tax_years.json`.
- **REIMBURSEMENT-podobne operationType** (`ADJUSTMENT`, `CORRECTION`, `REBATE`, `COMPENSATION`) — zatrzymują kalkulator jako nieznany typ. Reguła ADR-0009 (REIMBURSEMENT → PIT-36 inne źródła) NIE rozciąga się automatycznie: trzeba ocenić ekonomiczną zbieżność i albo dodać typ do `classifier.py` jako alias REIMBURSEMENT, albo wprowadzić odrębną regułę.
- **CFD wypłacający dywidendę** — fail-fast (manualna decyzja czy traktować jako derywat-z-przychodem-okresowym czy SECURITY).
- **Corporate action inna niż reverse split** (przejęcie za gotówkę, spin-off, fuzja) — fail-fast; każdy taki typ wymaga własnej reguły. Reverse split, który usuwa inną liczbę akcji niż jest na rachunku, też zatrzymuje kalkulator.
- **Podatek u źródła bez dywidendy** — wiersz `TAX`/`US TAX`, którego nie da się powiązać z dywidendą (bez rodzica i bez komentarza, dodatkowy podatek bez dywidendy z tego dnia, wiersz `TAX` papieru bez jego dywidendy w ciągu minuty) — fail-fast. Korekta bez dywidendy, która wskazuje papier, trafia do kraju tego papieru, a wiersz `US TAX` — do USA; korekta, która nie jest `US TAX` i nie wskazuje papieru, albo wskazuje papier z nieznanego kraju, zatrzymuje kalkulator.
- **Opcje, futures, obligacje** (`symbolType` `OPTION`, `FUTURE`, `BOND`) — fail-fast jako nieznany typ: wykonanie i wygaśnięcie opcji, dzienne rozliczenie futures i narosłe odsetki obligacji nie mają w kalkulatorze reguły.

### Inne

- Program zakłada jedną walutę rozliczenia per instrument (derivowaną z exchange suffix lub `asset`). Egzotyczne instrumenty wielowalutowe nie są wspierane.
- Nieznane `symbolType` albo brak metadanych → `UnknownInstrumentError` / `UnknownTypeError`. Rozwiązanie: dodaj wpis do `data/symbol_overrides.json` i/lub rozszerz `EXANTE_TYPE_TO_KIND` w `symbol_metadata.py`.
- Testowane przypadki: akcje, ETF, CFD, wymiana EUR/USD, dywidendy USA/CA/SE. Dywidendy z innych krajów nie były weryfikowane.
- **Przełom roku:** dywidenda wypłacona w grudniu, a zaksięgowana w styczniu należy do roku zaksięgowania (ADR-0003), więc przeliczenie jej podatku z komentarzem „TY” roku wypłaty zatrzymuje kalkulator albo trafia jako zwrot za rok wypłaty. Wiersze podatku dopasowywane do dywidendy w oknie 60 lub 120 sekund nie sprawdzają przełomu roku.
- **Cache NBP (`data/nbp_cache.json`)** nie ma walidacji integralności ani obsługi retroaktywnych korekt tabel A. Jeśli NBP koryguje historyczny kurs (rzadkie) — usuń plik cache i uruchom ponownie. Nowe kursy trafiają do cache, gdy kalkulator przejdzie przez wszystkie transakcje i dopasuje do dywidend wiersze `TAX` zaksięgowane chwilę przed nimi — także jeśli potem zatrzyma się na zwrocie większym niż pobrany podatek, na instrumencie albo kraju dywidendy, na kraju sprzedanego papieru albo na zwrocie z kolejnego roku, który sięga odliczonej części podatku albo nie ma na rachunku dywidendy wskazanego roku. Zatrzymanie wcześniej kończy przebieg bez zapisu.

## Licencja

MIT.
