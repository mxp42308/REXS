"""Check deployment DNS, HTTPS access, and the production Chromium launch."""
import argparse
import asyncio
from importlib.metadata import version
from pathlib import Path
import socket
import sys
import time
import tomllib
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.run_local import load_dotenv
from rexs.scrape_engine import _ensure_browser, shutdown_browser


async def check_connectivity(urls):
    async with httpx.AsyncClient(trust_env=False, timeout=10, follow_redirects=False) as client:
        reachable = True
        for url in urls:
            host = urlsplit(url).hostname
            started = time.monotonic()
            try:
                await asyncio.wait_for(asyncio.to_thread(socket.getaddrinfo, host, 443), timeout=10)
            except (OSError, TimeoutError) as error:
                print(f'{host} DNS failed ({type(error).__name__})', flush=True)
                reachable = False
                continue
            try:
                response = await client.head(url)
            except httpx.RequestError as error:
                print(f'{host} DNS passed; HTTPS failed ({type(error).__name__})', flush=True)
                reachable = False
                continue
            elapsed = time.monotonic() - started
            print(f'{host} DNS and HTTPS passed; HTTP {response.status_code} in {elapsed:.2f}s', flush=True)
    return reachable


async def check_browser():
    try:
        browser = await _ensure_browser()
        page = await browser.new_page(offline=True)
        await page.set_content('<title>REXS Chromium validation</title>')
        if await page.title() != 'REXS Chromium validation':
            raise RuntimeError('Chromium did not render the validation page')
        print(f'Offline Chromium launch passed: {browser.version}', flush=True)
    except Exception as error:
        print(f'Offline Chromium launch failed: {error}', file=sys.stderr, flush=True)
        return False
    finally:
        await shutdown_browser()
    return True


async def main(urls):
    locked = tomllib.loads((ROOT / 'uv.lock').read_text())
    expected = next(package['version'] for package in locked['package'] if package['name'] == 'playwright')
    installed = version('playwright')
    print(f'Playwright installed={installed} locked={expected}', flush=True)

    reachable = await check_connectivity(urls)
    launched = await check_browser()
    return 0 if installed == expected and reachable and launched else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sources', nargs='+', help='HTTPS URLs of selected property sources and approved feeds')
    args = parser.parse_args()
    urls = ['https://cdn.playwright.dev/', *args.sources]
    for url in urls:
        parts = urlsplit(url)
        if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password:
            parser.error('Provide HTTPS URLs without embedded credentials')
    load_dotenv()
    raise SystemExit(asyncio.run(main(urls)))
