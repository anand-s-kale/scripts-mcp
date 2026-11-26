"""Asynchronously check a list of URLs for HTTP status codes and response times."""

from __future__ import annotations

import argparse
import asyncio
import time
from pathlib import Path

import httpx


async def check_one(client: httpx.AsyncClient, url: str) -> tuple[str, int, float]:
    t0 = time.perf_counter()
    try:
        resp = await client.get(url, follow_redirects=True)
        return url, resp.status_code, (time.perf_counter() - t0) * 1000
    except httpx.RequestError:
        return url, 0, (time.perf_counter() - t0) * 1000


async def check_all(urls: list[str], concurrency: int = 10) -> list[tuple[str, int, float]]:
    sem = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(timeout=10.0) as client:

        async def _run(u: str) -> tuple[str, int, float]:
            async with sem:
                return await check_one(client, u)

        return await asyncio.gather(*[_run(u) for u in urls])


def main() -> None:
    parser = argparse.ArgumentParser(description="Check URLs concurrently.")
    parser.add_argument("urls_file", type=Path)
    parser.add_argument("--concurrency", type=int, default=10)
    args = parser.parse_args()
    urls = [u.strip() for u in args.urls_file.read_text(encoding="utf-8").splitlines() if u.strip()]
    for url, code, ms in asyncio.run(check_all(urls, args.concurrency)):
        print(f"{code:3d} {ms:6.1f}ms {url}")


if __name__ == "__main__":
    main()
