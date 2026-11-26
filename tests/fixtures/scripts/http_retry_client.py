"""Call an HTTP JSON endpoint with exponential backoff retries on transient errors."""

from __future__ import annotations

import argparse
import json
import time
from typing import Any

import httpx


def fetch_with_retry(
    url: str,
    *,
    retries: int = 3,
    backoff: float = 0.5,
    timeout: float = 10.0,
) -> Any:
    """GET a URL with exponential backoff on 5xx or network errors."""
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            resp = httpx.get(url, timeout=timeout)
            if resp.status_code >= 500:
                raise httpx.HTTPStatusError("Server error", request=resp.request, response=resp)
            resp.raise_for_status()
            return resp.json()
        except (httpx.RequestError, httpx.HTTPStatusError) as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(backoff * (2**attempt))
    assert last_exc is not None
    raise last_exc


def main() -> None:
    parser = argparse.ArgumentParser(description="HTTP GET JSON with retries.")
    parser.add_argument("url")
    parser.add_argument("--retries", type=int, default=3)
    args = parser.parse_args()
    data = fetch_with_retry(args.url, retries=args.retries)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
