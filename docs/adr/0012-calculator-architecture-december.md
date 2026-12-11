# ADR-0012: Architektura calculator.py po grudniowych zmianach — match/case + indeksy + helpers

**Status:** Accepted
**Date:** 2026-12-10
**Supersedes:** ADR-0008

## Context

`calculator.py` jest główną orkiestracją: `parse → enrich → classify →
process per-transaction → aggregate per-year → kind classification`.
Centralna funkcja `calculate(transactions_path)` miała jeden długi
`match/case` na `TaxCategory`, w którym sam case `TAX_WITHHELD` miał
kilka poziomów zagnieżdżonych warunków.

ADR-0008 opisał stan po kwietniowej dekompozycji. W grudniu 2026 kupno i
sprzedaż trafiły do jednej funkcji, doszły `_rollover_event` i `_Orders`,
a kompletność wyliczenia kategorii pilnuje `assert_never`. Ten ADR opisuje
obecny kształt i zastępuje ADR-0008.

Pojawiły się trzy pytania architektoniczne:
1. Dlaczego `match/case` zamiast strategy pattern / dispatch table?
2. Po co cztery overlapping dividend indeksy (`dividend_by_uuid`,
   `dividend_by_symbol_date`, `dividend_txns_by_symbol`,
   `tax_to_dividend_map`)?
3. Czy `calculate()` powinno zostać monolitem?

Bez ADR ktoś (autor za pół roku, przyszły maintainer) mógłby usunąć
indeksy nieświadomy ich roli, albo "uprościć" `match/case` przez
naiwny dispatch table tracąc niezbędne ordering / fallback semantics.

## Decision

### 1. `match/case` jako struktura dispatch

Zachowujemy `match/case` na `TaxCategory` zamiast strategy pattern /
registry decoratora. Powody:

- **Wszystkie kategorie są znane statycznie** — nie ma plug-in modelu,
  nie ma extensibility wymaganej przez external plugins. Strategy
  pattern dodaje overhead bez korzyści.
- **Czytelność audytowa** — jedno miejsce z jawnym wyliczeniem
  wszystkich kategorii. Audytor podatkowy / ja-za-pół-roku widzi
  exhaustiveness w jednym pliku.
- **Exhaustiveness** — każda kategoria ma swój `case` (także `COMMISSION`,
  która tylko trafia do mapy prowizji zlecenia), a ostatni
  `case _: assert_never(category)` zatrzymuje kalkulator przy pierwszej
  transakcji kategorii bez obsługi. Type checker (mypy, pyright) wskazałby
  to samo statycznie; projekt go nie uruchamia.
- **Performance jest second order** — koszty są w I/O (NBP) i FIFO
  scan, nie w dispatch.

### 2. Cztery dividend indeksy — różne use case'y

Każdy z indeksów obsługuje **inną strategię łączenia** TAX → DIVIDEND:

- `dividend_by_uuid: dict[str, DividendEvent]` — direct link via
  `parent_uuid` (Exante własny relacjny pointer). Najszybszy lookup,
  używany pierwszy.
- `dividend_by_symbol_date: dict[(symbol, iso_date), [DividendEvent]]`
  — fallback dla US TAX, gdzie `parent_uuid` nie istnieje, ale
  symbol+data są w komentarzu. Lookup `O(1)` po kluczu.
- `dividend_txns_by_symbol: dict[symbol, [(timestamp, DividendEvent)]]`
  — używany przez `_match_tax_by_timestamp` do dopasowania w oknie
  czasowym ±60s (lub ±120s dla wiersza powiązanego komentarzem). Zachowuje timestamp w ms,
  żeby wybrać najbliższy event.
- `tax_to_dividend_map: dict[tax_uuid, (DividendEvent, kurs, czy_zwrot)]`
  — chain following; kurs to kurs NBP, po którym przeliczono wiersz
  (ADR-0014). Gdy TAX jest rolled-back przez kolejny TAX o
  `parent_uuid = previous_tax.uuid`, drugi TAX musi znaleźć **ten
  sam** dividend, do którego linkował pierwszy. Bez tego refundy
  nie merge'ują się poprawnie.

Te role nie są substytutywalne. Unifikacja w jeden index zmusiłaby do
trzymania wszystkich krotek (uuid, symbol, date, timestamp, parent_tax)
w jednym wpisie, co zwiększyłoby zużycie pamięci i skomplikowało lookup.

