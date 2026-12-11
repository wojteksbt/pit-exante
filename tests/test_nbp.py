"""Tests for NBP exchange rate module."""

import json
from datetime import date
from decimal import Decimal
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import pytest

from pit_exante import nbp
from pit_exante.nbp import (
    _RETRY_DELAYS_S,
    _VALID_NBP_CURRENCIES,
    _fetch_from_api,
    get_rate,
)


def _mock_response(body: dict):
    class _Resp:
        def __enter__(self_inner):
            return self_inner

        def __exit__(self_inner, *args):
            return False

        def read(self_inner):
            return json.dumps(body).encode()

    return _Resp()


def _http_error(code: int) -> HTTPError:
    return HTTPError("http://test", code, "test", {}, None)


@pytest.fixture
def offline_cache(tmp_path, monkeypatch):
    """A rate cache file with a few published NBP mid rates, and the API disabled."""
    cache = tmp_path / "nbp_cache.json"
    cache.write_text(
        json.dumps(
            {
                "USD_2023-02-13": "4.4856",
                "USD_2023-09-18": "4.3489",
                "CAD_2024-02-05": "2.984",
                "EUR_2025-09-15": "4.2476",
            }
        )
    )
    saved = (nbp._CACHE_PATH, nbp._cache, nbp._cache_loaded, nbp._cache_dirty)
    nbp.use_cache(cache)
    monkeypatch.setattr(nbp, "_fetch_from_api", lambda c, d: pytest.fail(f"network call for {c} {d}"))
    yield cache
    nbp._CACHE_PATH, nbp._cache, nbp._cache_loaded, nbp._cache_dirty = saved


@pytest.mark.usefixtures("offline_cache")
class TestGetRate:
    """The rate for a transaction is the cached D-1 entry."""

    def test_pln_always_one(self):
        assert get_rate("PLN", date(2020, 1, 15)) == Decimal("1")

    def test_usd_rate_known(self):
        assert get_rate("USD", date(2023, 2, 14)) == Decimal("4.4856")

    def test_usd_rate_known_2(self):
        assert get_rate("USD", date(2023, 9, 19)) == Decimal("4.3489")

    def test_cad_rate(self):
        assert get_rate("CAD", date(2024, 2, 6)) == Decimal("2.984")

    def test_eur_rate(self):
        assert get_rate("EUR", date(2025, 9, 16)) == Decimal("4.2476")

    def test_case_insensitive(self):
        assert get_rate("usd", date(2023, 2, 14)) == get_rate("USD", date(2023, 2, 14))

    def test_in_memory_cache_writes_no_file(self, tmp_path):
        nbp.use_cache(None)
        nbp._cache = {"USD_2023-02-13": "4.4856"}
        nbp._cache_loaded = True
        nbp._cache_dirty = True
        nbp.save_cache_if_dirty()
        assert list(tmp_path.iterdir()) == [tmp_path / "nbp_cache.json"]


class TestFetchValidation:
    """Defensive validation that NBP response matches the request."""

    def test_effective_date_mismatch_raises(self):
        body = {
            "code": "USD",
            "rates": [{"effectiveDate": "2024-12-23", "mid": "4.1234"}],
        }
        with patch("pit_exante.nbp.urlopen", return_value=_mock_response(body)):
            with pytest.raises(RuntimeError, match="NBP returned rate for 2024-12-23.*Run again"):
                _fetch_from_api("USD", date(2024, 12, 24))

    def test_currency_code_mismatch_raises(self):
        body = {
            "code": "EUR",  # asked USD
            "rates": [{"effectiveDate": "2024-12-23", "mid": "4.1234"}],
        }
        with patch("pit_exante.nbp.urlopen", return_value=_mock_response(body)):
            with pytest.raises(RuntimeError, match="Currency mismatch.*Run again"):
                _fetch_from_api("USD", date(2024, 12, 23))

    def test_valid_response_returns_rate(self):
        body = {
            "code": "USD",
            "rates": [{"effectiveDate": "2024-12-23", "mid": "4.0000"}],
        }
        with patch("pit_exante.nbp.urlopen", return_value=_mock_response(body)):
            rate = _fetch_from_api("USD", date(2024, 12, 23))
            assert rate == Decimal("4.0000")


