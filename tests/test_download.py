from __future__ import annotations

import json
from io import BytesIO
from urllib.error import HTTPError

import pytest

from pit_exante import download

HEADERS = download.auth_headers("key", "secret")


class _FakeResponse:
    def __init__(self, body: bytes):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self) -> bytes:
        return self._body


class TestFetchSymbolMetadata:
    def test_returns_parsed_metadata(self, monkeypatch):
        body = json.dumps({"symbolId": "ACME.US", "symbolType": "CFD", "currency": "USD"}).encode()
        monkeypatch.setattr(download, "urlopen", lambda req, timeout: _FakeResponse(body))

        result = download.fetch_symbol_metadata(HEADERS, "ACME.US")

        assert result["symbolType"] == "CFD"
        assert result["symbolId"] == "ACME.US"

    def test_sends_basic_auth(self, monkeypatch):
        seen = {}

        def fake_urlopen(req, timeout):
            seen["auth"] = req.get_header("Authorization")
            return _FakeResponse(b"{}")

        monkeypatch.setattr(download, "urlopen", fake_urlopen)
        download.fetch_symbol_metadata(HEADERS, "ACME.NYSE")

        assert seen["auth"] == "Basic a2V5OnNlY3JldA=="

    def test_symbol_with_a_slash_stays_one_path_segment(self, monkeypatch):
        seen = {}

        def fake_urlopen(req, timeout):
            seen["url"] = req.full_url
            return _FakeResponse(b"{}")

        monkeypatch.setattr(download, "urlopen", fake_urlopen)
        download.fetch_symbol_metadata(HEADERS, "EUR/USD.E.FX")

        assert seen["url"] == f"{download.BASE_URL}/symbols/EUR%2FUSD.E.FX"

    def test_404_returns_none(self, monkeypatch):
        def fake_urlopen(req, timeout):
            raise HTTPError(req.full_url, 404, "Not Found", {}, BytesIO(b""))

        monkeypatch.setattr(download, "urlopen", fake_urlopen)

        assert download.fetch_symbol_metadata(HEADERS, "DELISTED.X") is None


class TestMain:
    def test_missing_credentials_exit_before_any_request(self, tmp_path, monkeypatch):
        monkeypatch.setattr(download.os, "environ", {})
        monkeypatch.setattr(download, "urlopen", lambda req, timeout: pytest.fail("no request expected"))

        with pytest.raises(SystemExit, match="EXANTE_API_KEY"):
            download.main(["--data-dir", str(tmp_path / "data"), "--env-file", str(tmp_path / "none.env")])

        assert not (tmp_path / "data").exists()

    def test_missing_account_exits_before_any_request(self, tmp_path, monkeypatch):
        monkeypatch.setattr(download.os, "environ", {"EXANTE_API_KEY": "k", "EXANTE_SECRET": "s"})
        monkeypatch.setattr(download, "urlopen", lambda req, timeout: pytest.fail("no request expected"))

        with pytest.raises(SystemExit, match="Missing EXANTE_ACCOUNT"):
            download.main(["--data-dir", str(tmp_path / "data"), "--env-file", str(tmp_path / "none.env")])

    def test_empty_download_writes_nothing(self, tmp_path, monkeypatch):
        env = tmp_path / ".env"
        env.write_text("EXANTE_API_KEY=k\nEXANTE_SECRET=s\nEXANTE_ACCOUNT=ABC1234\n")
        monkeypatch.setattr(download.os, "environ", {})
        monkeypatch.setattr(download, "urlopen", lambda req, timeout: _FakeResponse(b"[]"))

        with pytest.raises(SystemExit, match="0 transactions"):
            download.main(["--data-dir", str(tmp_path / "data"), "--env-file", str(env)])

        assert not (tmp_path / "data").exists()
