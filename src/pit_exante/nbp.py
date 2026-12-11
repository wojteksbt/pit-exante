from __future__ import annotations

import errno
import json
import os
import tempfile
import time
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Protocol
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .models import CalculationStopped, read_json

_NBP_API = "https://api.nbp.pl/api/exchangerates/rates/a/{currency}/{date}/?format=json"

_NBP_ARCHIVE_START_YEAR = 2002

# Margin for hypothetical 6+-day closure if Sejm legislates further holidays.
_MAX_FALLBACK_DAYS = 7

# 4xx is NOT retried — 404 is a real signal of "no publication that day".
_RETRY_DELAYS_S = (1, 2, 4)

# PLN is handled by an early return in NbpRates.rate (rate 1, no API call).
_VALID_NBP_CURRENCIES = frozenset({"USD", "EUR", "CAD", "SEK"})

_API_CHANGED_NEXT_STEP = (
    "Run again; if it repeats, the NBP API has changed and NbpApi.fetch in nbp.py needs updating."
)


class Rates(Protocol):
    def rate(self, currency: str, transaction_date: date) -> Decimal: ...


class NbpApi:
    """The NBP rate API, asked at most once a second."""

    def __init__(self) -> None:
        self._last_request = 0.0

    def fetch(self, currency: str, d: date) -> Decimal | None:
        """Returns None on 404 (no publication that day).

        Stops if NBP returns a rate for a different date or currency
        than requested (defensive — guards against silent corruption if NBP API
        ever changes behavior).
        """
        self._wait_a_second()
        url = _NBP_API.format(currency=currency.upper(), date=d.isoformat())
        req = Request(url, headers={"Accept": "application/json", "User-Agent": "pit-exante/1.0"})

        last_err: Exception | None = None
        for backoff in (0,) + _RETRY_DELAYS_S:
            if backoff:
                time.sleep(backoff)
            try:
                self._last_request = time.time()
                with urlopen(req, timeout=10) as resp:
                    return _mid_rate(json.loads(resp.read()), currency, d)
            except HTTPError as e:
                if e.code == 404:
                    return None
                if 500 <= e.code < 600:
                    last_err = e
                    continue
                raise CalculationStopped(
                    f"NBP API answered HTTP {e.code} for {currency} {d.isoformat()}. {_API_CHANGED_NEXT_STEP}"
                ) from e
            except (ValueError, KeyError, IndexError, ArithmeticError) as e:
                raise CalculationStopped(
                    f"NBP API answered {currency} {d.isoformat()} without a rate table ({e!r}). "
                    f"{_API_CHANGED_NEXT_STEP}"
                ) from e
            except OSError as e:
                last_err = e
                continue

        raise CalculationStopped(
            f"NBP API failed after {len(_RETRY_DELAYS_S) + 1} attempts for {currency} {d.isoformat()}: {last_err}. "
            f"Check the connection to api.nbp.pl and run again."
        )

    def _wait_a_second(self) -> None:
        elapsed = time.time() - self._last_request
        if elapsed < 1.0:
            time.sleep(1.0 - elapsed)


def _mid_rate(data: dict, currency: str, d: date) -> Decimal:
    rate_entry = data["rates"][0]
    if rate_entry["effectiveDate"] != d.isoformat():
        raise CalculationStopped(
            f"NBP returned rate for {rate_entry['effectiveDate']}, "
            f"asked {d.isoformat()} ({currency}). {_API_CHANGED_NEXT_STEP}"
        )
    if data.get("code", "").upper() != currency.upper():
        raise CalculationStopped(
            f"Currency mismatch: asked {currency}, got {data.get('code')}. {_API_CHANGED_NEXT_STEP}"
        )
    return Decimal(str(rate_entry["mid"]))


class NbpRates:
    """Mid rates of NBP table A for a transaction date, from a JSON cache file and, for days it lacks, the API."""

    def __init__(
        self, cache_path: Path | None, fetch: Callable[[str, date], Decimal | None] | None = None
    ) -> None:
        self._path = Path(cache_path) if cache_path is not None else None
        self._fetch = fetch if fetch is not None else NbpApi().fetch
        self._cache: dict[str, str] | None = None
        self._dirty = False

    def _loaded(self) -> dict[str, str]:
        if self._cache is None:
            self._cache = read_json(self._path) if self._path is not None and self._path.exists() else {}
        return self._cache

    def rate(self, currency: str, transaction_date: date) -> Decimal:
        cur = currency.upper()
        if cur == "PLN":
            return Decimal("1")
        if cur not in _VALID_NBP_CURRENCIES:
            raise CalculationStopped(
                f"Unsupported currency {currency!r}; expected one of {sorted(_VALID_NBP_CURRENCIES)} or PLN. "
                f"If NBP table A publishes it, add it to _VALID_NBP_CURRENCIES in nbp.py and BARE_CURRENCIES in models.py."
            )
        cache = self._loaded()

        # A key CUR_D holds the rate in force on D, the last table published on or
        # before D. A rate is stored under the day before the transaction, so a later
        # run skips the walk back over days without a table, and a key met while
        # walking back already answers for this date.
        primary_key = f"{cur}_{(transaction_date - timedelta(days=1)).isoformat()}"
        if primary_key in cache:
            return Decimal(cache[primary_key])

        d = transaction_date - timedelta(days=1)
        for i in range(_MAX_FALLBACK_DAYS):
            if d.year < _NBP_ARCHIVE_START_YEAR:
                raise CalculationStopped(
                    f"Date {d} before NBP archive (started {_NBP_ARCHIVE_START_YEAR}). "
                    f"Check the transaction's date in the transactions file."
                )
            # First iteration (i=0) is already covered by primary_key check above.
            if i > 0:
                step_key = f"{cur}_{d.isoformat()}"
                if step_key in cache:
                    found = Decimal(cache[step_key])
                    cache[primary_key] = str(found)
                    self._dirty = True
                    return found
            fetched = self._fetch(cur, d)
            if fetched is not None:
                cache[primary_key] = str(fetched)
                self._dirty = True
                return fetched
            d -= timedelta(days=1)

        raise CalculationStopped(
            f"No NBP rate within {_MAX_FALLBACK_DAYS} days back from {transaction_date} for {currency}. "
            f"Check that NBP table A published {currency} then and that the transaction's date is right."
        )

    def save(self) -> None:
        """Write the cache file if a rate was fetched; an existing file is swapped only for a complete new one."""
        if not self._dirty or self._path is None or self._cache is None:
            return
        target = self._path.resolve()
        if target.exists() and not os.access(target, os.W_OK):
            raise PermissionError(errno.EACCES, "Permission denied", str(self._path))
        try:
            fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
        except (FileNotFoundError, PermissionError):
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "w") as f:
                self._dump(f)
        else:
            self._swap(fd, tmp, target)
        self._dirty = False

    def _swap(self, fd: int, tmp: str, target: Path) -> None:
        try:
            with os.fdopen(fd, "w") as f:
                try:
                    os.fchmod(f.fileno(), target.stat().st_mode & 0o777)
                except FileNotFoundError:
                    umask = os.umask(0)
                    os.umask(umask)
                    os.fchmod(f.fileno(), 0o666 & ~umask)
                self._dump(f)
            os.replace(tmp, target)
        except BaseException:
            os.unlink(tmp)
            raise

    def _dump(self, f) -> None:
        json.dump(self._cache, f, indent=2, sort_keys=True)