class TestNbpApiAsAuthority:
    """NBP API decides what a business day is (ADR-0007): no holiday calendar, walk back on 404."""

    def test_invalid_currency_raises(self):
        with pytest.raises(
            ValueError, match="Unsupported currency.*_VALID_NBP_CURRENCIES in nbp.py and BARE_CURRENCIES"
        ):
            get_rate("XXX", date(2024, 1, 15))

    def test_lowercase_invalid_currency_raises(self):
        # Validation happens after .upper(), so 'jpy' should fail same as 'JPY'
        with pytest.raises(ValueError, match="Unsupported currency"):
            get_rate("jpy", date(2024, 1, 15))

    def test_pre_archive_date_raises(self):
        # NBP table A archive starts 2002. Any earlier date should raise
        # before any API call is attempted.
        with patch("pit_exante.nbp.urlopen") as mock_url:
            with pytest.raises(RuntimeError, match="before NBP archive.*Check the transaction"):
                get_rate("USD", date(1990, 1, 1))
            mock_url.assert_not_called()

    def test_holiday_fallback_walks_back(self):
        # Simulate Wigilia 2025 (24.12.2025): NBP closed → 404 → walk back to 23.12.
        # Use date(2025, 12, 26) so initial d=2025-12-25 (BN 404) → 2025-12-24 (Wigilia 404)
        # → 2025-12-23 (success). Bypass cache via fresh state.
        original_cache = nbp._cache
        original_loaded = nbp._cache_loaded
        try:
            nbp._cache = {}
            nbp._cache_loaded = True  # skip _load_cache disk read

            calls = []

            def fake_urlopen(req, timeout=10):
                # Extract date from URL to decide response
                url = req.full_url if hasattr(req, "full_url") else req.get_full_url()
                calls.append(url)
                if "2025-12-23" in url:
                    return _mock_response(
                        {
                            "code": "USD",
                            "rates": [{"effectiveDate": "2025-12-23", "mid": "4.0000"}],
                        }
                    )
                # 404 for 24.12, 25.12, 26.12 (holidays/Wigilia)
                raise _http_error(404)

            with patch("pit_exante.nbp.urlopen", side_effect=fake_urlopen):
                with patch("pit_exante.nbp.time.sleep"):  # skip rate-limit sleep
                    rate = get_rate("USD", date(2025, 12, 26))
                    assert rate == Decimal("4.0000")
                    # 3 attempts: 25, 24, 23
                    assert len(calls) == 3
        finally:
            nbp._cache = original_cache
            nbp._cache_loaded = original_loaded

    def test_max_fallback_exceeded_raises(self):
        # All 7 attempts return 404 → RuntimeError with date range
        original_cache = nbp._cache
        original_loaded = nbp._cache_loaded
        try:
            nbp._cache = {}
            nbp._cache_loaded = True

            def always_404(req, timeout=10):
                raise _http_error(404)

            with patch("pit_exante.nbp.urlopen", side_effect=always_404):
                with patch("pit_exante.nbp.time.sleep"):
                    with pytest.raises(RuntimeError, match="No NBP rate within.*table A"):
                        get_rate("USD", date(2024, 6, 15))
        finally:
            nbp._cache = original_cache
            nbp._cache_loaded = original_loaded

    def test_valid_currencies_set(self):
        # Document the currency contract — if this changes, calculator may
        # need updates for handling new currencies.
        assert frozenset({"USD", "EUR", "CAD", "SEK"}) == _VALID_NBP_CURRENCIES