### 3. Dekompozycja `calculate()` — helpery tam, gdzie jest logika

Funkcje modułowe:

- `_handle_tax_withheld(...)` — łączenie TAX z dywidendą, **early return
  per strategy** (parent_uuid direct → rollback chain → timestamp match
  → US TAX comment) zamiast głębokiego `if/elif/else`.
- `_handle_corporate_action(...)` — reverse split: removal + addition +
  opcjonalny fractional cash.
- `_handle_trade(...)` — kupno i sprzedaż; wcześniej dwie niemal
  identyczne gałęzie `BUY` i `SELL`. Rozstrzyga long / short i cenę
  (dla papieru z cash legu, dla CFD z ceny transakcji).
- `_rollover_event(...)` — oba kierunki swapu overnight.
- `_Orders` — trzy mapy per zlecenie (prowizja, data wykonania, wartość
  z cash legu) z metodami `trade_date` i `commission_of`.

Krótkie case'y (`DIVIDEND`, `SPLIT`, `FEE`, `REIMBURSEMENT`) zostają
inline.

## Considered alternatives

- **Strategy pattern z registry**:
  ```python
  HANDLERS: dict[TaxCategory, Callable] = {
      TaxCategory.BUY: _handle_buy,
      TaxCategory.SELL: _handle_sell,
      ...
  }
  HANDLERS[category](t, state)
  ```
  Odrzucone: wymaga uniform signature → albo bundle wszystkich
  zmiennych w `state` object (dodatkowa abstrakcja bez zysku), albo
  parametr-sprawl per handler. `match/case` jest natywnym
  dispatchem w Pythonie 3.10+ bez tego kosztu.

- **DividendRegistry class** unifikująca cztery indeksy:
  ```python
  class DividendRegistry:
      def get_by_uuid(uuid): ...
      def get_by_symbol_date(symbol, date): ...
      def get_by_timestamp_window(symbol, ts, max_delta): ...
      def get_chained_tax_target(tax_uuid): ...
  ```
  Odrzucone na ten moment: `_handle_tax_withheld` mutuje indeksy w wielu
  miejscach, więc refactor niesie realne ryzyko regresji, a zysk przy
  obecnej skali (dane jednej osoby, kilka lat) jest mały. Jeśli kod
  kiedyś urośnie o rząd wielkości (multi-user / multi-broker), warto
  wprowadzić.

- **Pełna ekstrakcja każdego case'a**: Odrzucone dla krótkich case'ów —
  helper z wieloma parametrami bez własnej logiki dziedzinowej to
  parameter-sprawl, nie cohesion.

- **Klasa `TaxCalculator` z metodami zamiast funkcji modułowych**:
  Odrzucone: stan jest mutable i wewnętrzny dla jednego wywołania
  `calculate()`. Klasa wymagałaby `__init__` przyjmującego
  transactions_path i drugiego pass'u przez `compute()`. Funkcja
  modułowa z lokalnymi zmiennymi jest prostsza.

## Empirical evidence

- Dekompozycja z kwietnia 2026 zostawiła raport roczny na danych autora
  bajt w bajt bez zmian; po scaleniu kupna i sprzedaży (grudzień 2026)
  sumy roczne i każdy wiersz CSV na tych danych są identyczne.
- Przy wydzielaniu alokacji odliczenia wyszedł błąd prezentacji:
  tabela dywidend ograniczała każdy wiersz do limitu UPO, a suma kraju
  nie. Naprawiony przez alokację odliczenia per zdarzenie w kalkulatorze;
  pilnuje tego `TestPerRowDeductSumsToCountryAggregate`.

## Consequences

- Nowi maintainerzy muszą zrozumieć role każdego z 4 indeksów przed
  zmianą `_handle_tax_withheld`. Docstringi w funkcji + ten ADR
  dokumentują ten kontrakt.
- Nowa wartość `TaxCategory` bez case'a zatrzyma kalkulator na
  `assert_never` przy pierwszej transakcji tej kategorii.
- Helper extraction otwiera drogę do unit-testowania pojedynczych
  case'ów w izolacji (passing in fake state dicts), gdyby zaszła
  potrzeba.
- Następny logiczny refactor (jeśli skala wzrośnie): wprowadzenie
  `DividendRegistry` jako agregat indeksów. Decyzja **odroczona**
  do momentu gdy faktycznie będzie potrzebna.
