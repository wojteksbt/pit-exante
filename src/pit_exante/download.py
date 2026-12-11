from __future__ import annotations

import argparse
import json
import os
import sys
import time
from base64 import b64encode
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

BASE_URL = "https://api-live.exante.eu/md/3.0"


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip())


def auth_headers(api_key: str, secret: str) -> dict[str, str]:
    token = b64encode(f"{api_key}:{secret}".encode()).decode()
    return {
        "Authorization": f"Basic {token}",
        "User-Agent": "pit-exante/1.0",
        "Accept": "application/json",
    }


def fetch_transactions(headers: dict[str, str], account_id: str, offset: int = 0, limit: int = 1000) -> list:
    url = f"{BASE_URL}/transactions?accountId={account_id}&limit={limit}&offset={offset}&order=ASC"
    with urlopen(Request(url, headers=headers), timeout=30) as resp:
        return json.loads(resp.read())


def fetch_symbol_metadata(headers: dict[str, str], symbol_id: str) -> dict | None:
    """Return the instrument metadata, or None when Exante answers 404 (delisted or renamed)."""
    url = f"{BASE_URL}/symbols/{quote(symbol_id, safe='')}"
    try:
        with urlopen(Request(url, headers=headers), timeout=30) as resp:
            return json.loads(resp.read())
    except HTTPError as e:
        if e.code == 404:
            return None
        raise


def download_all_symbol_metadata(headers: dict[str, str], symbol_ids: list[str]) -> tuple[dict, list[str]]:
    found: dict = {}
    missing: list[str] = []
    for sid in symbol_ids:
        meta = fetch_symbol_metadata(headers, sid)
        if meta is None:
            missing.append(sid)
            print(f"  404: {sid}")
        else:
            found[sid] = meta
            print(f"  OK:  {sid}  symbolType={meta.get('symbolType')}")
        time.sleep(1.0)  # Exante allows 60 requests/min on the Symbols scope
    return found, missing


def download_all(headers: dict[str, str], account_id: str) -> list:
    all_txns = []
    offset = 0
    limit = 1000
    while True:
        print(f"  Fetching offset={offset}...")
        batch = fetch_transactions(headers, account_id, offset=offset, limit=limit)
        all_txns.extend(batch)
        print(f"  Got {len(batch)} transactions")
        if len(batch) < limit:
            break
        offset += limit
        time.sleep(2)
    return all_txns


def _accounts_from_env() -> list[str]:
    raw = os.environ.get("EXANTE_SUBACCOUNTS", "").strip()
    if raw:
        return [s.strip() for s in raw.split(",") if s.strip()]
    return [os.environ["EXANTE_ACCOUNT"]]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Download Exante transactions and instrument metadata")
    parser.add_argument("--data-dir", default="data", help="Output directory (default: data)")
    parser.add_argument("--env-file", default=".env", help="File with EXANTE_* variables (default: .env)")
    args = parser.parse_args(argv)

    load_dotenv(Path(args.env_file))
    missing_vars = [v for v in ("EXANTE_API_KEY", "EXANTE_SECRET") if not os.environ.get(v)]
    if not os.environ.get("EXANTE_ACCOUNT") and not os.environ.get("EXANTE_SUBACCOUNTS", "").strip():
        missing_vars.append("EXANTE_ACCOUNT")
    if missing_vars:
        sys.exit(f"Missing {', '.join(missing_vars)} — set them in {args.env_file} (see .env.example)")
    headers = auth_headers(os.environ["EXANTE_API_KEY"], os.environ["EXANTE_SECRET"])
    accounts = _accounts_from_env()

    all_txns: list = []
    for account in accounts:
        print(f"Fetching {account}...")
        all_txns.extend(download_all(headers, account))

    if not all_txns:
        sys.exit(f"Exante returned 0 transactions for {accounts} — check EXANTE_SUBACCOUNTS; nothing written")

    all_txns.sort(key=lambda t: t["timestamp"])

    data_dir = Path(args.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    out_path = data_dir / "transactions.json"
    out_path.write_text(json.dumps(all_txns, indent=2))
    print(f"\nTotal: {len(all_txns)} transactions saved to {out_path}")

    types: dict[str, int] = {}
    for t in all_txns:
        types[t["operationType"]] = types.get(t["operationType"], 0) + 1
    print("\nOperation types:")
    for op, count in sorted(types.items(), key=lambda x: -x[1]):
        print(f"  {op}: {count}")

    first = datetime.fromtimestamp(all_txns[0]["timestamp"] / 1000)
    last = datetime.fromtimestamp(all_txns[-1]["timestamp"] / 1000)
    print(f"\nDate range: {first.date()} to {last.date()}")

    unique_symbols = sorted({t["symbolId"] for t in all_txns if t.get("symbolId")})
    print(f"\nFetching metadata for {len(unique_symbols)} unique symbols...")
    found, missing = download_all_symbol_metadata(headers, unique_symbols)

    symbols_path = data_dir / "symbols.json"
    symbols_path.write_text(json.dumps(found, indent=2))
    print(f"\n{len(found)} symbols saved to {symbols_path}")

    if missing:
        missing_path = data_dir / "symbols_missing.json"
        missing_path.write_text(json.dumps(missing, indent=2))
        print(
            f"{len(missing)} symbols returned 404 (delisted/renamed) — see {missing_path}. "
            f"Add them to {data_dir / 'symbol_overrides.json'} with their symbolType."
        )


if __name__ == "__main__":
    main()