class TestRetryBackoff:
    """Exponential backoff on 5xx and timeouts, no retry on 4xx."""

    def test_5xx_retries_then_succeeds(self):
        body = {
            "code": "USD",
            "rates": [{"effectiveDate": "2024-12-23", "mid": "4.0000"}],
        }
        calls = {"n": 0}

        def fake_urlopen(req, timeout=10):
            calls["n"] += 1
            if calls["n"] == 1:
                raise _http_error(503)
            return _mock_response(body)

        with patch("pit_exante.nbp.urlopen", side_effect=fake_urlopen):
            with patch("pit_exante.nbp.time.sleep"):
                rate = _fetch_from_api("USD", date(2024, 12, 23))
                assert rate == Decimal("4.0000")
                assert calls["n"] == 2

    def test_5xx_exhausts_retries_raises(self):
        def always_503(req, timeout=10):
            raise _http_error(503)

        with patch("pit_exante.nbp.urlopen", side_effect=always_503):
            with patch("pit_exante.nbp.time.sleep"):
                with pytest.raises(RuntimeError, match="NBP API failed after.*api.nbp.pl"):
                    _fetch_from_api("USD", date(2024, 12, 23))

    def test_timeout_retries_then_succeeds(self):
        body = {
            "code": "USD",
            "rates": [{"effectiveDate": "2024-12-23", "mid": "4.0000"}],
        }
        calls = {"n": 0}

        def fake_urlopen(req, timeout=10):
            calls["n"] += 1
            if calls["n"] == 1:
                raise TimeoutError("timed out")
            return _mock_response(body)

        with patch("pit_exante.nbp.urlopen", side_effect=fake_urlopen):
            with patch("pit_exante.nbp.time.sleep"):
                rate = _fetch_from_api("USD", date(2024, 12, 23))
                assert rate == Decimal("4.0000")
                assert calls["n"] == 2

    def test_urlerror_retries_then_succeeds(self):
        body = {
            "code": "USD",
            "rates": [{"effectiveDate": "2024-12-23", "mid": "4.0000"}],
        }
        calls = {"n": 0}

        def fake_urlopen(req, timeout=10):
            calls["n"] += 1
            if calls["n"] == 1:
                raise URLError("Connection refused")
            return _mock_response(body)

        with patch("pit_exante.nbp.urlopen", side_effect=fake_urlopen):
            with patch("pit_exante.nbp.time.sleep"):
                rate = _fetch_from_api("USD", date(2024, 12, 23))
                assert rate == Decimal("4.0000")
                assert calls["n"] == 2

    def test_4xx_does_not_retry(self):
        # Non-404 4xx (e.g., 401/429) stops at once, naming the request.
        calls = {"n": 0}

        def fake_urlopen(req, timeout=10):
            calls["n"] += 1
            raise _http_error(401)

        with patch("pit_exante.nbp.urlopen", side_effect=fake_urlopen):
            with patch("pit_exante.nbp.time.sleep"):
                with pytest.raises(RuntimeError, match="HTTP 401 for USD 2024-12-23.*Run again"):
                    _fetch_from_api("USD", date(2024, 12, 23))
                assert calls["n"] == 1

    def test_dropped_connection_is_retried(self):
        calls = {"n": 0}

        def fake_urlopen(req, timeout=10):
            calls["n"] += 1
            raise ConnectionResetError("reset")

        with patch("pit_exante.nbp.urlopen", side_effect=fake_urlopen):
            with patch("pit_exante.nbp.time.sleep"):
                with pytest.raises(RuntimeError, match="NBP API failed after 4 attempts.*api.nbp.pl"):
                    _fetch_from_api("USD", date(2024, 12, 23))
                assert calls["n"] == 4

    def test_answer_without_a_rate_table_stops(self):
        with patch("pit_exante.nbp.urlopen", return_value=_mock_response({"status": "maintenance"})):
            with pytest.raises(RuntimeError, match="USD 2024-12-23 without a rate table.*Run again"):
                _fetch_from_api("USD", date(2024, 12, 23))

    def test_404_returns_none_no_retry(self):
        # 404 is a real signal — no retry, return None.
        calls = {"n": 0}

        def fake_urlopen(req, timeout=10):
            calls["n"] += 1
            raise _http_error(404)

        with patch("pit_exante.nbp.urlopen", side_effect=fake_urlopen):
            with patch("pit_exante.nbp.time.sleep"):
                result = _fetch_from_api("USD", date(2024, 12, 23))
                assert result is None
                assert calls["n"] == 1

    def test_retry_delays_exponential(self):
        # Document the delay schedule (1s/2s/4s).
        assert _RETRY_DELAYS_S == (1, 2, 4)
