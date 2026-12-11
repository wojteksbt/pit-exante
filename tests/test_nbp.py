"""Tests for NBP exchange rate module."""

import json
import os
from datetime import date
from decimal import Decimal
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import pytest

from pit_exante.models import CalculationStopped
from pit_exante.nbp import _RETRY_DELAYS_S, _VALID_NBP_CURRENCIES, NbpApi, NbpRates


def _offline(c, d):
    pytest.fail(f"network call for {c} {d}")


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
def rates(tmp_path):
    """Rates from a cache file with a few published NBP mid rates, the API disabled."""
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
    return NbpRates(cache, fetch=_offline)


class TestRate:
    """The rate for a transaction is the cached D-1 entry."""

    def test_pln_always_one(self, rates):
        assert rates.rate("PLN", date(2020, 1, 15)) == Decimal("1")

    def test_usd_rate_known(self, rates):
        assert rates.rate("USD", date(2023, 2, 14)) == Decimal("4.4856")

    def test_usd_rate_known_2(self, rates):
        assert rates.rate("USD", date(2023, 9, 19)) == Decimal("4.3489")

    def test_cad_rate(self, rates):
        assert rates.rate("CAD", date(2024, 2, 6)) == Decimal("2.984")

    def test_eur_rate(self, rates):
        assert rates.rate("EUR", date(2025, 9, 16)) == Decimal("4.2476")

    def test_case_insensitive(self, rates):
        assert rates.rate("usd", date(2023, 2, 14)) == rates.rate("USD", date(2023, 2, 14))

    def test_in_memory_cache_writes_no_file(self, tmp_path, rates):
        in_memory = NbpRates(None, fetch=lambda c, d: Decimal("4.4856"))
        in_memory.rate("USD", date(2023, 2, 14))
        in_memory.save()
        assert list(tmp_path.iterdir()) == [tmp_path / "nbp_cache.json"]

    def test_a_cached_rate_writes_nothing(self, tmp_path, rates):
        before = (tmp_path / "nbp_cache.json").read_bytes()
        rates.rate("USD", date(2023, 2, 14))
        rates.save()
        assert (tmp_path / "nbp_cache.json").read_bytes() == before

    def test_a_fetched_rate_is_saved_and_the_file_keeps_its_mode(self, tmp_path, rates):
        cache = tmp_path / "nbp_cache.json"
        cache.chmod(0o640)
        fetching = NbpRates(cache, fetch=lambda c, d: Decimal("3.9"))
        fetching.rate("USD", date(2024, 3, 5))
        fetching.save()
        assert json.loads(cache.read_text())["USD_2024-03-04"] == "3.9"
        assert cache.stat().st_mode & 0o777 == 0o640
        assert sorted(p.name for p in tmp_path.iterdir()) == ["nbp_cache.json"]


class TestFetchValidation:
    """Defensive validation that NBP response matches the request."""

    def test_effective_date_mismatch_raises(self):
        body = {
            "code": "USD",
            "rates": [{"effectiveDate": "2024-12-23", "mid": "4.1234"}],
        }
        with patch("pit_exante.nbp.urlopen", return_value=_mock_response(body)):
            with pytest.raises(CalculationStopped, match="NBP returned rate for 2024-12-23.*Run again"):
                NbpApi().fetch("USD", date(2024, 12, 24))

    def test_currency_code_mismatch_raises(self):
        body = {
            "code": "EUR",  # asked USD
            "rates": [{"effectiveDate": "2024-12-23", "mid": "4.1234"}],
        }
        with patch("pit_exante.nbp.urlopen", return_value=_mock_response(body)):
            with pytest.raises(CalculationStopped, match="Currency mismatch.*Run again"):
                NbpApi().fetch("USD", date(2024, 12, 23))

    def test_valid_response_returns_rate(self):
        body = {
            "code": "USD",
            "rates": [{"effectiveDate": "2024-12-23", "mid": "4.0000"}],
        }
        with patch("pit_exante.nbp.urlopen", return_value=_mock_response(body)):
            rate = NbpApi().fetch("USD", date(2024, 12, 23))
            assert rate == Decimal("4.0000")


