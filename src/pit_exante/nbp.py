from __future__ import annotations

import json
import time
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

_NBP_API = "https://api.nbp.pl/api/exchangerates/rates/a/{currency}/{date}/?format=json"

_CACHE_PATH: Path | None = None

_NBP_ARCHIVE_START_YEAR = 2002

# Margin for hypothetical 6+-day closure if Sejm legislates further holidays.
_MAX_FALLBACK_DAYS = 7

# 4xx is NOT retried — 404 is a real signal of "no publication that day".
_RETRY_DELAYS_S = (1, 2, 4)

# PLN is handled by an early-return in get_rate (rate=1, no API call).
_VALID_NBP_CURRENCIES = frozenset({"USD", "EUR", "CAD", "SEK"})

_cache: dict[str, str] = {}
_cache_loaded: bool = False
_cache_dirty: bool = False
_last_request_time: float = 0.0


def use_cache(path: Path | None) -> None:
    """Read and persist rates in this JSON file; None keeps them in memory only."""
    global _CACHE_PATH, _cache, _cache_loaded, _cache_dirty
    _CACHE_PATH = Path(path) if path is not None else None
    _cache = {}
    _cache_loaded = False
    _cache_dirty = False


def _load_cache() -> None:
    global _cache, _cache_loaded
    if _cache_loaded:
        return
    _cache_loaded = True
    if _CACHE_PATH is not None and _CACHE_PATH.exists():
        with open(_CACHE_PATH) as f:
            _cache = json.load(f)


def _save_cache() -> None:
    if _CACHE_PATH is None:
        return
    _CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(_CACHE_PATH, "w") as f:
        json.dump(_cache, f, indent=2, sort_keys=True)


def _fetch_from_api(currency: str, d: date) -> Decimal | None:
    """Returns None on 404 (no publication that day).

    Raises RuntimeError if NBP returns a rate for a different date or currency
    than requested (defensive — guards against silent corruption if NBP API
    ever changes behavior).
    """
    global _last_request_time

    elapsed = time.time() - _last_request_time
    if elapsed < 1.0:
        time.sleep(1.0 - elapsed)

    url = _NBP_API.format(currency=currency.upper(), date=d.isoformat())
    req = Request(url, headers={"Accept": "application/json", "User-Agent": "pit-exante/1.0"})

    last_err: Exception | None = None
    for backoff in (0,) + _RETRY_DELAYS_S:
        if backoff:
            time.sleep(backoff)
        try:
            _last_request_time = time.time()
            with urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
                rate_entry = data["rates"][0]
                if rate_entry["effectiveDate"] != d.isoformat():
                    raise RuntimeError(
                        f"NBP returned rate for {rate_entry['effectiveDate']}, "
                        f"asked {d.isoformat()} ({currency})"
                    )
                if data.get("code", "").upper() != currency.upper():
                    raise RuntimeError(f"Currency mismatch: asked {currency}, got {data.get('code')}")
                return Decimal(str(rate_entry["mid"]))
        except HTTPError as e:
            if e.code == 404:
                return None
            if 500 <= e.code < 600:
                last_err = e
                continue
            raise
        except (TimeoutError, URLError) as e:
            last_err = e
            continue

    raise RuntimeError(
        f"NBP API failed after {len(_RETRY_DELAYS_S) + 1} attempts for {currency} {d.isoformat()}: {last_err}"
    )


def get_rate(currency: str, transaction_date: date) -> Decimal:
    cur = currency.upper()
    if cur == "PLN":
        return Decimal("1")
    if cur not in _VALID_NBP_CURRENCIES:
        raise ValueError(
            f"Unsupported currency {currency!r}; expected one of {sorted(_VALID_NBP_CURRENCIES)} or PLN"
        )

    _load_cache()

    # Cache key = deterministic "transaction_date - 1 calendar day", independent
    # of which actual date NBP published on. Subsequent runs hit immediately
    # without re-walking the 404 chain. Legacy entries (keyed by previous
    # _previous_business_day convention) are picked up via the step-key check
    # below and back-filled into primary_key.
    primary_key = f"{cur}_{(transaction_date - timedelta(days=1)).isoformat()}"
    if primary_key in _cache:
        return Decimal(_cache[primary_key])

    global _cache_dirty
    d = transaction_date - timedelta(days=1)
    for i in range(_MAX_FALLBACK_DAYS):
        if d.year < _NBP_ARCHIVE_START_YEAR:
            raise RuntimeError(f"Date {d} before NBP archive (started {_NBP_ARCHIVE_START_YEAR})")
        # First iteration (i=0) is already covered by primary_key check above.
        if i > 0:
            step_key = f"{cur}_{d.isoformat()}"
            if step_key in _cache:
                rate = Decimal(_cache[step_key])
                _cache[primary_key] = str(rate)
                _cache_dirty = True
                return rate
        rate = _fetch_from_api(cur, d)
        if rate is not None:
            _cache[primary_key] = str(rate)
            _cache_dirty = True
            return rate
        d -= timedelta(days=1)

    raise RuntimeError(
        f"No NBP rate within {_MAX_FALLBACK_DAYS} days back from {transaction_date} for {currency}"
    )


def save_cache_if_dirty() -> None:
    """Call at end of processing."""
    if _cache_dirty:
        _save_cache()
