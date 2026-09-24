# Instrukcja pobrania danych z Exante

## Jak pobrać

1. Zaloguj się: https://exante.eu
2. Przejdź do: **Reports** > **Add Custom Report**
3. **Account:** wybierz swoje konto główne — opcja **"(All segregated)"** obejmie wszystkie subkonta
4. **Build report in:** zaznacz **CSV**
5. **Currency:** zostaw domyślną (przeliczamy na PLN po kursie NBP)

### Financial Transactions (WYMAGANE)

- **Od:** data otwarcia konta (najwcześniejsza możliwa)
- **Do:** dzisiaj
- Kliknij **+ Add**

### Trades (WYMAGANE)

- **Od:** data otwarcia konta (najwcześniejsza możliwa)
- **Do:** dzisiaj
- **Grouping:** No Grouping (każda transakcja osobno)
- Kliknij **+ Add**

### Pozostałe sekcje

Account Summary, Performance Report, Costs and Charges, Commissions, Overnights, Short allowance, Daily Position — **nie dodawaj**, zostaw puste.

### Zapisz

Kliknij **Save and Request** (prawy górny róg).

## Po pobraniu

Wrzuć pobrane pliki CSV do katalogu `data/`:

```
pit-exante/
└── data/
    ├── financial_transactions.csv
    └── trades.csv
```

## Uwagi

- Pobierz **cały zakres** od początku konta — program sam podzieli na lata podatkowe
- Nie edytuj plików CSV ręcznie
- Jeśli masz kilka subkont/kont w Exante, pobierz raporty z każdego osobno