class TestNbpApiAsAuthority:
    """NBP API decides what a business day is (ADR-0007): no holiday calendar, walk back on 404."""

    def test_invalid_currency_raises(self):
        with pytest.raises(
            CalculationStopped,
            match="Unsupported currency.*_VALID_NBP_CURRENCIES in nbp.py and BARE_CURRENCIES",
        ):
            NbpRates(None, fetch=_offline).rate("XXX", date(2024, 1, 15))

    def test_lowercase_invalid_currency_raises(self):
        # Validation happens after .upper(), so 'jpy' should fail same as 'JPY'
        with pytest.raises(CalculationStopped, match="Unsupported currency"):
            NbpRates(None, fetch=_offline).rate("jpy", date(2024, 1, 15))

    def test_pre_archive_date_raises(self):
        # NBP table A archive starts 2002. Any earlier date should raise
        # before any API call is attempted.
        with patch("pit_exante.nbp.urlopen") as mock_url:
            with pytest.raises(CalculationStopped, match="before NBP archive.*Check the transaction"):
                NbpRates(None).rate("USD", date(1990, 1, 1))
            mock_url.assert_not_called()

    def test_holiday_fallback_walks_back(self):
        # Simulate Wigilia 2025 (24.12.2025): NBP closed → 404 → walk back to 23.12.
        # Use date(2025, 12, 26) so initial d=2025-12-25 (BN 404) → 2025-12-24 (Wigilia 404)
        # → 2025-12-23 (success).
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
                rate = NbpRates(None).rate("USD", date(2025, 12, 26))
                assert rate == Decimal("4.0000")
                # 3 attempts: 25, 24, 23
                assert len(calls) == 3

    def test_max_fallback_exceeded_raises(self):
        # All 7 attempts return 404 stop with the date range

        def always_404(req, timeout=10):
            raise _http_error(404)

        with patch("pit_exante.nbp.urlopen", side_effect=always_404):
            with patch("pit_exante.nbp.time.sleep"):
                with pytest.raises(CalculationStopped, match="No NBP rate within.*table A"):
                    NbpRates(None).rate("USD", date(2024, 6, 15))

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
                rate = NbpApi().fetch("USD", date(2024, 12, 23))
                assert rate == Decimal("4.0000")
                assert calls["n"] == 2

    def test_5xx_exhausts_retries_raises(self):
        def always_503(req, timeout=10):
            raise _http_error(503)

        with patch("pit_exante.nbp.urlopen", side_effect=always_503):
            with patch("pit_exante.nbp.time.sleep"):
                with pytest.raises(CalculationStopped, match="NBP API failed after.*api.nbp.pl"):
                    NbpApi().fetch("USD", date(2024, 12, 23))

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
                rate = NbpApi().fetch("USD", date(2024, 12, 23))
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
                rate = NbpApi().fetch("USD", date(2024, 12, 23))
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
                with pytest.raises(CalculationStopped, match="HTTP 401 for USD 2024-12-23.*Run again"):
                    NbpApi().fetch("USD", date(2024, 12, 23))
                assert calls["n"] == 1

    def test_dropped_connection_is_retried(self):
        calls = {"n": 0}

        def fake_urlopen(req, timeout=10):
            calls["n"] += 1
            raise ConnectionResetError("reset")

        with patch("pit_exante.nbp.urlopen", side_effect=fake_urlopen):
            with patch("pit_exante.nbp.time.sleep"):
                with pytest.raises(CalculationStopped, match="NBP API failed after 4 attempts.*api.nbp.pl"):
                    NbpApi().fetch("USD", date(2024, 12, 23))
                assert calls["n"] == 4

    def test_answer_without_a_rate_table_stops(self):
        with patch("pit_exante.nbp.urlopen", return_value=_mock_response({"status": "maintenance"})):
            with pytest.raises(CalculationStopped, match="USD 2024-12-23 without a rate table.*Run again"):
                NbpApi().fetch("USD", date(2024, 12, 23))

    def test_404_returns_none_no_retry(self):
        # 404 is a real signal — no retry, return None.
        calls = {"n": 0}

        def fake_urlopen(req, timeout=10):
            calls["n"] += 1
            raise _http_error(404)

        with patch("pit_exante.nbp.urlopen", side_effect=fake_urlopen):
            with patch("pit_exante.nbp.time.sleep"):
                result = NbpApi().fetch("USD", date(2024, 12, 23))
                assert result is None
                assert calls["n"] == 1

    def test_retry_delays_exponential(self):
        # Document the delay schedule (1s/2s/4s).
        assert _RETRY_DELAYS_S == (1, 2, 4)


class TestSave:
    @staticmethod
    def _fetching(path):
        rates = NbpRates(path, fetch=lambda c, d: Decimal("3.9"))
        rates.rate("USD", date(2024, 3, 5))
        return rates

    def test_an_interrupted_write_leaves_the_old_file(self, tmp_path, rates, monkeypatch):
        cache = tmp_path / "nbp_cache.json"
        before = cache.read_bytes()
        fetching = self._fetching(cache)

        def broken(*args, **kwargs):
            raise RuntimeError("disk full")

        monkeypatch.setattr("pit_exante.nbp.json.dump", broken)
        with pytest.raises(RuntimeError, match="disk full"):
            fetching.save()

        assert cache.read_bytes() == before
        assert [p.name for p in tmp_path.iterdir()] == ["nbp_cache.json"]

    def test_a_new_file_follows_the_umask(self, tmp_path):
        old = os.umask(0o077)
        try:
            self._fetching(tmp_path / "new" / "nbp_cache.json").save()
        finally:
            os.umask(old)
        assert (tmp_path / "new" / "nbp_cache.json").stat().st_mode & 0o777 == 0o600

    def test_a_link_stays_a_link(self, tmp_path):
        real = tmp_path / "real.json"
        real.write_text("{}")
        link = tmp_path / "nbp_cache.json"
        link.symlink_to(real)

        self._fetching(link).save()

        assert link.is_symlink()
        assert json.loads(real.read_text()) == {"USD_2024-03-04": "3.9"}

    def test_a_read_only_file_is_not_replaced(self, tmp_path):
        cache = tmp_path / "nbp_cache.json"
        cache.write_text("{}")
        cache.chmod(0o444)

        with pytest.raises(PermissionError, match="Permission denied"):
            self._fetching(cache).save()
        assert cache.read_text() == "{}"

    def test_a_directory_without_write_permission_is_written_in_place(self, tmp_path):
        folder = tmp_path / "data"
        folder.mkdir()
        cache = folder / "nbp_cache.json"
        cache.write_text("{}")
        folder.chmod(0o555)
        try:
            self._fetching(cache).save()
        finally:
            folder.chmod(0o755)
        assert json.loads(cache.read_text()) == {"USD_2024-03-04": "3.9"}

    def test_an_answer_with_a_rate_that_is_no_number_stops(self):
        body = {"code": "USD", "rates": [{"effectiveDate": "2024-12-23", "mid": "n/a"}]}
        with patch("pit_exante.nbp.urlopen", return_value=_mock_response(body)):
            with pytest.raises(CalculationStopped, match="USD 2024-12-23 without a rate table"):
                NbpApi().fetch("USD", date(2024, 12, 23))
